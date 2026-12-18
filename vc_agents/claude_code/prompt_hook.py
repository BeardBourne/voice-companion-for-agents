#!/usr/bin/env python3
"""Say that something waits for the user: the hook of Claude Code for a permission and for a form.

Registered on two events, and called for a third by session_hook.py:

  * PermissionRequest - Claude Code is about to ask for permission to run a tool. The line is
    "Approval needed: " and the action in plain words (see prompts.py).
  * Elicitation - a tool server is about to ask the user for input: a form, or an address to open.
  * Notification of the type permission_prompt - about six seconds after a request that nobody
    answered. A wait that a line said already is not said again: the session's record says
    that its turn waits (sessions.py). What no other event covers is said here: the sandbox
    asking to let a command reach an address, whatever the record says, and a dialog that
    opens while the session rests on the question its turn ended on.

A question and a plan are not here: they are known when their call starts, at PreToolUse, and
the reply hook says them. A request for either, if Claude Code makes one, is left alone, and so
is a request for Voice Companion's own tool, which waits for nobody.

One line for one wait, on every rung. A session that does not have the voice says its line
through the owner's voice, after its name ("Voice companion engine waits for you. Approval
needed: run the tests."), and every wait is written to the session's record, for the line Next
says. Nothing is printed and no decision is made: the dialog opens as it would without this
plugin, and the hook returns at once. The saying is done in the
background, since a controller may have to start first and Claude Code must not wait for it.
"""
import hashlib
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
from vc_agents import prompts  # noqa: E402
from vc_agents import settings  # noqa: E402
from vc_agents.claude_code import context  # noqa: E402

# The notifications that are said. A form and an address are the Elicitation hook's: only a session that
# was open before that hook existed still gets them as notifications.
SPOKEN_NOTIFICATIONS = ("permission_prompt", "elicitation_dialog", "elicitation_url_dialog")


def said_already(session_id):
    """True when the session's record says that something of its running turn waits for the user: its line was said.

    A permission's line is written there at its request (note_waiting), a question's and a plan's
    when their call starts (note_tool), and the end of the call clears it (note_tool_done). So a
    notification that comes while the record says so is the same wait, whatever its words: the
    terminal's name no tool ("Claude needs your permission"). The question a turn ended on is no
    such wait (note_stop marks it `ended`): a dialog that opens while the session rests, such as a
    message of another session that needs approval, is a wait of its own. A record that cannot be
    read says no.
    """
    from vc_agents.claude_code import sessions
    return sessions.waiting(session_id)


def line_for(data):
    """The line to say for a PermissionRequest or an Elicitation, or None when nothing waits for the user."""
    event = data.get("hook_event_name")
    if event == "PermissionRequest":
        name = data.get("tool_name")
        if name in prompts.DIALOGS or prompts.is_own_tool(name):
            return None
        return prompts.prompt_line(name, data.get("tool_input"))
    if event == "Elicitation":
        return prompts.form_line(data.get("mode"))
    return None


def say_line(session_id, line, seed, config):
    """Say a line at once, as the kind `prompt`. Return True when the engine took it, or may have.

    The line is prepared as any text is, so the rulebook reads the agent's words in it. `seed`
    tells one asking from another: the same line with the same seed is said once, and a line
    that comes again with a seed of its own is said again.
    """
    from vc_agents.claude_code import reply_hook
    if not (line or "").strip():
        return False
    language, voice_language = reply_hook._languages(line, config)
    text = reply_hook.prepare_text(reply_hook.say_commands(line), language, voice_language, config)
    if not text.strip():
        return False
    reading_id = "prompt-" + hashlib.sha1("\0".join((str(session_id), str(seed), line)).encode("utf-8", "replace")
                                          ).hexdigest()[:16]
    return reply_hook._enqueue_text(session_id, text, reading_id, kinds.PROMPT, config, voice_language)


def _in_background():
    """Leave the process that Claude Code waits for. True in the worker that goes on, False in the process that returns."""
    from vc_agents.claude_code import reply_hook
    try:
        worker = reply_hook.detach()
    except OSError:
        return True
    if not worker:
        os.wait()
    return worker


def _say_in_background(session_id, line, seed, config, cwd=None, transcript_path=None, elsewhere=False):
    """Say the line from a process of its own, which ends when it has been said.

    `elsewhere` is for a session that does not have the voice: the line goes through the voice
    that says its pings, after its name ("Voice companion engine waits for you. ...").
    """
    if platforms.IS_WINDOWS:
        from vc_agents.claude_code import reply_hook
        if elsewhere:
            from vc_agents.claude_code import sessions
            work, args, module = sessions.say_elsewhere, (session_id, cwd, transcript_path, line, seed, config), \
                "vc_agents.claude_code.sessions"
        else:
            work, args, module = say_line, (session_id, line, seed, config), "vc_agents.claude_code.prompt_hook"
        try:
            reply_hook.call_in_background(work, args, module=module)
        except OSError:
            try:
                work(*args)  # no detached worker could start: say it here
            except Exception:
                pass
        return
    if not _in_background():
        return
    try:
        if elsewhere:
            from vc_agents.claude_code import sessions
            sessions.say_elsewhere(session_id, cwd, transcript_path, line, seed, config)
        else:
            say_line(session_id, line, seed, config)
    finally:
        os._exit(0)


def _route(session_id, cwd):
    """How a line of this session is said: "own" in its own voice, "elsewhere" through the owner's, None for silence.

    A scripted run and a voice that is off say nothing. A session that does not have the voice
    says what waits through the voice that says its pings: it never takes the voice for that,
    since only what the user does moves it (sessions.py).
    """
    if not context.attended() or vc_state.is_disabled():
        return None
    return "own" if ownership.is_owner(session_id, cwd, claim=False) else "elsewhere"


def _note_waiting(session_id, cwd, line, data=None, asker_known=True):
    """The session's record says that it waits, and for what, for the line Next says. Never fails the hook.

    A helper's request is noted as that helper's: its own next call ends the wait (step_hook.py).
    A notification names nobody (`asker_known` False): a wait noted already stays its asker's.
    """
    data = data or {}
    helper = data.get("agent_id") if isinstance(data.get("agent_id"), str) else None
    transcript_path = data.get("transcript_path") if isinstance(data.get("transcript_path"), str) else None
    try:
        from vc_agents.claude_code import sessions
        sessions.note_waiting(session_id, cwd, line, helper, transcript_path, asker_known)
    except Exception:
        pass


def on_notification(data, session_id, cwd):
    """A notification of Claude Code, handed over by the session hook: say the wait unless a hook said it already.

    Only what no other hook covers is said: the sandbox's ask for the network, whatever the
    record says, and a wait that no line announced, which the record does not say. A question
    and a plan are said when their call starts. A notification that names no tool, as the
    terminal's do, and announces a wait nothing said is "Approval needed." A session that was
    open before the hooks of this file existed has none of them, and keeps the registration it
    started with, which also sends it the notifications of a form and of an address: it is told
    of those here, once. In a session that does not have the voice, the line is said through
    the owner's voice, after its name.
    """
    kind = data.get("notification_type")
    if kind not in SPOKEN_NOTIFICATIONS:
        return
    if not context.attended():
        return
    message = data.get("message") if isinstance(data.get("message"), str) else ""
    if kind == "permission_prompt":
        tool = prompts.notified_tool(message)
        if prompts.names_a_dialog(tool):
            return
        if tool != prompts.SANDBOX and said_already(session_id):
            return
        line = prompts.approval_for_notification(message)
    else:
        line = prompts.form_line("url" if kind == "elicitation_url_dialog" else "form")
    _note_waiting(session_id, cwd, line, data, asker_known=False)
    route = _route(session_id, cwd)
    if route is None:
        return
    config = settings.load()
    # Every notification is a wait of its own, so the seed is never the same twice.
    _say_in_background(session_id, line, "%s|%d" % (message, time.time_ns()), config, cwd,
                       data.get("transcript_path"), elsewhere=route == "elsewhere")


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
        return codex_hooks.run("prompt", data)  # Codex runs this script too: its events are told apart there
    session_id = str(data.get("session_id") or "unknown")
    from vc_agents.claude_code import sessions
    sessions.use_language(session_id)  # the lines of this process, in the session's language
    cwd = data.get("cwd")
    # A helper agent's request waits for the user as much as the main agent's does, so it is said too.
    line = line_for(data)
    if not line or not context.attended():
        return 0
    _note_waiting(session_id, cwd, line, data)
    route = _route(session_id, cwd)
    if route is None:
        return 0
    config = settings.load()
    # Every request is a wait of its own, so the seed is never the same twice.
    _say_in_background(session_id, line, "%s|%d" % (data.get("prompt_id") or "", time.time_ns()), config, cwd,
                       data.get("transcript_path"), elsewhere=route == "elsewhere")
    return 0


if __name__ == "__main__":
    # A hook that fails shows an error in the session and helps nobody: a state folder that cannot be
    # written, or a broken setting, means silence.
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(0)
