#!/usr/bin/env python3
"""Voice Companion in Codex: what each event of Codex's hooks does.

Codex runs the add-on's hook scripts, the ones Claude Code runs (vc_agents/claude_code/*_hook.py): from the
hooks file `vc codex install` writes (install.py), or from the plugin's own hooks.json, which Codex reads as Claude
Code does. Each script hands an event of Codex here (harness.py tells which agent ran it), with its own name. The
plugin registers two scripts on some events, so one name stands for each event here and the others do nothing:

  start    SessionStart, UserPromptSubmit
  reply    PreToolUse, Stop
  prompt   PermissionRequest
  step     PostToolUse
  session  SessionEnd, Interrupt
  confirm  nothing: Confirm needs the unlock tool of the plugin's server, which Codex does not start

What is said is what Claude Code's hooks say, through the same functions, so that the voice, the levels of
`vc hear`, the keys and the engine behave the same:
  * Stop reads the final reply (`last_assistant_message`) in the session that has the voice, the one the user
    last wrote in; every other session pings through that voice. With Brief on the agent is asked once for a
    spoken version, which is read in its place (brief.py).
  * UserPromptSubmit moves the voice to the session, silently, and stops what was still being read.
  * PermissionRequest says "Approval needed: ..." and a question to the user (`request_user_input`, at its
    PreToolUse) says "Question: ...", here or after the session's name elsewhere.
  * PreToolUse reads what the agent wrote before the call, its updates, when the level is updates or above: the
    "commentary" of the turn in Codex's record (rollout.py). A record that cannot be read says nothing.
The session's name and its record are sessions.py's.

When the hooks file has Voice Companion's hooks, the plugin's hooks stand down, so that nothing is said twice.
Every hook ends at once: what takes time is done by a process of its own, as in Claude Code.
"""
import hashlib
import json
import os
import sys
import time

from voice_companion import ownership
from voice_companion import platforms
from voice_companion import state as vc_state
from vc_agents import kinds
from vc_agents import modes
from vc_agents import pings
from vc_agents import prompts
from vc_agents import settings
from vc_agents.codex import sessions as codex_sessions

# Codex's tool for a question to the user. Its input has AskUserQuestion's shape: questions, each with options.
QUESTION_TOOLS = ("request_user_input",)


def _text(value):
    return value if isinstance(value, str) else ""


def _write(output):
    sys.stdout.write(json.dumps(output, ensure_ascii=False))
    sys.stdout.flush()


def _background(work, *args):
    """Do `work` in a process of its own, so that Codex does not wait for the voice. Never fails."""
    from vc_agents.claude_code import reply_hook
    if platforms.IS_WINDOWS:
        # No fork on Windows: a detached copy of the hook runs the work, told what to do on its standard input.
        try:
            reply_hook.call_in_background(work, args)
        except OSError:
            try:
                work(*args)  # no detached worker could start: do it here, as the hook's own
            except Exception:
                pass
        return
    try:
        worker = reply_hook.detach()
    except OSError:
        try:
            work(*args)
        except Exception:
            pass
        return
    if not worker:
        os.wait()
        return
    try:
        work(*args)
    except BaseException:
        pass
    finally:
        os._exit(0)


def question_line(tool_name, tool_input):
    """The line of a question the call puts to the user ("Question: Which one?"), or None for any other call."""
    if tool_name in QUESTION_TOOLS or (isinstance(tool_name, str) and tool_name.endswith("request_user_input")):
        return prompts.dialog_line(prompts.ASK, tool_input)
    return None


# --- saying ------------------------------------------------------------------------------------------------------

def _updates_read(session_id, turn):
    """True when updates of this turn were read before its end: the final reply is then announced."""
    from vc_agents.claude_code import reply_hook
    found = reply_hook.load_state().get("sessions")
    entry = found.get(vc_state.session_key(session_id)) if isinstance(found, dict) else None
    return isinstance(entry, dict) and bool(turn) and entry.get("turn") == turn and int(entry.get("updates") or 0) > 0


def read_final(text, session_id, turn, config):
    """Read a final reply in this session's voice, as Claude Code's Stop reads one (reply_hook.read_final)."""
    from vc_agents.claude_code import reply_hook
    after = _updates_read(session_id, turn)
    finished = reply_hook._finish_turn(text, session_id, None, turn, text)
    if finished is None or vc_state.is_disabled():
        return
    question, replies, reading_id, _after = finished
    made = reply_hook._final_reading((text or "").strip(), question, config, after, replies, session_id)
    if made is None:
        return
    said, segments, voice_language, seconds = made
    if reply_hook._enqueue_text(session_id, said, reading_id, kinds.FINAL, config, voice_language, segments=segments):
        reply_hook._spoke(session_id, seconds)


def ping(text, session_id, target, turn, config):
    """Say the end of a turn as a ping through the voice of `target`: the session's name and its first paragraph."""
    from vc_agents.claude_code import reply_hook
    reply_hook.ping_final(text, session_id, target, codex_sessions.name(session_id), None, turn, config, said=text)


def say_elsewhere(session_id, line, seed, config):
    """Say what waits in a session that does not have the voice: its name, then the line, through the voice."""
    from vc_agents.claude_code import reply_hook
    from vc_agents.claude_code import sessions
    said = reply_hook.say_commands(pings.elsewhere(codex_sessions.name(session_id), line))
    language, voice_language = reply_hook._languages(said, config)
    text = reply_hook.prepare_text(said, language, voice_language, config)
    digest = hashlib.sha1("\0".join((str(session_id), str(seed), line)).encode("utf-8", "replace")).hexdigest()
    sessions.deliver(sessions.voice_for(session_id), text, "prompt-" + digest[:16], kinds.PROMPT, config,
                     voice_language, sender=session_id)


def read_updates(data, session_id, config, updates=True):
    """Read what the agent wrote in this turn since the last reading, its updates, from Codex's record.

    Text that is passed over (`updates` false) is marked as read all the same. The first update of a run is
    announced with "Update.", as in Claude Code (reply_hook.read_updates). Return True when something was read.
    """
    from vc_agents.codex import rollout
    path, turn = data.get("transcript_path"), _text(data.get("turn_id"))
    if not (path and turn and os.path.exists(path)):
        return False
    # No wait for the record to settle: Codex has written the text before a call when the call's hook runs.
    return read_notes(rollout.commentary(path, turn), session_id, turn, config, updates=updates)


def read_notes(found, session_id, turn, config, updates=True, agent="codex"):
    """Read the notes of a turn that were not read yet: `found` is [(key, text)], each key one note of the turn.

    What read_updates does once it has the notes, for any agent whose hook can name them (`agent` keeps one
    agent's keys apart from another's). Return True when something was read.
    """
    from vc_agents import cues
    from vc_agents.claude_code import reply_hook
    from vc_agents.claude_code import sessions
    if updates and sessions.waiting(session_id):
        # A permission for this call was asked meanwhile, and its line said: the text that led up to it is passed
        # over, as before a question, so that the wait is the last thing heard.
        updates = False
    now = time.time()
    audible, opens = [], False
    with reply_hook._state_lock() as lock:
        platforms.lock(lock)
        state = reply_hook.load_state()
        spoken = state.get("spoken", [])
        known = set(spoken)
        new = []
        for key, text in found:
            digest = reply_hook._digest("%s\0%s\0%s\0%s\0%s" % (agent, session_id, turn, key, text))
            if digest not in known:
                known.add(digest)
                new.append((digest, text))
        if new:
            state["spoken"] = (spoken + [digest for digest, _text in new])[-reply_hook.MAX_REMEMBERED:]
        entry = reply_hook._entry(state, session_id, now)
        reply_hook._enter_turn(entry, turn, now)
        if updates and new:
            audible = new
            opens = reply_hook._opens_run(entry, now)
            reply_hook._count_update(entry)
        reply_hook.save_state(state)
    body = reply_hook.say_commands("\n\n".join(text for _digest, text in audible))
    if not body.strip():
        return False
    language, voice_language = reply_hook._languages(body, config, session_id)
    text = reply_hook.prepare_text(body, language, voice_language, config)
    if not text:
        return False
    segments = (cues.label("update", voice_language) if opens else []) + cues.body(body, language, voice_language,
                                                                                  config)
    reading_id = reply_hook._digest(",".join(digest for digest, _text in audible))
    if _turn_ended(session_id, turn):
        return False  # the turn's answer came first: an update read after it would be stale
    if reply_hook._enqueue_text(session_id, text, reading_id, kinds.UPDATE, config, voice_language,
                                segments=cues.sent(segments)):
        reply_hook._spoke(session_id, cues.speaking_seconds(text, vc_state.speech_rate(config), voice_language))
    return True


def _end_turn(session_id, turn):
    """Note in the hook state that the turn ended: an update of it that is still on its way is not read after it."""
    from vc_agents.claude_code import reply_hook
    with reply_hook._state_lock() as lock:
        platforms.lock(lock)
        state = reply_hook.load_state()
        reply_hook._entry(state, session_id, time.time())["ended"] = turn
        reply_hook.save_state(state)


def _turn_ended(session_id, turn):
    from vc_agents.claude_code import reply_hook
    found = reply_hook.load_state().get("sessions")
    entry = found.get(vc_state.session_key(session_id)) if isinstance(found, dict) else None
    return isinstance(entry, dict) and bool(turn) and entry.get("ended") == turn


# --- the events ----------------------------------------------------------------------------------------------------

def on_start(data, session_id):
    """SessionStart: the session is named and noted. A session that starts takes a voice nobody has.

    Codex sends it at the session's first prompt, just before UserPromptSubmit."""
    from vc_agents.claude_code import start_hook
    cwd = data.get("cwd")
    source = _text(data.get("source")) or None
    codex_sessions.remember(session_id, data, refresh_place=source in ("startup", "resume", None))
    start_hook._plugin_moved(only_if_gone=True)
    codex_sessions.prune(keep=session_id)
    ownership.touch(session_id, cwd, codex_sessions.name(session_id), source=source)
    codex_sessions.note_start(session_id, source)
    ownership.is_owner(session_id, cwd, claim=source != "compact")


def on_prompt(data, session_id):
    """UserPromptSubmit: the voice comes here, and what it still reads stops (claude_code/start_hook.py)."""
    if data.get("agent_id"):
        return  # a helper's task, not the user's message
    from vc_agents.claude_code import start_hook
    from vc_agents.codex import brief
    from voice_companion import client
    cwd = data.get("cwd")
    config = settings.load()
    codex_sessions.remember(session_id, data, prompt=_text(data.get("prompt")))
    start_hook._plugin_moved(only_if_gone=True)
    codex_sessions.prune(keep=session_id)
    ownership.touch(session_id, cwd, codex_sessions.name(session_id))
    brief.moved_on(session_id)
    codex_sessions.note_prompt(session_id)
    client.PATIENCE = start_hook.PATIENCE
    codex_sessions.come_here(session_id, data, config)
    if vc_state.is_disabled() or not ownership.is_owner(session_id, cwd, claim=False):
        return
    start_hook._hush(session_id)
    start_hook._warm_engines(config)


def _before_tool(data, session_id, line, seed, updates, config):
    if line:
        from vc_agents.claude_code import prompt_hook
        prompt_hook.say_line(session_id, line, seed, config)
    # The update that leads up to a question is not read: the question is the last thing heard.
    read_updates(data, session_id, config, updates=updates and not line)


def on_tool(data, session_id):
    """PreToolUse: a question to the user is said at once; the updates are read at their level."""
    if data.get("agent_id"):
        return
    from vc_agents.codex import brief
    turn = _text(data.get("turn_id"))
    if brief.continuing(session_id, turn):
        return  # Brief's request runs: nothing of it is the session's work
    cwd = data.get("cwd")
    config = settings.load()
    codex_sessions.remember(session_id, data)
    ownership.touch(session_id, cwd, codex_sessions.name(session_id))
    tool_name, tool_input = data.get("tool_name"), data.get("tool_input")
    line = question_line(tool_name, tool_input)
    codex_sessions.note_tool(session_id, tool_name, tool_input, line)
    seed = data.get("tool_use_id") or int(time.time() // 20)
    if vc_state.is_disabled():
        return
    if not ownership.is_owner(session_id, cwd, claim=False):
        if line:
            _background(say_elsewhere, session_id, line, seed, config)
        return
    updates = modes.reads_updates(config)
    if line or updates:
        _background(_before_tool, data, session_id, line, seed, updates, config)


def on_permission(data, session_id):
    """PermissionRequest: "Approval needed: ...", in this session's voice or after its name elsewhere."""
    from vc_agents.claude_code import prompt_hook
    line = prompt_hook.line_for(data)
    if not line:
        return
    helper = data.get("agent_id") if isinstance(data.get("agent_id"), str) else None
    codex_sessions.remember(session_id, data)
    codex_sessions.note_waiting(session_id, line, helper)
    if vc_state.is_disabled():
        return
    config = settings.load()
    seed = "%s|%d" % (_text(data.get("turn_id")), time.time_ns())
    if ownership.is_owner(session_id, data.get("cwd"), claim=False):
        _background(prompt_hook.say_line, session_id, line, seed, config)
    else:
        _background(say_elsewhere, session_id, line, seed, config)


def on_tool_done(data, session_id):
    """PostToolUse: what waited for the user was answered here, so the voice comes here, as a message brings it."""
    helper = data.get("agent_id") if isinstance(data.get("agent_id"), str) else None
    if codex_sessions.note_tool_done(session_id, helper):
        codex_sessions.come_here(session_id, data, settings.load())


def _read_held(text, session_id, turn, config):
    """A reply Brief held is read after all: here when the session has the voice, as a ping elsewhere."""
    from vc_agents.claude_code import sessions
    if ownership.is_owner(session_id, claim=False):
        read_final(text, session_id, turn, config)
    else:
        ping(text, session_id, sessions.voice_for(session_id), turn, config)


def _watch_held(session_id, turn, config):
    """`brief.watch` with its read of a held reply, run by the worker `_background` starts."""
    from vc_agents.codex import brief
    return brief.watch(session_id, turn, lambda held: _read_held(held, session_id, turn, config))


def on_stop(data, session_id):
    """Stop: the final reply is read, or pinged elsewhere, or Brief asks for its spoken version (brief.py)."""
    if data.get("agent_id"):
        return
    from vc_agents.claude_code import sessions
    from vc_agents.codex import brief
    cwd = data.get("cwd")
    turn = _text(data.get("turn_id"))
    message = _text(data.get("last_assistant_message"))
    config = settings.load()
    codex_sessions.remember(session_id, data)
    ownership.touch(session_id, cwd, codex_sessions.name(session_id))
    owner = ownership.is_owner(session_id, cwd, claim=False)
    try:
        outcome = brief.at_stop(data, config, owner)
    except OSError:
        outcome = None  # Brief's records cannot be kept: the reply is read as written
    if outcome != "asked":
        try:
            _end_turn(session_id, turn)
        except OSError:
            pass
    original = outcome[-1] if isinstance(outcome, tuple) else message
    asked = pings.ending_question(original)
    codex_sessions.note_stop(session_id, prompts.question_line(" ".join(asked.split())) if asked else None)
    if outcome == "asked":
        _write(brief.block_output())
        _background(_watch_held, session_id, turn, config)
        return
    if outcome in ("again", "done"):
        return
    if isinstance(outcome, tuple):
        if outcome[0] == "spoken":
            _background(read_final, outcome[1], session_id, turn, config)
        elif outcome[0] == "missed":
            _background(read_final, outcome[1], session_id, turn, config)
        else:
            _background(ping, outcome[1], session_id, sessions.voice_for(session_id), turn, config)
        return
    if not message.strip():
        return
    if owner and not modes.pings(config):
        _background(read_final, message, session_id, turn, config)
    else:
        _background(ping, message, session_id, session_id if owner else sessions.voice_for(session_id), turn, config)


def on_interrupt(data, session_id):
    """Interrupt: the user stopped the turn. It is done, and a reply Brief held for it is not read."""
    from vc_agents.codex import brief
    brief.stopped(session_id, _text(data.get("turn_id")))
    codex_sessions.note_interrupt(session_id)


def on_end(data, session_id):
    """SessionEnd, when Codex sends it: the session gives the voice up, and its records go.

    Unlike Claude Code's (session_hook.end_session), what the voice still reads is left to end: `codex exec` sends
    SessionEnd right after its last reply, which would be cut short. The controller leaves by itself when idle.
    """
    from vc_agents.claude_code import reply_hook
    from vc_agents.claude_code import sessions
    from vc_agents.codex import brief
    ownership.release(session_id, data.get("reason"), data.get("cwd"))
    ownership.forget(session_id)
    sessions.forget(session_id)
    reply_hook.forget_question(session_id)
    codex_sessions.forget(session_id)
    brief.forget(session_id)


HANDLERS = {
    ("start", "SessionStart"): on_start,
    ("start", "UserPromptSubmit"): on_prompt,
    ("reply", "PreToolUse"): on_tool,
    ("reply", "Stop"): on_stop,
    ("prompt", "PermissionRequest"): on_permission,
    ("step", "PostToolUse"): on_tool_done,
    ("session", "Interrupt"): on_interrupt,
    ("session", "SessionEnd"): on_end,
}


def stands_down(environ=None):
    """True for a hook of the plugin's hooks.json while the hooks file has Voice Companion's: those say it all."""
    environ = os.environ if environ is None else environ
    if environ.get("VC_AGENT"):
        return False  # run by the launcher the hooks file names
    from vc_agents.codex import install
    return install.installed_hooks_file() is not None


def _ran(route, session_id, place=None):
    """Note that Codex ran a hook of ours, where the session runs: the proof `vc codex` gives (install.note_run)."""
    from vc_agents.codex import install
    if place is None:
        entry = codex_sessions._load().get(vc_state.session_key(session_id)) or {}
        place = entry.get("place") if isinstance(entry.get("place"), str) else ""
    install.note_run(route, place)


def run(name, data):
    """Do what the hook script `name` does for this event of Codex. Never fails: a hook that fails helps nobody.

    Every hook that Codex runs here is also the proof that Codex trusts the hooks, where its session runs."""
    try:
        handler = HANDLERS.get((name, data.get("hook_event_name")))
        if handler is None:
            return 0
        from vc_agents.codex import install
        route = install.HOOKS_FILE if os.environ.get("VC_AGENT") else install.plugin_route()
        session_id = str(data.get("session_id") or "unknown")
        if stands_down():
            _ran(route, session_id)
            return 0
        entry = None
        if data.get("hook_event_name") not in ("SessionStart", "UserPromptSubmit"):
            entry = codex_sessions._load().get(vc_state.session_key(session_id))
        if not codex_sessions.attended(data, entry=entry):
            scripted = (entry or {}).get("scripted") if entry else codex_sessions.scripted(data.get("transcript_path"))
            _ran(route, session_id, "codex exec" if scripted else "")
            return 0  # `codex exec`: a scripted run, nobody is listening
        from vc_agents.claude_code import sessions
        sessions.use_language(session_id)  # the lines of this process, in the session's language
        handler(data, session_id)
        _ran(route, session_id)
    except SystemExit:
        raise
    except Exception:
        pass
    return 0
