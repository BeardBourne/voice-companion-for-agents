#!/usr/bin/env python3
"""Codex sessions in Voice Companion's lists: their names, their records, and when they leave.

Codex gives a session no name. One is called by its folder, the agent and where it runs (places.py), in the form
Claude Code's sessions take too: "Demo app, Codex in the terminal", "Demo app, Codex in VS Code". In Codex's own
desktop app the place says the agent already: "Demo app in the Codex app". With no place known it is "Demo app,
Codex". Two sessions that would be called the same, one folder in one place, are told apart by the first words of
each one's first prompt, put after the folder: "Demo app, fix the login check, Codex in the terminal". Those few
words are all that is kept of a conversation, in codex-sessions.json, and they go with the session.

Each session has the engine's record of where it stands (standing.py), as a Claude Code session has, with
`agent` "Codex":
  working   from the user's prompt, and at each tool call that waits for nobody, with the call's step;
  waiting   at a permission request (PermissionRequest) and at a question to the user (request_user_input, at its
            call), with the line that was said; it works again when the call ends (PostToolUse) or at the next
            call. A turn that ends on a question waits too, marked `ended`, as in Claude Code;
  done      when the turn ends (Stop); and when the user stops it (Interrupt), marked `stopped`.

Codex says little of a session that ends. `codex exec` sends SessionEnd, and the record goes then; an interactive
session lives on in Codex's background server, so its end comes late or never. Such a session sends nothing
more: its record says what it said last, done most of the time, and it pings nothing, since only an event pings.
It leaves the lists by age (prune): AGE after its last event, or WAITING_AGE when it ended waiting for the user,
whose question may wait all night as a Claude Code session's may.

`codex exec` is a scripted run, as `claude -p` is, and is not read, unless VC_ATTENDED says otherwise: its
record's first line says it (originator "codex_exec", see rollout.py).

Another agent that gives its sessions no name is kept the same way, in the same file: DeepSeek Harness (see
vc_agents/dsh/hooks.py). The launcher of its hook says which agent it is (VC_AGENT, see AGENTS), a session's entry
keeps the agent's name, and everywhere "Codex" is said above, that name is said in its place: "Demo app,
DeepSeek Harness in the browser", "Demo app in the DeepSeek Harness app".
"""
import os
import re
import time

from voice_companion import ownership
from voice_companion import platforms
from voice_companion import standing
from voice_companion import state as vc_state
from vc_agents import pings
from vc_agents import places
from vc_agents.codex import rollout

AGENT = "Codex"
# The other agents whose sessions are kept here, by what the launcher of each one's hook puts in VC_AGENT.
AGENTS = {"dsh": "DeepSeek Harness"}
STATE = os.path.join(vc_state.VC_HOME, "codex-sessions.json")
LOCK = os.path.join(vc_state.VC_HOME, "codex-sessions.lock")
MAX_SESSIONS = 50
# A session that sends no event for this long leaves the lists: Codex may never say that it ended. Two hours
# covers a long tool call and a lunch break, and a session that is still open comes back at its next event.
AGE = 2 * 3600.0
# One that waits for the user stays as long as the engine keeps any record (standing.STALE): a day.
WAITING_AGE = standing.STALE
FIRST_WORDS = 4
FIRST_CHARS = 40
EXEC = "codex_exec"
TUI = "codex-tui"
_OFF = {"0", "false", "no", "off", ""}
_ON = {"1", "true", "yes", "on"}


class _Locked:
    def __enter__(self):
        vc_state.ensure_dirs()
        self.handle = open(LOCK, "a+", encoding="utf-8")
        platforms.lock(self.handle)
        return self

    def __exit__(self, *_exc):
        try:
            platforms.unlock(self.handle)
        finally:
            self.handle.close()
        return False


def _load():
    data = vc_state.read_json(STATE)
    return {key: value for key, value in data.items() if isinstance(value, dict)} if isinstance(data, dict) else {}


def _save(data):
    if len(data) > MAX_SESSIONS:
        keep = sorted(data, key=lambda key: float(data[key].get("seen") or 0))[-MAX_SESSIONS:]
        data = {key: data[key] for key in keep}
    try:
        vc_state.write_json(STATE, data)
    except OSError:
        pass


def agent_of(entry=None, environ=None):
    """The agent a session is of: what its entry says, else what the launcher of this hook says, else Codex."""
    if isinstance(entry, dict) and isinstance(entry.get("agent"), str) and entry["agent"]:
        return entry["agent"]
    environ = os.environ if environ is None else environ
    return AGENTS.get((environ.get("VC_AGENT") or "").strip().lower(), AGENT)


def first_words(prompt):
    """The first words of a prompt, to tell two sessions apart: plain words, at most FIRST_WORDS of them."""
    text = re.sub(r"<[^>\n]{1,200}>", " ", prompt or "")
    found = re.findall(r"[^\W_]+(?:['’-][^\W_]+)*", text)
    said = " ".join(found[:FIRST_WORDS])
    if len(said) > FIRST_CHARS:
        said = said[:FIRST_CHARS].rsplit(" ", 1)[0]
    return said[:1].lower() + said[1:] if said[:1].isupper() and said[1:2].islower() else said


def folder(cwd):
    """A folder as a session's name says it: "demo app"; the home folder is "home folder", never a login name."""
    from voice_companion import words
    if isinstance(cwd, str) and cwd:
        home = os.path.normpath(os.path.expanduser("~"))
        if os.path.normpath(os.path.expanduser(cwd)) == home:
            return words.say("ping.home_folder")
    return pings.folder_words(cwd) or words.say("ping.another_session")


def scripted(path):
    """True for a session `codex exec` runs: its record was written by that program."""
    return rollout.originator(path) == EXEC


def attended(data, environ=None, entry=None):
    """True for a session a person is using; False for `codex exec`, which is a scripted run (see the docstring).

    VC_OFF keeps the hooks out, and VC_ATTENDED says yes or no whatever the session is, as for Claude Code.
    """
    environ = os.environ if environ is None else environ
    if environ.get("VC_OFF", "").strip().lower() in _ON:
        return False
    forced = environ.get("VC_ATTENDED")
    if forced is not None:
        return forced.strip().lower() not in _OFF
    if entry is not None and "scripted" in entry:
        return not entry["scripted"]
    return not scripted(data.get("transcript_path"))


def remember(session_id, data, prompt=None, refresh_place=False):
    """Keep what names the session: its folder, where it runs and the first words of its first prompt. Return it.

    Where the session runs is found once (places.find), at its first event or when it starts again, and kept in
    its record too. So is whether `codex exec` runs it.
    """
    key = vc_state.session_key(session_id)
    now = time.time()
    record = standing.read(session_id)
    agent = agent_of(_load().get(key))
    place = record.get("place") if isinstance(record.get("place"), str) else None
    if place is None or refresh_place:
        found = places.find()
        if found is not None:
            place = found
        elif place is None:
            place = ""
        if not place and rollout.originator(data.get("transcript_path")) == TUI:
            # Codex's terminal program runs its hooks from a server of its own in the background, which no terminal
            # started: its record says it is the terminal's.
            place = places.THE_TERMINAL
        if found is not None or not record:
            standing.update(session_id, place=place, agent=agent)
    with _Locked():
        data_all = _load()
        entry = data_all.get(key) or {}
        cwd = data.get("cwd")
        if isinstance(cwd, str) and cwd:
            entry["folder"] = folder(cwd)
        entry.setdefault("folder", folder(cwd))
        entry["place"] = place
        if agent != AGENT:
            entry["agent"] = agent
        if "scripted" not in entry and data.get("transcript_path"):
            entry["scripted"] = scripted(data.get("transcript_path"))
        words = first_words(prompt) if isinstance(prompt, str) else ""
        if words and not entry.get("words"):
            entry["words"] = words
        entry["seen"] = now
        data_all[key] = entry
        _save(data_all)
    return entry


def name(session_id, entry=None):
    """What the session is called (see the module's docstring)."""
    key = vc_state.session_key(session_id)
    known = _load()
    entry = entry if entry is not None else known.get(key, {})
    base = entry.get("folder") or folder(None)
    place = entry.get("place") or ""
    agent = agent_of(entry)
    now = time.time()
    twin = any(other != key and value.get("folder") == base and (value.get("place") or "") == place
               and agent_of(value) == agent and now - float(value.get("seen") or 0) <= AGE
               for other, value in known.items())
    if twin and entry.get("words"):
        base = "%s, %s" % (base, entry["words"])
    said = base[:1].upper() + base[1:]
    if agent.lower() in place.lower():
        return places.named(said, place)  # the place says the agent already: "Demo app in the Codex app"
    return places.named("%s, %s" % (said, agent), place)


def _note(session_id, **fields):
    fields.update(agent=agent_of(_load().get(vc_state.session_key(session_id))), name=name(session_id))
    standing.update(session_id, **fields)


def note_start(session_id, source=None):
    """A session starts: its name, and nothing is going on in it yet. A compaction is no new start."""
    if source == "compact":
        _note(session_id)
    else:
        _note(session_id, state=None, since=None, step=None, waits=None, helper=None, ended=None, stopped=None)


def note_prompt(session_id):
    """The user's prompt starts a turn: the session works, from now."""
    _note(session_id, state="working", since=time.time(), step=None, waits=None, helper=None, ended=None,
          stopped=None)


def note_tool(session_id, tool_name, tool_input, waits=None):
    """A tool call of the main agent: the session works, with its step; or it waits, for a question."""
    record = standing.read(session_id)
    fields = {"helper": None, "ended": None, "stopped": None}
    if waits:
        fields.update(state="waiting", waits=waits)
    else:
        fields.update(state="working", waits=None)
        if record.get("state") not in ("working", "waiting") or not record.get("since"):
            fields["since"] = time.time()
        from vc_agents.claude_code import sessions
        step = sessions.step_words(tool_name, tool_input)
        if step:
            fields["step"] = step
    _note(session_id, **fields)


def note_waiting(session_id, waits, helper=None):
    """A permission waits for the user; `helper` is the agent_id of a helper that asks."""
    _note(session_id, state="waiting", waits=waits, helper=helper or None, ended=None, stopped=None)


def note_tool_done(session_id, helper=None):
    """A tool call ended: what waited for the user was answered. True when something waited: the user acted here."""
    record = standing.read(session_id)
    if record.get("state") == "waiting" and not record.get("ended") and (not helper or record.get("helper") == helper):
        _note(session_id, state="working", waits=None, helper=None)
        return True
    return False


def note_stop(session_id, waits=None):
    """The turn ended: done, or waiting when it ended on a question for the user (`waits`, its line)."""
    _note(session_id, state="waiting" if waits else "done", waits=waits or None, step=None, helper=None, ended=True,
          stopped=None)


def note_interrupt(session_id):
    """The user stopped the turn (Interrupt): done, and nothing of it waits any more."""
    _note(session_id, state="done", waits=None, step=None, helper=None, ended=True, stopped=True)


def forget(session_id):
    """The session ended: what names it goes. Its record goes with Claude Code's rule (session_hook.end_session)."""
    key = vc_state.session_key(session_id)
    with _Locked():
        data = _load()
        if data.pop(key, None) is not None:
            _save(data)


def prune(now=None, keep=None):
    """Take the Codex sessions that sent nothing for too long out of the lists (see the module's docstring).

    Their record goes, and their line in the list of sessions `vc doctor` shows. Only the sessions kept here are
    looked at, Codex's and DeepSeek Harness's: Claude Code says when its sessions end. `keep` is the session whose event runs now, which is back however
    long it was quiet. Return the keys that went. Never fails.
    """
    now = time.time() if now is None else now
    kept = vc_state.session_key(keep) if keep else None
    gone = []
    try:
        with _Locked():
            data = _load()
            for key, entry in list(data.items()):
                if key == kept:
                    continue
                record = standing.read(key)
                at = record.get("at") if isinstance(record.get("at"), (int, float)) else entry.get("seen")
                waiting = record.get("state") == "waiting"
                if now - float(at or 0) <= (WAITING_AGE if waiting else AGE):
                    continue
                data.pop(key, None)
                gone.append(key)
            if gone:
                _save(data)
        for key in gone:
            standing.forget(key)
            ownership.forget(key)
    except (OSError, ValueError):
        pass
    return gone


def come_here(session_id, data, config):
    """Move the voice to this session, where the user just acted, and make its list its own latest replies.

    As Claude Code's (claude_code/sessions.come_here): `vc stay` in another session holds it there. The list is
    made from the session's record (rollout.final_answers). Return True when the voice moved.
    """
    from vc_agents.claude_code import sessions
    key = vc_state.session_key(session_id)
    held = sessions.pinned()
    if held and held != key:
        return False
    moved = sessions.follow(session_id, config) != key
    if moved and not vc_state.is_disabled():
        relist(session_id, data.get("transcript_path"), config)
    return moved


def relist(session_id, path, config):
    """Make this session's list its latest replies, read from its record, in a process of its own. Never fails."""
    if not path:
        return
    from vc_agents.claude_code import reply_hook
    if platforms.IS_WINDOWS:
        try:
            reply_hook.call_in_background(_relist_now, (session_id, path, config),
                                          module="vc_agents.codex.sessions")
            return
        except OSError:
            _relist_now(session_id, path, config)  # no detached worker could start: do it here
            return
    try:
        worker = reply_hook.detach()
    except OSError:
        return
    if not worker:
        os.wait()
        return
    try:
        _relist_now(session_id, path, config)
    finally:
        os._exit(0)


def _relist_now(session_id, path, config):
    """The work of relist, in the process that makes the list (the worker, or the one hook that could not split)."""
    from vc_agents.claude_code import reply_hook
    try:
        import hashlib
        from voice_companion import client
        from voice_companion import voices
        from vc_agents.claude_code import sessions
        readings = []
        for turn, text in rollout.final_answers(path, sessions.REPLAY_REPLIES):
            made = reply_hook._final_reading(text, None, config)
            if made is None:
                continue
            digest = hashlib.sha1("\0".join((str(session_id), str(turn))).encode("utf-8", "replace")).hexdigest()
            reading = {"reading_id": "list-" + digest[:16], "text": made[0], "language": made[2]}
            if made[1]:
                reading["segments"] = made[1]
            readings.append(reading)
        if readings:
            client.relist(session_id, readings, config.get("voice") or voices.AUTO, vc_state.speech_rate(config))
    except Exception:
        pass
