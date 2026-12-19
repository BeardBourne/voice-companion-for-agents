#!/usr/bin/env python3
"""The `vc` command of the plugin: the engine's command, and what an agent's replies add.

The engine's `vc` knows playback, voices, `say`, setup and the checks. This adds
the settings that only an agent's replies need (the ladder, Brief and
Confirm), which the engine reads, checks and saves; `vc more` and `vc less`,
which move along the ladder from Ping to the steps and turn the voice on when it
is off, and `vc hear`, which says where the ladder is, or sets it by name (pings,
replies, updates, everything, the last experimental), and with --json gives both settings to a
program such as the reader apps' menu; `vc brief`, which turns the agent's spoken version on and
off (a reply read in brief or in full); `vc confirm`,
which turns the dictation check on and off (see confirm.py); `vc off`, which
suggests Ping once; and the notes in the state that `vc` shows, and in
`vc doctor`, about what is read, the hooks and the sessions. The voice follows
the session the user last acted in; `stay` holds it in this one and `follow` lets it follow
the user again (`here` and `free` are the old names, and still work). Inside a session the
commands are written as the user types them there, `/vc ...`.
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _folder_name in (os.path.join(ROOT, "vendor"), ROOT):
    if _folder_name not in sys.path:
        sys.path.insert(0, _folder_name)
from voice_companion import cli as engine  # noqa: E402
from voice_companion import ownership  # noqa: E402
from voice_companion import platforms  # noqa: E402
from voice_companion import state as vc_state  # noqa: E402
from vc_agents import confirm  # noqa: E402
from vc_agents import modes  # noqa: E402
from vc_agents import settings  # noqa: E402
from vc_agents.claude_code import context  # noqa: E402

HOOKS_QUIET_AFTER = 120.0
HOOKS_QUIET = (
    "Hooks are not running in this session, so nothing here is read aloud. "
    "Type /reload-plugins, or start a new session."
)
# The reply hook runs here, but the start hook never did: the session was open before an update.
PROMPT_HOOK_QUIET = (
    "This session was open before the last update, so its prompt hook is not running: a typed /vc "
    "runs as a model turn, and a new prompt does not stop what is read. "
    "Type /reload-plugins, or start a new session."
)
# How the user types a command inside a Claude Code session; in a terminal it is the engine's `vc`.
SLASH = "/vc"
# The old names of `stay` and `follow` still work. They are no longer in `vc help`: the engine counts them among the
# commands it leaves out of the help.
ALIASES = {"here": "stay", "free": "follow"}
engine.HIDDEN = tuple(engine.HIDDEN) + tuple(name for name in ALIASES if name not in engine.HIDDEN)


def _help_lines():
    """What `vc help` says of this plugin's commands: the ladder, the switches, and where the voice is.

    Made when the help is shown, so that each command is written as it is typed there (engine.TYPED).
    """
    return (
        engine.command_line("more | less", "how much you hear, a step at a time: pings, replies, updates, "
                                           "everything (experimental)"),
        engine.command_line("hear [WHAT]", "how much you hear, by name: pings, replies, updates or everything "
                                           "(experimental); alone, what it is"),
        engine.command_line("brief [on | off]", "a reply is read in brief, the agent's short spoken version of it "
                                                "(on), or in full (off)"),
        engine.command_line("confirm [on | off]", "the agent restates each new message and waits for your answer"),
        engine.command_line("stay", "the voice moves to this session and stays, whatever you do elsewhere"),
        engine.command_line("follow", "the voice follows you again, to where you send a message or answer"),
        engine.command_line("attended [on | off]", "read a background session that Claude Code calls unattended"),
        engine.command_line("codex [install | remove]", "put the hooks in Codex's hooks file, or take them out; "
                                                        "alone, what Codex has"),
        engine.command_line("dsh [install | remove]", "put the plug-in in DeepSeek Harness, or take it out; alone, "
                                                      "what DeepSeek Harness has"),
    )


def attended_command(args):
    """Read this machine's sessions even when Claude Code marks them background runs."""
    path = os.path.join(vc_state.VC_HOME, "attended")
    word = (getattr(args, "state", None) or "").strip().lower()
    if word == "on":
        vc_state.ensure_dirs()
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("%d\n" % int(time.time()))
        os.chmod(path, 0o600)
        print("Background sessions are read from their next hook. Turn it off with `%s`."
              % engine.as_typed("attended off"))
        return 0
    if word == "off":
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        print("Only sessions with a listener are read: Claude Code's own answer decides.")
        return 0
    print("on" if os.path.exists(path) else "off")
    return 0


# `vc doctor` lists this many sessions, newest first.
SESSIONS_SHOWN = 10
# What `vc off` says of the rung for being away from the screen, once ever: someone who turns the voice off may
# only want to hear when a turn ends or something waits. `vc more` and `vc less` turn the voice on.
PING_SUGGESTION = ("If you only want to hear when a turn ends, or when something waits for you, type {hear} pings "
                   "instead: the first paragraph when a turn ends.")
# There once the suggestion has been made.
SUGGESTED = "ping-suggested"
# Said when `vc more` or `vc less` finds no rung beyond the one that is set.
ENDS = {
    1: "That is already the most that is read.",
    -1: "That is already the least that is read. Type {off} to stop the voice.",
}


def _typed(line):
    """A line with each command in braces written as it is typed here: `/vc less` in a session, `vc less` in a
    terminal."""
    return line.format(**{name: engine.as_typed(name) for name in ("off", "more", "less", "hear", "brief", "stay", "follow")})


def _hooks_quiet(args=None):
    """True when this runs inside a Claude Code session whose hooks do not fire.

    Inside a session a hook event comes just before any command can run, so a
    session with no recent event has not loaded the plugin's hooks. That is
    the case for a session that was already open when the plugin was installed.
    """
    here = os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    asked = getattr(args, "session", None) or ""
    if not here or (asked and vc_state.session_key(asked) != vc_state.session_key(here)):
        return False  # not inside a session, or asked about another one
    if not context.attended():
        return False  # a scripted run is never read, hooks or not
    seen = ownership.last_seen(here)
    return seen is None or time.time() - seen > HOOKS_QUIET_AFTER


def _prompt_hook_quiet(args=None):
    """True when this session is listened to but its start hook never ran: it was open before an update.

    A session open before an update still names the old start hook, which is gone,
    so that hook never runs in it. The reply hook does run, and is not checked here.
    """
    here = os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    asked = getattr(args, "session", None) or ""
    if not here or (asked and vc_state.session_key(asked) != vc_state.session_key(here)):
        return False
    if not context.attended():
        return False
    from vc_agents.claude_code import start_hook
    return not start_hook.started(here)


def _folder(path):
    return os.path.basename((path or "").rstrip("/")) or "-"


def _ago(stamp):
    if not stamp:
        return "-"
    seconds = max(0, int(time.time() - stamp))
    if seconds < 90:
        return "now"
    if seconds < 5400:
        return "%d min ago" % (seconds // 60)
    if seconds < 172800:
        return "%d h ago" % (seconds // 3600)
    return "%d days ago" % (seconds // 86400)


# --- sessions ------------------------------------------------------------------

def _session_lines():
    """The sessions seen so far, newest first, one line each, for `vc doctor`; the main session, the one with the voice,
    is marked."""
    rows = ownership.sessions()
    if not rows:
        return ["no sessions seen yet"]
    lines = ["sessions, newest first (* is the main session, the one with the voice):"]
    for number, row in enumerate(rows[:SESSIONS_SHOWN], 1):
        mark = "*" if row["owner"] else " "
        title = (" " + row["title"][:60]) if row["title"] else ""
        lines.append(f"  {mark} {number:>2}  {_folder(row['cwd']):<24} {_ago(row['seen']):<12} {row['session'][:8]}{title}")
    if len(rows) > SESSIONS_SHOWN:
        lines.append("  and %d more" % (len(rows) - SESSIONS_SHOWN))
    return lines


# --- the voice -------------------------------------------------------------------

def stay(args):
    """`vc stay`: the voice moves to the session this is typed in and stays there, until `vc follow` or another `stay`."""
    session = getattr(args, "session", None)
    if not session:
        print("Type it in the session that should have the voice.")
        return 1
    from vc_agents.claude_code import sessions
    sessions.come_here(session, None, settings.load(), pin=True)
    print(_typed("The voice stays in this session now, whatever you do elsewhere. Type {follow} to let it follow "
                 "you again."))
    return 0


def follow(_args):
    """`vc follow`: the hold of `vc stay` ends, and the voice follows the user again."""
    from vc_agents.claude_code import sessions
    if sessions.unpin():
        print("The voice follows you again: a message or an answer in a session brings it there.")
    else:
        print("The voice was not held: it follows you.")
    return 0


def off(_args):
    """`vc off`: the master switch, and the first time ever, the suggestion of Ping."""
    code = engine.turn_off()
    marker = os.path.join(vc_state.VC_HOME, SUGGESTED)
    if code != 0 or modes.pings(settings.load()) or os.path.exists(marker):
        return code
    try:
        vc_state.ensure_dirs()
        with open(marker, "w", encoding="utf-8") as handle:
            handle.write(str(int(time.time())))
        os.chmod(marker, 0o600)
    except OSError:
        pass  # said again next time, which is better than never
    print(_typed(PING_SUGGESTION))
    return code


# --- what is read ----------------------------------------------------------------

def brief_command(args):
    """`vc brief [on | off]`: the agent gives a spoken version of each final reply; with no word it turns the other way."""
    wanted = getattr(args, "state", None)
    if platforms.IS_WINDOWS and wanted != "off":
        print(modes.BRIEF_NOT_WINDOWS)
        return 0
    on = (not settings.load().get("brief")) if wanted is None else wanted == "on"
    vc_state.save_config({"brief": on})
    print(modes.describe(settings.load()))
    if on:
        _brief_chosen(args)
    return 0


def _brief_chosen(args):
    """`vc brief`: say what the agent is asked, and try Brief again in this session if it did not work here."""
    from vc_agents.claude_code import brief
    session = getattr(args, "session", None) or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if session:
        try:
            brief.retry(session)
        except OSError:
            pass
    print(brief.CHOSEN)


# Said by `vc hear` alone, after what is heard, and by `vc` (see _switches): how to change how much you hear.
HEAR_HINT = ("To change how much you hear, type {hear} pings, replies, updates or everything (experimental), "
             "or {more} or {less}.")
# And how to change how a reply is read: in brief is Brief on, in full is Brief off.
BRIEF_HINT = {False: "Type {brief} on to read a reply in brief.", True: "Type {brief} off to read a reply in full."}
HEAR_REFUSAL = "It takes pings, replies, updates or everything (experimental)."
# Said by `vc hear --json` with a level: the object says what is set, and setting it is `vc hear LEVEL`.
JSON_ALONE = "`--json` says what is set: type {hear} --json alone."


def hear(args):
    """`vc hear [pings | replies | updates | everything]`: what is heard; with a name, set it. Like `more` and `less`,
    setting it turns the voice on when it is off. With --json and no name, both settings as one object (modes.state)
    for a program such as the reader apps' menu, which shows them as How Much You Hear and How a Reply Is Read."""
    word = getattr(args, "what", None)
    if getattr(args, "json", False):
        if word is not None:
            print(_typed(JSON_ALONE))
            return 1
        print(json.dumps(modes.state(settings.load())))
        return 0
    if word is None:
        config = settings.load()
        print(modes.describe(config))
        print(_typed(HEAR_HINT + " " + BRIEF_HINT[bool(config.get("brief"))]))
        return 0
    rung = modes.rung_named(word.strip().lower())  # a capital letter is no other word
    if rung is None:
        # The four words are said: `final` and `steps`, the names the setting has, are near enough to try.
        print(_typed("`hear` does not take `%s`. " % word + HEAR_REFUSAL))
        return 1
    return _heard(args, rung)


def more(args):
    """`vc more`: one rung up the ladder."""
    return _climb(args, 1)


def less(args):
    """`vc less`: one rung down the ladder."""
    return _climb(args, -1)


# Said by `vc more` when it reaches the steps in a session of the command line or VS Code where the task tools are
# not turned on: Claude Code turns them on by itself only for some Claude models (README, "Steps"), and the steps
# of a task list come from them. The desktop app's own task list needs nothing.
TASK_TOOLS = ("The steps of a task list need Claude Code's task tools, which are on by default only for some "
              "Claude models. If you hear none, set CLAUDE_CODE_ENABLE_TODO_TOOLS=1 in the env of your Claude Code "
              "settings.")


def _task_tools_off():
    """True inside a session of the command line or VS Code that has not turned the task tools on."""
    entry = os.environ.get("CLAUDE_CODE_ENTRYPOINT") or ""
    wanted = (os.environ.get("CLAUDE_CODE_ENABLE_TODO_TOOLS") or "").strip().lower()
    return bool(entry) and entry != "claude-desktop" and wanted not in ("1", "true", "yes", "on")


def _climb(args, by):
    """Move one rung. While the voice is off this turns it on, and says so: `vc off` offers Ping instead of silence
    ()."""
    rung = modes.step(settings.load(), by)
    if rung is None:
        print(_typed(ENDS[by]))
    return _heard(args, rung)


def _heard(args, rung):
    """Set the rung (None: it stays as it is) and say what is heard now. While the voice is off this turns it on."""
    if rung is not None:
        vc_state.save_config({"ladder": rung})
    config = settings.load()
    print(modes.describe(config))
    if vc_state.is_disabled():
        engine.turn_on(args)
    if rung == "steps" and modes.reads_steps(config) and _task_tools_off():
        print(TASK_TOOLS)
    return 0


def codex_command(args):
    """`vc codex [install | remove]`: Voice Companion's hooks in Codex's own hooks file (see codex/install.py)."""
    from vc_agents.codex import install as codex_install
    return codex_install.command_line(args)


def dsh_command(args):
    """`vc dsh [install | remove]`: Voice Companion's plug-in in DeepSeek Harness (see dsh/install.py)."""
    from vc_agents.dsh import install as dsh_install
    return dsh_install.command_line(args)


def _switches(config):
    """What to type to change what is heard, for the state `vc` shows: the other modes, the ladder, the switch."""
    typed = engine.as_typed
    if vc_state.is_disabled():
        return "The voice is off. Type %s to turn it on." % typed("on")
    brief = bool(config.get("brief"))
    return ("%s Type %s to read a reply %s, %s to stop the voice, or %s for the commands."
            % (_typed(HEAR_HINT), typed("brief off" if brief else "brief on"), "in full" if brief else "in brief",
               typed("off"), typed("help")))


class AgentProfile(engine.Profile):
    settings = settings.SETTINGS
    commands = dict(more=more, less=less, hear=hear, brief=brief_command, confirm=confirm.command, off=off, stay=stay,
                    follow=follow, here=stay, free=follow, attended=attended_command, codex=codex_command,
                    dsh=dsh_command)

    @property
    def help_lines(self):
        return _help_lines()

    def add_parsers(self, sub):
        for name in ("more", "less", "stay", "follow") + tuple(ALIASES):
            sub.add_parser(name)
        hear_parser = sub.add_parser("hear")
        hear_parser.add_argument("what", nargs="?", default=None)  # hear() says which words it takes
        hear_parser.add_argument("--json", action="store_true", help="both settings as one JSON object, for a menu")
        for name in ("brief", "confirm", "attended"):
            sub.add_parser(name).add_argument("state", nargs="?", choices=("on", "off"), default=None)
        codex_parser = sub.add_parser("codex")
        codex_parser.add_argument("action", nargs="?", choices=("install", "remove"), default=None)
        codex_parser.add_argument("--codex-home", default=None, help="Codex's folder, if not ~/.codex or CODEX_HOME")
        dsh_parser = sub.add_parser("dsh")
        dsh_parser.add_argument("action", nargs="?", choices=("install", "remove"), default=None)
        dsh_parser.add_argument("--dsh-home", default=None, help="DeepSeek Harness's folder, if not ~/.dsh or DSH_HOME")

    def changed(self, name, value):
        if name == "confirm" and not value:
            confirm.drop_waiting()  # `vc config confirm off` turns it off as `vc confirm off` does

    def status(self, args):
        owner = ownership.owner()
        rows = {row["session"]: row for row in ownership.sessions()}
        where = _folder(rows.get(owner, {}).get("cwd")) if owner else None
        config = settings.load()
        head = " owner=%s" % (owner or "none") + (" (%s)" % where if where else "")
        head += " hear=%s brief=%s" % (modes.hearing(config), "on" if config.get("brief") else "off")
        notes = [modes.describe(config), _switches(config)]
        if confirm.enabled(config):
            notes.append(confirm.status_note())
        asked = getattr(args, "session", None)
        if _hooks_quiet(args):
            notes.append(HOOKS_QUIET)
        else:
            if _prompt_hook_quiet(args):
                notes.append(PROMPT_HOOK_QUIET)
            if asked and owner and vc_state.session_key(asked) != owner:
                notes.append(_typed("This session pings: another session has the voice, the one you last acted in. "
                                    "Type {stay} to bring it."))
        from vc_agents.claude_code import sessions
        if sessions.pinned():
            notes.append(_typed("The voice stays where {stay} put it. Type {follow} to let it follow you again."))
        if asked and modes.briefs(config):
            from vc_agents.claude_code import brief
            if brief.cannot_brief(asked):
                notes.append(brief.NOT_HERE)
        return head, notes

    def checks(self, args):
        found = []
        if os.environ.get("CLAUDE_CODE_SESSION_ID"):
            found.append((not _hooks_quiet(args), "hooks are running in this session",
                          "Type /reload-plugins, or start a new session."))
            if not _hooks_quiet(args):
                found.append((not _prompt_hook_quiet(args), "the prompt hook runs in this session",
                              "Type /reload-plugins, or start a new session."))
        found.append((None, "plugin: version %s, in %s" % (_plugin_version(), ROOT), None))
        if platforms.IS_WINDOWS:
            python = private_python()
            if python:
                found.append((True, "Python: %s" % python, None))
            else:
                found.append((False, "Python: the engine's own Python is not installed; there is no %s" %
                              os.path.join(vc_state.VC_HOME, "python", "python.exe"),
                              "Run install.ps1 once in the Voice Companion engine's folder. Until then the hooks do "
                              "nothing."))
            found.append((None, modes.BRIEF_NOT_WINDOWS, None))
        if os.environ.get("VC_WSL_BRIDGE") == "1":
            found.append((True, "WSL bridge: commands from WSL %s run on Windows, through Windows Python"
                          % (os.environ.get("VC_WSL_DISTRO") or "here"), None))
        owner = ownership.owner()
        found.append((None, "main session: %s" % (
            owner or "none yet; the next session that starts or that you send a message in becomes it"), None))
        found.extend((None, line, None) for line in _session_lines())
        try:
            from vc_agents.codex import install as codex_install
            found.extend(codex_install.doctor_lines())
        except Exception:
            pass  # what Codex has is a courtesy of the checks: it never breaks them
        try:
            from vc_agents.dsh import install as dsh_install
            found.extend(dsh_install.doctor_lines())
        except Exception:
            pass  # and so is what DeepSeek Harness has
        config = settings.load()
        found.append((None, "hear: %s, brief: %s" % (modes.hearing(config), "on" if config.get("brief") else "off"),
                      None))
        return found


def _plugin_version():
    """The version of this plugin, as its manifest says. The engine copy it carries has a version of its own."""
    try:
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), "r", encoding="utf-8") as handle:
            return json.load(handle).get("version") or "unknown"
    except (OSError, ValueError, AttributeError):
        return "unknown"


def private_python():
    """The engine's own interpreter for the hooks on Windows: the private environment `vc setup` made, or the
    Python that install.ps1 put in %VC_HOME%\\python. None when neither is there (and always off Windows)."""
    if not platforms.IS_WINDOWS:
        return None
    for path in (os.path.join(vc_state.VC_HOME, "venv", "Scripts", "python.exe"),
                 os.path.join(vc_state.VC_HOME, "python", "python.exe")):
        if os.path.isfile(path):
            return path
    return None


PROFILE = AgentProfile()


def help_text():
    return engine.help_text(PROFILE)


def main(argv=None):
    settings.register()
    if os.environ.get("CLAUDE_CODE_SESSION_ID"):
        # Run inside a session, as by the agent's Bash: what it prints is for someone who types /vc there.
        engine.TYPED = SLASH
    return engine.main(argv, PROFILE)


def run(argv):
    """Run a command typed in a session, in-process, and return (exit code, printed text).

    The start hook runs a typed `/vc` line this way, so the commands it names are written `/vc ...`.
    """
    settings.register()
    before, engine.TYPED = engine.TYPED, SLASH
    try:
        return engine.run(argv, PROFILE)
    finally:
        engine.TYPED = before


if __name__ == "__main__":
    raise SystemExit(main())
