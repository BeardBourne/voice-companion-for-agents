#!/usr/bin/env python3
"""The hook of Confirm for Claude Code: restate each message, and hold every tool until it is answered.

Registered on three events:
  * UserPromptSubmit - while Confirm is on, judges the user's message (see
    vc_agents/confirm.py) and adds a note to the conversation: restate the request
    and ask whether to go ahead, unless the message says to act at once; judge the
    user's answer to a restatement; or the answer was settled here already, the
    request confirmed or cancelled, or the message is a plain yes or no to the
    question the agent's last turn ended on, or the label of one of the reply
    buttons the desktop app showed under it, which is not read back (the reply hook
    tells Confirm at each Stop whether the turn ended on one, and the labels), unless
    the records of the sessions say that another one asked the user something since;
    the note then names the button as the agent wrote it. The session
    is marked as waiting while a request waits for its answer, with the message's
    `prompt_id`, its turn. A command or a skill the user types meanwhile is left
    alone, and drops the request that waited, so that its tools run, and the agent
    is told so; `/vc setup` and `/vc voice add` do the same, since the start hook leaves
    them to a turn of their own, and any other typed `/vc` line starts no turn and changes
    nothing. A prompt that is not the user's message to judge but starts a turn (a command,
    a task notice, a wake-up, `/vc setup`) forgets the question the last turn ended
    on. While Confirm is off, a session that was told about Confirm is told once
    that it is off.
  * PreToolUse - while a request of the session waits, refuses every tool call of the
    main agent, Voice Companion's speak tool too: Brief asks for no spoken version of a
    restatement. Two run: the unlock tool of the plugin's server (UNLOCK_TOOL), with
    which the agent passes on its judgment of the user's answer, and the tool search
    that loads it. The unlock call releases what waits, here, before the tool runs, and
    it is allowed with no permission prompt, as the reply hook allows Brief's call of
    the speak tool: the tool itself only answers. Only a call in the turn of the user's
    message releases anything: in a turn the user did not start, such as a task notice
    or a wake-up, the call is refused, since nothing the user said there answers the
    request. A helper agent's calls belong to work that was confirmed earlier and are
    left alone.
  * SessionStart - when a session is cleared, forgets what waited in it.

The user's message is never blocked and never stored. The note is a plain statement in
`additionalContext`, which the agent reads and the user does not see; the refusal is a
`permissionDecision` of "deny" with its reason. This hook runs beside the others of the
plugin, in parallel, and shares nothing with them: it does the same for any session, not
only the one that has the voice, and whether the voice is on or off. It leaves scripted
runs alone: nobody could answer.

Like the others it stays silent when it fails. A state that cannot be read or written
means no refusal: a broken file never holds a session back.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]

from voice_companion import platforms  # noqa: E402
from vc_agents import harness  # noqa: E402
from vc_agents import confirm  # noqa: E402
from vc_agents import settings  # noqa: E402
from vc_agents.claude_code import brief  # noqa: E402
from vc_agents.claude_code import context  # noqa: E402

# The unlock tool of the plugin's server, the engine's `vc mcp`, as the agent sees it (brief.py names the server's
# tools), and the tool search that loads it where Claude Code holds tools back: the two calls that run while a
# request waits.
UNLOCK_TOOL = brief.tool_name(brief.PLUGIN, brief.SERVER, "unlock")
TOOL_SEARCH = "ToolSearch"


def _answer(payload):
    """Write the hook's answer: one JSON object, and nothing else on standard output."""
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))


def on_prompt(data, session_id, config):
    from vc_agents.claude_code import sessions
    prompt = data.get("prompt") if isinstance(data.get("prompt"), str) else ""
    if sessions.automated(prompt, session_id, data.get("cwd")):
        _turn_started(session_id)
        return  # a task notice, a hand-back, a wake-up, or only what Claude Code or the editor put there
    from vc_agents.claude_code import commands
    typed = commands.words(prompt)
    if typed is not None and not commands.slow(typed):
        # A typed `vc` line the start hook runs, with the slash or without: a command to Voice Companion. It starts no
        # turn, so the question the agent's last turn ended on is still the last thing it said.
        return
    # The user's own words, past a reminder or the editor's context that may come before them (the session rule's
    # reading of a prompt, sessions.py), so that "go ahead" after them still confirms.
    words = sessions.typed(prompt)
    source = data.get("source") if isinstance(data.get("source"), str) else None
    if not confirm.is_request(words, source):
        if (confirm.enabled(config) and confirm.is_command(words, source)
                and (typed is not None or not sessions.COMMAND.match(words))):
            # A command or a skill typed while a restatement waits: the user moved on, as a new message would,
            # and the command's tools must run. The agent is told, since its last note said every tool is
            # refused. Of the `/vc` lines only a slow one starts a turn, `/vc setup` or `/vc voice add`, whose skill
            # runs it; the start hook answers the others.
            if confirm.release(session_id):
                _note(confirm.DROPPED)
        _turn_started(session_id)
        return
    option = None
    if confirm.enabled(config):
        # A plain yes or no, or the label of a reply button, answers the question this session's last turn ended on
        # only while no other session has asked the user something since: one heard later, as a ping, may be what the
        # answer is for.
        kind, option = confirm.decide(session_id, words, config, _turn(data),
                                      asked_since=lambda since: sessions.asked_elsewhere(session_id, since))
    else:
        kind = confirm.retract(session_id)
    if kind:
        _note(kind, option)


def _note(kind, option=None):
    """Add the note for a kind of message to the conversation; `option` is the reply button a CHOSEN message is."""
    _answer({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                    "additionalContext": confirm.context_for(kind, UNLOCK_TOOL, option)}})


def _turn_started(session_id):
    """A prompt that is not the user's message to judge starts a turn: a plain yes after it answers no question that
    an earlier turn ended on (confirm.turn_started). Confirm on or off, since a question kept from before stays
    until then. Never fails: a state that cannot be written is left as it is."""
    try:
        confirm.turn_started(session_id)
    except (OSError, ValueError):
        pass


def _turn(data):
    """The turn an event belongs to: Claude Code's `prompt_id`, the same for a message and the calls it leads to."""
    return data.get("prompt_id") if isinstance(data.get("prompt_id"), str) else None


def _deny(reason):
    _answer({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                    "permissionDecisionReason": reason}})


def on_unlock(data, session_id, config):
    """The agent passes on its judgment of the user's answer: what waits is released, and the call runs.

    The call is allowed, Confirm on or off, a request waiting or not, so that it never asks for
    permission: the tool only answers, and changes nothing by itself. One is refused: a call in
    a turn the user did not start, while a request of theirs waits, which nothing said there
    answers; the reason says why, instead of the tool's "Done".
    """
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    if confirm.enabled(config) and tool_input.get("answer") in (confirm.GO, confirm.DROP):
        try:
            if confirm.elsewhere(session_id, _turn(data)):
                _deny(confirm.elsewhere_reason())
                return
            confirm.release(session_id, _turn(data))
        except OSError:
            pass  # the state cannot be kept: the call runs all the same, and such a state refuses nothing (refusal)
    _answer({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}})


def on_tool(data, session_id, config):
    if data.get("tool_name") == UNLOCK_TOOL:
        on_unlock(data, session_id, config)
        return
    if not confirm.enabled(config) or data.get("tool_name") == TOOL_SEARCH:
        return  # the tool search only loads a tool, such as the unlock tool
    reason = confirm.refusal(session_id, UNLOCK_TOOL, _turn(data))
    if reason:
        _deny(reason)


def on_start(data, session_id):
    if data.get("source") == "clear":
        confirm.forget(session_id)


def main():
    platforms.utf8_stdio()
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else {}
    except ValueError:
        return 0
    if not isinstance(data, dict) or data.get("agent_id"):
        return 0  # a helper agent's calls and events are not the conversation the user is in
    if harness.codex(data):
        from vc_agents.codex import hooks as codex_hooks
        return codex_hooks.run("confirm", data)  # Codex runs this script too: its events are told apart there
    event = data.get("hook_event_name")
    if event not in ("UserPromptSubmit", "PreToolUse", "SessionStart"):
        return 0
    if not context.attended():
        return 0  # a scripted run: nobody is there to answer
    session_id = str(data.get("session_id") or "unknown")
    if event == "SessionStart":
        on_start(data, session_id)
        return 0
    config = settings.load()
    if event == "UserPromptSubmit":
        on_prompt(data, session_id, config)
    else:
        on_tool(data, session_id, config)
    return 0


if __name__ == "__main__":
    # A hook that fails shows an error in the session and helps nobody: silence is what a failure means here.
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(0)
