#!/usr/bin/env python3
"""The hook at the start of a session and of each turn, for Voice Companion in Claude Code.

Registered on two events:
  * SessionStart - notes the session, keeps the shared `vc` command and the
    record of where this plugin lives, and asks the helpers of an older plugin
    folder to leave. A session that starts or comes back has its tool servers
    connected anew, so Brief mode is tried there again (see brief.py).
  * UserPromptSubmit - runs a typed `/vc ...` line at once, without a model
    turn, always; moves the voice to this session when the prompt is the user's own
    message, silently, and stops what the voice was reading (see sessions.py:
    the voice follows the user); stops what is still being read here, because
    the user has moved on, always; forgets a question kept for a turn that never
    stopped, and a reply Brief held for it; starts loading an engine voice,
    because a reply is coming; and at the rung of steps arms the turn's
    heartbeat and, for the user's own message, plays a short sound that says it
    arrived (see step_hook.py).

Both events write the session's record of where it stands, which Next says
when nothing is newer. On either event the session that has the voice says the
first-run line, once ever, and shows it: a line for the user. A typed `/vc`
shows the state and says nothing: `/vc` is for settings, and the spoken state
is Next when there is nothing newer (the owner's word, 2026-11-28). The agent is
told nothing: this hook never adds to the conversation. The prompt is only
matched against `/vc` and against the marks of a prompt Claude Code sends by
itself; nothing of the conversation is stored. Scripted runs are never read,
and nothing here changes them.
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]

from voice_companion import ownership  # noqa: E402
from voice_companion import platforms  # noqa: E402
from voice_companion import state as vc_state  # noqa: E402
from voice_companion import words  # noqa: E402
from vc_agents import harness  # noqa: E402
from vc_agents import kinds  # noqa: E402
from vc_agents import settings  # noqa: E402
from vc_agents.claude_code import context  # noqa: E402
from vc_agents.claude_code import sessions  # noqa: E402

VC_HOME = vc_state.VC_HOME
# There once the first-run line has been said.
FIRST_RUN = os.path.join(VC_HOME, "first-run")
# Per session: whether this hook has run in it.
STATE = os.path.join(VC_HOME, "start-state.json")
MAX_SESSIONS = 100

# The first-run line, from the word list: how to stop a reading, and how to change what is read. Without the
# media keys the play key does nothing, so its other line names the typed command. The word list writes the
# line as it is said, "slash V C", since the rulebook would read "/vc" as "this", as it reads a path; the
# line shown in the session writes the command.
SETUP_LINE = " For Siri voices and the media keys, run /vc setup once."
# On a machine with no system voices (Linux) nothing is heard until a speech engine is installed. The first-run line
# cannot be said then, so what is shown says so and names the command that sets a voice up.
NO_VOICE_LINE = ("Voice Companion reads replies aloud, but no voice is installed yet, so nothing is heard. "
                 "Type /vc setup piper to install one.")
SAID_COMMAND = ("slash V C", "/vc")
# A typed command runs inside this hook, and Claude Code waits for the hook. Which lines are typed commands,
# and which of them take too long for a hook, is commands.py's: capitals, the closing marks of dictation and the
# slash do not count.
PATIENCE = 2.5


def _load_state():
    data = vc_state.read_json(STATE)
    return data if isinstance(data, dict) else {}


def _save_state(state):
    if len(state) > MAX_SESSIONS:
        ordered = sorted(state, key=lambda key: state[key].get("at", 0) if isinstance(state[key], dict) else 0)
        for key in ordered[:-MAX_SESSIONS]:
            state.pop(key, None)
    try:
        vc_state.write_json(STATE, state)
    except OSError:
        pass


def _show(message):
    """Write a line for the user. It is shown in the session; the agent never sees it."""
    if message:
        sys.stdout.write(json.dumps({"systemMessage": message}, ensure_ascii=False))


def _has_pyobjc():
    """True when PyObjC is there, which Siri voices and the media keys need."""
    try:
        import importlib.util
        return importlib.util.find_spec("AVFoundation") is not None
    except (ImportError, ValueError):
        return False


def first_line(pyobjc, media_keys, mac=None):
    """(the first-run line as it is shown, as it is said), for a Mac with or without PyObjC and the media keys.

    PyObjC is a Mac's: the line that sends someone to `/vc setup` for Siri voices is not shown on Linux.
    """
    said = words.say("first_run" if pyobjc and media_keys else "first_run.no_keys")
    mac = sys.platform == "darwin" if mac is None else mac
    return said.replace(*SAID_COMMAND) + ("" if pyobjc or not mac else SETUP_LINE), said


def _has_voice():
    """False on a machine with no system voices (Linux) while no speech engine is installed: nothing can be heard."""
    if sys.platform == "darwin":
        return True
    try:
        from voice_companion import engines
        return any(engines.installed(name) for name in engines.AUTO_ENGINES)
    except Exception:
        return True  # the engine cannot be asked: say nothing that may not be true


def _no_voice_line(session_id):
    """The line that says no voice is installed, once in each session, until one is. It uses up nothing else."""
    state = _load_state()
    entry = state.get(session_id) if isinstance(state.get(session_id), dict) else {}
    if entry.get("no_voice"):
        return None
    entry["no_voice"] = int(time.time())
    state[session_id] = entry
    _save_state(state)
    return NO_VOICE_LINE


def _first_run(session_id, config):
    """Say the first-run line in this session's voice and return it to be shown, the first time only; None after that.

    Where no voice is installed, nothing is said and the first-run line is kept for later: the session is told
    once that there is no voice, and the line is said when the first voice is there.
    """
    if os.path.exists(FIRST_RUN):
        return None
    if not _has_voice():
        return _no_voice_line(session_id)
    try:
        vc_state.ensure_dirs()
        with open(FIRST_RUN, "w", encoding="utf-8") as handle:
            handle.write(str(int(time.time())))
        os.chmod(FIRST_RUN, 0o600)
    except OSError:
        return None
    shown, said = first_line(_has_pyobjc(), config.get("media_keys", True))
    if not _say(session_id, said, "first-run-%d" % int(time.time()), config):
        # The controller was not reached, so nothing was said: the next prompt tries again.
        try:
            os.unlink(FIRST_RUN)
        except OSError:
            pass
    return shown


def _say(session_id, line, reading_id, config):
    """Say a line of Voice Companion's own at once, as a prompt line is said. Silence when it cannot be.

    Return False when the controller was never reached, or answered that it did not
    take the line (`added` false, as while a microphone is in use); a controller that
    may have taken it (it timed out) counts as having it.
    """
    from voice_companion import client
    from voice_companion import prepare
    from voice_companion import voices
    try:
        language, voice_language = prepare.languages_of(line, config)
        text = prepare.prepare(line, language, voice_language, config)
        client.PATIENCE = PATIENCE
        answer = client.enqueue(session_id, text, reading_id, config.get("voice") or voices.AUTO,
                                vc_state.speech_rate(config), kind=kinds.PROMPT,
                                language=voice_language)
    except (OSError, ValueError):
        return False
    if answer.get("ok") and answer.get("added") is False and not answer.get("duplicate"):
        return False
    return answer.get("sent") is not False


def _mark_started(session_id):
    """Note that this hook has run in the session: a session open before an update never runs it."""
    state = _load_state()
    entry = state.get(session_id) if isinstance(state.get(session_id), dict) else {}
    if entry.get("started"):
        return
    entry.update(started=int(time.time()), at=int(time.time()))
    state[session_id] = entry
    _save_state(state)


def started(session_id):
    """True when this hook has run in the session, so its typed commands and prompts reach the plugin."""
    entry = _load_state().get(session_id)
    return isinstance(entry, dict) and bool(entry.get("started"))


def _forget_question(session_id):
    """The user has moved on, so a question kept for a turn that never stopped is not read later."""
    from vc_agents.claude_code import reply_hook
    try:
        reply_hook.forget_question(session_id)
    except (OSError, ValueError):
        pass


def _brief_fresh(session_id):
    """A session that starts or comes back connects its tool servers anew: Brief is tried there again."""
    from vc_agents.claude_code import brief
    try:
        brief.forget(session_id)
    except (OSError, ValueError):
        pass


def _brief_moved_on(session_id):
    """The user has moved on, so a reply Brief held for a turn that was interrupted is not kept."""
    from vc_agents.claude_code import brief
    try:
        brief.drop_held(session_id)
    except (OSError, ValueError):
        pass


def _run_command(prompt, session_id):
    """Run a typed `/vc ...` line right here. Return its output, or None."""
    from vc_agents.claude_code import commands
    typed = commands.words(prompt)
    if typed is None:
        return None
    if commands.slow(typed):
        return None
    from voice_companion import client
    from vc_agents import cli
    client.PATIENCE = PATIENCE
    _code, output = cli.run(["--session", session_id] + typed)  # no words at all shows the state
    return output.strip() or "Done."


def _hush(session_id):
    """A new prompt means the user has moved on: stop what is still playing.

    The prompt lines of other sessions are kept while one of them still waits for the user in
    its turn, since that agent is blocked until the user answers (decision 21): one that waits
    behind the reading is said at once, and one that is being said is said to its end. When no
    other session waits, they are stale, the user answered in that window, and they go too.
    """
    from voice_companion import client
    try:
        if client.is_available(session_id):
            fields = {"keep": [kinds.PROMPT]} if sessions.waiting_elsewhere(session_id) else {}
            client.command(session_id, "interrupt", **fields)
    except (OSError, ValueError):
        pass


def _warm_engines(config):
    """A prompt was sent, so a reply is coming: have an engine voice ready."""
    chosen = [config.get("voice")] + list((config.get("voices") or {}).values())
    wanted = sorted({value for value in chosen if isinstance(value, str) and ":" in value
                     and not value.startswith("com.apple.")})
    if not wanted:
        return  # the usual case: no engine voice, nothing to load
    try:
        from voice_companion import engines
        for name in sorted({engines.split(value)[0] for value in wanted} - {None}):
            engines.warm(next(value for value in wanted if engines.split(value)[0] == name))
    except Exception:
        pass  # warming is a courtesy; speech starts the engine anyway


def _plugin_moved(only_if_gone=False):
    """After a plugin update, long-lived helpers still run the old code.

    The shared `vc` command is kept at its stable path, and this plugin's
    folder is recorded where it can be found when the standalone reader is not
    installed. When the folder moved, the helpers that run the engine copy of
    the old folder are asked to finish and leave. The reader's, if it is
    installed, run other code and are left alone.

    A session start always records this folder. A prompt (`only_if_gone`) records it only where no
    folder is recorded or the recorded one is gone: a plugin installed or updated in an open session
    starts no session, and until then `vc` and the reader app took the plugin for absent. Two sessions
    of two versions that both still exist do not take the record from each other at every prompt.
    """
    try:
        vc_state.ensure_cli_shim()
        before = vc_state.recorded_plugin_root()
        if only_if_gone and before and os.path.isfile(os.path.join(before, "bin", "vc")):
            return
        if not vc_state.record_plugin_root(ROOT):
            return
    except OSError:
        return
    if before:
        from voice_companion import client
        client.retire_all(only_root=os.path.join(before, "vendor"))


def main():
    platforms.utf8_stdio()
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else {}
    except Exception:
        return 0
    if not isinstance(data, dict):
        return 0
    if harness.codex(data):
        from vc_agents.codex import hooks as codex_hooks
        return codex_hooks.run("start", data)  # Codex runs this script too: its events are told apart there

    event = data.get("hook_event_name")
    if event not in ("SessionStart", "UserPromptSubmit"):
        return 0
    if data.get("agent_id"):
        return 0  # a helper agent's events are not the conversation the user hears
    session_id = str(data.get("session_id") or "unknown")
    sessions.use_language(session_id)  # the lines of this process, in the session's language
    cwd = data.get("cwd")
    prompt = data.get("prompt") if isinstance(data.get("prompt"), str) else ""
    if not context.attended():
        return 0  # a scripted run: nobody is listening
    config = settings.load()
    _mark_started(session_id)
    if event == "UserPromptSubmit" and not sessions.automated(prompt, session_id, cwd):
        _forget_question(session_id)  # the user has moved on (a prompt Claude Code sent by itself is no sign of that)
        _brief_moved_on(session_id)

    source = None
    if event == "UserPromptSubmit":
        _plugin_moved(only_if_gone=True)
    if event == "SessionStart":
        _plugin_moved()
        source = data.get("source") if isinstance(data.get("source"), str) else None
        if source in ("startup", "resume"):
            _brief_fresh(session_id)
    ownership.touch(session_id, cwd, data.get("session_title"), source=source)

    if event == "UserPromptSubmit":
        output = _run_command(prompt, session_id)
        if output is not None:
            sys.stdout.write(json.dumps({
                "decision": "block",
                "reason": output,
                "hookSpecificOutput": {
                    "hookEventName": event,
                    "suppressOriginalPrompt": True,
                },
            }, ensure_ascii=False))
            return 0

    title = data.get("session_title") if isinstance(data.get("session_title"), str) else None
    transcript_path = data.get("transcript_path") if isinstance(data.get("transcript_path"), str) else None
    own = sessions.own_message(data)
    # The record names the session as its pings will: the title Claude Code hands over, else its transcript's.
    # Where the session runs is found once, and again when it starts or comes back: its name says it (places.py).
    sessions.note_place(session_id, refresh=event == "SessionStart" and source != "compact")
    if event == "SessionStart":
        sessions.note_start(session_id, cwd, title, source, transcript_path)
    else:
        sessions.note_prompt(session_id, cwd, title, own, transcript_path)
    from vc_agents.claude_code import command_output
    command_output.start(session_id, transcript_path)  # /recap and the like run no hook: their output is watched for
    if own:
        # The voice follows the user: this session is current now, and what the one it left
        # was reading stops. Silently.
        from voice_companion import client
        client.PATIENCE = PATIENCE
        sessions.come_here(session_id, transcript_path, config)

    # A session that starts takes a voice nobody has: after /clear the session that goes on in
    # the window takes it at once (ownership's hand-off), and after a restart the first one that
    # opens. A compaction is no start, and a prompt takes nothing: the user's own message moved
    # the voice above already.
    owner = ownership.is_owner(session_id, cwd, claim=event == "SessionStart" and source != "compact")
    if vc_state.is_disabled() or not owner:
        return 0

    if own:
        _hush(session_id)  # the user's own message always stops what is still being read
    if event == "UserPromptSubmit":
        _warm_engines(config)
        # At the rung of steps, the turn's heartbeat ("Still working.") is armed in the background, and the
        # user's own message is greeted with a short sound.
        from vc_agents.claude_code import step_hook
        step_hook.turn_starts(data, config, received=own)
    _show(_first_run(session_id, config))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(0)
