#!/usr/bin/env python3
"""Say the steps an agent takes, at the rung of steps: true verbose (see modes.py and steps.py).

Registered to run in the background ("async" in hooks.json), so that no tool waits for it:

  PostToolUse         a step that ran for more than ten seconds: "Finished.". It renews the
                      heartbeat, and keeps the words of a step that the task list created.
  PostToolUseFailure  "Failed." A step the user cancels fires none. It renews the heartbeat.
  SubagentStart       notes a helper agent that starts.
  SubagentStop        "The helper is done.", for a helper it saw start. Claude Code's own
                      agents, such as the one that writes the summary of a compaction, are none.
  TaskCompleted       "Finished.": a step of the task list is done.
  PreCompact          "Making room in the conversation."
  StopFailure         the turn ended on an error, and no Stop comes: the record says it is over,
                      "Web app stopped on an error." is said once, in every session and at every
                      rung (a ping from a session without the voice), and its heartbeat ends. A
                      reply that Brief held for a spoken version that will not come now is read
                      as written instead of that line. After a spoken version that did not name
                      the choices of the next-step box's reply buttons, their line is said right
                      after it, before that line, as the Stop would have said it.

At PostToolUse and PostToolUseFailure, in every session and at every rung, a wait that the call
ended is over in the session's record; a helper's call, or a helper that stops, ends only what that
helper asked.

Three more moments are not hooks of this module. The step a tool call starts ("Running the
tests.", "Reading.", "A helper starts: ...") is said from the PreToolUse of reply_hook.py, after
that hook has read what the agent wrote before the call: the agent's own words come first, and the
step is said only when there were none (before_tool). The heartbeat of a turn, "Still working."
after twenty seconds with nothing said, is armed by start_hook.py when the turn starts
(turn_starts), and ended by reply_hook.py at Stop (turn_ends): a session that was open before an
update runs those two hooks and not this one, and its heartbeat must still end with its turn. The
engine keeps the time, since no hook fires while the agent thinks; it also looks in the transcript
for the line of a turn the user stopped with Esc, which fires no hook (STOPPED). The user's own
message is greeted with a short sound when its turn is armed (the plan's "Your message received").

Only the session that has the voice speaks, and only of its main agent: an event with an
`agent_id` is a helper's, except the start and the stop of a helper. A step goes to the engine as
the kind "step": said at once or never, a little quieter, and the same words twice in a
row are said once. Nothing is added to the conversation and nothing is printed: what a PreCompact
hook prints becomes instructions for the summary.

The words of a started task are kept per session in step-state.json, with the lists of the task
tools that send the whole list, the helpers that started and the turn whose heartbeat is armed.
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
from vc_agents import harness  # noqa: E402
from vc_agents import kinds  # noqa: E402
from vc_agents import modes  # noqa: E402
from vc_agents import settings  # noqa: E402
from vc_agents import steps  # noqa: E402
from vc_agents.claude_code import context  # noqa: E402

STATE = os.path.join(vc_state.VC_HOME, "step-state.json")
STATE_LOCK = os.path.join(vc_state.VC_HOME, "step-state.lock")
MAX_SESSIONS = 20
MAX_TASKS = 100
MAX_HELPERS = 20
# The heartbeat: "Still working." after this many seconds with nothing said inside a turn (the plan).
HEARTBEAT_AFTER = 20.0
# What Claude Code writes in the transcript when the user stops a turn with Esc, which fires no hook: a user
# record whose text is "[Request interrupted by user]", or "... for tool use]" when a tool ran. Written as the
# file has it, so that the same words quoted inside a tool's output (escaped there) are no stop, and whole, up to
# the closing quote: Claude Code copies the line into the record of the next turn's first request, after that turn
# was armed, with a newline at its end, and that copy must not end the next turn. The engine looks for them
# before it says "Still working." (the heartbeat's `watch` and `ends_on`).
STOPPED = ('"text":"[Request interrupted by user]"', '"text":"[Request interrupted by user for tool use]"')
# The events this module's hook takes. PreToolUse, UserPromptSubmit and Stop reach it through
# reply_hook and start_hook.
EVENTS = ("PostToolUse", "PostToolUseFailure", "SubagentStart", "SubagentStop", "TaskCompleted", "PreCompact",
          "StopFailure")
HELPER_EVENTS = ("SubagentStart", "SubagentStop")


# --- what is kept ------------------------------------------------------------------------

class _Locked:
    """The step state, read and written under a lock: hooks for parallel tool calls run at once."""

    def __enter__(self):
        vc_state.ensure_dirs()
        self.handle = open(STATE_LOCK, "a+", encoding="utf-8")
        platforms.lock(self.handle)
        found = vc_state.read_json(STATE)
        self.state = found if isinstance(found, dict) else {}
        return self

    def entry(self, session_id):
        """What is kept of one session; the oldest sessions are forgotten past MAX_SESSIONS."""
        key = vc_state.session_key(session_id)
        entry = self.state.get(key)
        if not isinstance(entry, dict):
            entry = self.state[key] = {}
        entry["at"] = time.time()
        if len(self.state) > MAX_SESSIONS:
            ordered = sorted(self.state, key=lambda name: (self.state[name] or {}).get("at", 0)
                             if isinstance(self.state[name], dict) else 0)
            for name in ordered[:-MAX_SESSIONS]:
                self.state.pop(name, None)
        return entry

    def save(self):
        try:
            vc_state.write_json(STATE, self.state)
        except OSError:
            pass

    def __exit__(self, *_exc):
        try:
            platforms.unlock(self.handle)
        finally:
            self.handle.close()
        return False


def _peek(session_id):
    """What is kept of one session, read without the lock: for a look that changes nothing."""
    found = vc_state.read_json(STATE)
    entry = found.get(vc_state.session_key(session_id)) if isinstance(found, dict) else None
    return entry if isinstance(entry, dict) else {}


# --- saying a step -----------------------------------------------------------------------

def say(session_id, key, fields, reading_id, config):
    from vc_agents.claude_code import sessions
    sessions.use_language(session_id)
    """Hand one line of the word list to the engine as a step. Return the engine's answer, or None.

    Nothing is said when the voice moved to another session while this was on its way.
    """
    from voice_companion import client
    from voice_companion import prepare
    from voice_companion import voices
    from voice_companion import words
    holder = ownership.owner()
    if vc_state.is_disabled() or (holder and holder != vc_state.session_key(session_id)):
        return None
    line = words.say(key, **fields)
    language, voice_language = prepare.languages_of(line, config)
    text = prepare.prepare(line, language, voice_language, config)
    if not text.strip():
        return None
    try:
        return client.enqueue(session_id, text, reading_id, config.get("voice") or voices.AUTO,
                              vc_state.speech_rate(config), kind=kinds.STEP,
                              language=voice_language)
    except (OSError, ValueError):
        return None


def _reading_id(*parts):
    """A name for a step that no other step has: a step id that comes again is a duplicate to the engine."""
    import hashlib
    seed = "\0".join(str(part) for part in parts) + "\0%.6f" % time.time()
    return "step-" + hashlib.sha1(seed.encode("utf-8", "replace")).hexdigest()[:16]


# --- the heartbeat -----------------------------------------------------------------------

def _voice(config):
    from voice_companion import voices
    return config.get("voice") or voices.AUTO, vc_state.speech_rate(config)


def arm(session_id, turn, config, start=False, transcript=None, chime=False):
    """Arm or renew the heartbeat of a turn in the engine. With `start`, start a controller if none listens.

    A renewal also tells the engine that nothing waits for the user any more: a prompt line
    holds the heartbeat until then. With the `transcript`, the engine sees a turn the user
    stopped with Esc (STOPPED). `chime` plays the short sound that says the user's message
    arrived. Return True when it is armed.
    """
    from voice_companion import client
    voice, rate = _voice(config)
    fields = {"on": True, "after": HEARTBEAT_AFTER, "turn": turn, "voice": voice, "rate": rate}
    if isinstance(transcript, str) and transcript:
        fields.update(watch=transcript, ends_on=list(STOPPED))
    if chime:
        fields["chime"] = True
    try:
        if start and not client.ensure_controller(session_id, voice, rate):
            return False
        answer = client.command(session_id, "heartbeat", **fields)
    except (OSError, ValueError):
        return False
    armed = bool(answer.get("armed"))
    with _Locked() as kept:
        kept.entry(session_id)["armed"] = (str(turn) if turn else "yes") if armed else ""
        kept.save()
    return armed


def disarm(session_id, turn):
    """End the heartbeat of a turn: the turn is over. A controller that is not there has none."""
    from voice_companion import client
    try:
        client.command(session_id, "heartbeat", on=False, turn=turn)
    except (OSError, ValueError):
        pass
    with _Locked() as kept:
        kept.entry(session_id)["armed"] = ""
        kept.save()


def turn_starts(data, config, received=False):
    """A prompt starts a turn: at the rung of steps, arm its heartbeat, in the background.

    Called by start_hook.py for the session that has the voice, after the prompt's hush and
    never for a typed /vc command, which starts no turn. `received` is true for the user's own
    message, which the short sound greets (the plan's "Your message received"); a prompt that
    Claude Code or another agent sends gets none. The hook goes on at once.
    """
    if not modes.reads_steps(config):
        return
    session_id = str(data.get("session_id") or "unknown")
    turn = data.get("prompt_id")
    if platforms.IS_WINDOWS:
        _detached(arm, (session_id, turn, config),
                  {"start": True, "transcript": data.get("transcript_path"), "chime": received})
        return
    if _background():
        try:
            arm(session_id, turn, config, start=True, transcript=data.get("transcript_path"), chime=received)
        finally:
            os._exit(0)


def turn_ends(data, config):
    """The turn is over: end its heartbeat, whatever the rung is now, for it may have been armed at another.

    Called by reply_hook.py at Stop, in its worker, and by this hook at StopFailure. A late renewal
    of the same turn arms nothing after this (the engine remembers the turn as ended).
    """
    session_id = str(data.get("session_id") or "unknown")
    if _peek(session_id).get("armed") or modes.reads_steps(config):
        disarm(session_id, data.get("prompt_id"))


def _background():
    """Go on in a worker of its own: True in the worker, False in the hook, which goes on at once."""
    from vc_agents.claude_code import reply_hook
    try:
        sys.stdout.flush()
        in_worker = reply_hook.detach()
    except OSError:
        return False
    if not in_worker:
        os.wait()
    return in_worker


def _detached(work, args=(), kwargs=None):
    """Windows: a detached worker of the add-on's hook runs `work` after this hook has returned. False when none started."""
    from vc_agents.claude_code import reply_hook
    try:
        reply_hook.call_in_background(work, args, kwargs, module="vc_agents.claude_code.step_hook")
        return True
    except OSError:
        return False


# --- the step a tool call starts ---------------------------------------------------------

def before_tool(data, config, speak=True):
    """The step a tool call of the main agent starts, said when `speak` is on. Called by reply_hook.py.

    The task lists are followed whether or not the step is said, so that the next start is known:
    `speak` is off when the agent wrote something before the call, which was read instead.
    """
    session_id = str(data.get("session_id") or "unknown")
    name = data.get("tool_name") or ""
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    line = None
    if name == "TaskUpdate":
        if tool_input.get("status") == "in_progress":
            words = (_peek(session_id).get("tasks") or {}).get(str(tool_input.get("taskId")))
            line = steps.task_step(words, False)
        # A step marked completed says so at TaskCompleted, which a hook that blocks the end can keep from coming.
    elif name in ("TodoWrite", steps.PLAN_TOOL):
        with _Locked() as kept:
            entry = kept.entry(session_id)
            field = "todos" if name == "TodoWrite" else "plan"
            before = entry.get(field) if isinstance(entry.get(field), list) else []
            after = steps.todos(tool_input) if name == "TodoWrite" else steps.plan_after(before, tool_input)
            entry[field] = after
            kept.save()
        line = steps.task_step(*steps.change(before, after))
    else:
        line = steps.starts(name, tool_input)
    if line and name in steps.TASK_TOOLS + (steps.PLAN_TOOL,):
        # The step of a task list is known only here, where the list before the call is kept: the record has it too.
        try:
            from vc_agents.claude_code import sessions
            from voice_companion import words
            sessions.use_language(session_id)
            sessions.note_step(session_id, words.say(line[0], **line[1]))
        except Exception:
            pass
    if line and speak:
        say(session_id, line[0], line[1], _reading_id(session_id, "pre", data.get("tool_use_id")), config)
    return line


# --- the hook ----------------------------------------------------------------------------

def _remember_task(session_id, data):
    """Keep the words of a step that TaskCreate made, by its id: TaskUpdate names only the id."""
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    response = data.get("tool_response") if isinstance(data.get("tool_response"), dict) else {}
    task = response.get("task") if isinstance(response.get("task"), dict) else {}
    if task.get("id") is None:
        return
    words = tool_input.get("activeForm") if isinstance(tool_input.get("activeForm"), str) else tool_input.get("subject")
    if not isinstance(words, str) or not words.strip():
        return
    with _Locked() as kept:
        entry = kept.entry(session_id)
        tasks = entry.get("tasks") if isinstance(entry.get("tasks"), dict) else {}
        tasks[str(task["id"])] = words.strip()
        while len(tasks) > MAX_TASKS:
            tasks.pop(next(iter(tasks)))
        entry["tasks"] = tasks
        kept.save()


def _helper(session_id, agent_id, starting):
    """Note a helper that starts; True when one that stops was seen to start (and forget it)."""
    with _Locked() as kept:
        entry = kept.entry(session_id)
        helpers = [value for value in entry.get("helpers") or [] if isinstance(value, str)]
        known = agent_id in helpers
        helpers = [value for value in helpers if value != agent_id]
        if starting:
            helpers = (helpers + [agent_id])[-MAX_HELPERS:]
        entry["helpers"] = helpers
        kept.save()
    return known


def handle(data, config):
    """One event of a session that has the voice, at the rung of steps (see the module's table)."""
    event = data.get("hook_event_name")
    session_id = str(data.get("session_id") or "unknown")
    name = data.get("tool_name") or ""
    tool_input = data.get("tool_input")
    turn = data.get("prompt_id")
    line = None
    if event == "PostToolUse":
        if name == "TaskCreate":
            _remember_task(session_id, data)
        if steps.long_step(name, tool_input, data.get("duration_ms")):
            line = ("step.finished", {})
        arm(session_id, turn, config, transcript=data.get("transcript_path"))
    elif event == "PostToolUseFailure":
        if steps.failed_step(name, bool(data.get("is_interrupt"))):
            line = ("step.failed", {})
        arm(session_id, turn, config, transcript=data.get("transcript_path"))
    elif event == "TaskCompleted":
        line = ("step.finished", {})
    elif event == "PreCompact":
        line = ("step.compacting", {})
    elif event in HELPER_EVENTS:
        agent_id = data.get("agent_id")
        if isinstance(agent_id, str) and agent_id:
            known = _helper(session_id, agent_id, event == "SubagentStart")
            # Claude Code's own agents have no type, as the plan says, and never start as a helper does.
            if event == "SubagentStop" and known and data.get("agent_type"):
                line = ("step.helper_done", {})
    if line:
        say(session_id, line[0], line[1],
            _reading_id(session_id, event, data.get("tool_use_id") or data.get("agent_id") or data.get("task_id")),
            config)


def _brief_failed(data):
    """The reply Brief held when the turn it went on with ended on an error, to be read as written; None otherwise."""
    try:
        from vc_agents.claude_code import brief
        return brief.at_failure(data)
    except OSError:
        return None


def _brief_choices(data):
    """When that turn's spoken version came and did not name the reply buttons of its next-step box: the time of the
    speak call (brief.take_choices), for the line of choices said after it; None otherwise."""
    try:
        from vc_agents.claude_code import brief
        return brief.take_choices(data)
    except OSError:
        return None


def _after_stop_failure(data, config, kept, since, said, armed):
    """What a turn that failed still has to say: the held reply, or the choices, the error line and the end of its heartbeat."""
    if kept:
        # The reply is read as written (a ping from a session without the voice), and that is the one
        # line of this turn: the line that it stopped on an error would be a second.
        from vc_agents.claude_code import reply_hook
        reply_hook.read_held(kept, data, config)
    else:
        if since:
            try:
                from vc_agents.claude_code import reply_hook
                reply_hook.say_brief_choices(data, config, since)  # right after the spoken version
            except Exception:
                pass
        if said:
            try:
                from vc_agents.claude_code import sessions
                sessions.say_failed(data.get("session_id") or "unknown", said,
                                    data.get("prompt_id") or int(time.time()), config)
            except Exception:
                pass
    if armed:
        turn_ends(data, config)


def main():
    platforms.utf8_stdio()
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else {}
    except ValueError:
        return 0
    if not isinstance(data, dict):
        return 0
    if harness.codex(data):
        from vc_agents.codex import hooks as codex_hooks
        return codex_hooks.run("step", data)  # Codex runs this script too: its events are told apart there
    event = data.get("hook_event_name")
    if event not in EVENTS:
        return 0
    session_id = str(data.get("session_id") or "unknown")
    agent_id = data.get("agent_id") if isinstance(data.get("agent_id"), str) else None
    ended = event in ("PostToolUse", "PostToolUseFailure") or (event == "SubagentStop" and agent_id)
    if ended and context.attended():
        # A call that ended was answered, if it waited for the user, and so was a helper that stopped: the
        # session's record says it works again. A helper's ends only what that helper asked.
        try:
            from vc_agents.claude_code import sessions
            if sessions.note_tool_done(session_id, agent_id):
                # The user answered here: the voice comes to this session, as their message would bring it.
                sessions.come_here(session_id, data.get("transcript_path"), settings.load())
        except Exception:
            pass
    if agent_id and event not in HELPER_EVENTS:
        return 0  # a helper's own steps are not the conversation the user hears
    if not context.attended():
        return 0  # a scripted run: nobody is listening
    config = settings.load()
    if event == "StopFailure":
        # The turn ended on an error, not with a reply: no Stop comes. The record says it is over, and the
        # user hears it once: a ping from another session, a prompt line from the one that has the voice.
        said = None
        try:
            from vc_agents.claude_code import sessions
            said = sessions.name(session_id, data.get("cwd"), data.get("transcript_path"))
            sessions.note_stop(session_id, said)
        except Exception:
            pass
        kept = _brief_failed(data)  # the reply Brief held for a spoken version that will not come now
        since = None if kept else _brief_choices(data)  # or the spoken version came, and left the choices unnamed
        armed = _peek(session_id).get("armed") or modes.reads_steps(config)
        if not (kept or since or said or armed):
            return 0
        if platforms.IS_WINDOWS:
            _detached(_after_stop_failure, (data, config, kept, since, said, armed))
            return 0
        if _background():
            try:
                _after_stop_failure(data, config, kept, since, said, armed)
            finally:
                os._exit(0)
        return 0
    if not modes.reads_steps(config):
        if event not in ("PostToolUse", "PostToolUseFailure") or not _peek(session_id).get("armed"):
            return 0
        if platforms.IS_WINDOWS:
            _detached(disarm, (session_id, None))
            return 0
        if _background():
            try:
                disarm(session_id, None)  # the ladder moved down during the turn
            finally:
                os._exit(0)
        return 0
    if vc_state.is_disabled() or not ownership.is_owner(session_id, data.get("cwd"), claim=False):
        return 0
    if platforms.IS_WINDOWS:
        _detached(handle, (data, config))
        return 0
    if _background():
        try:
            handle(data, config)
        finally:
            os._exit(0)
    return 0


if __name__ == "__main__":
    # A hook that fails shows an error in the session and helps nobody: silence instead.
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(0)
