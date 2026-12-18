#!/usr/bin/env python3
"""Session-end and notification hook for Voice Companion in Claude Code.

  * SessionEnd - the owning session gives the voice up and its playback
    controller stops, so nothing lingers after the window closes. The record
    of where the session stands goes, and so does what was kept for its turn:
    a question to read at its end, a reply Brief held, and Confirm's note of
    the question the last turn ended on, with the labels of its reply buttons.
  * Notification - passed on to prompt_hook.py, which says what waits for the
    user: through this session's voice when it has the voice, else through the
    owner's, after the session's name. The session's record says that it
    waits, and for what.

Claude Code allows a session-end hook about a second and a half, so this does
only quick local work.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]

from voice_companion import client  # noqa: E402
from voice_companion import ownership  # noqa: E402
from voice_companion import platforms  # noqa: E402
from voice_companion import state as vc_state  # noqa: E402
from vc_agents import harness  # noqa: E402
from vc_agents.claude_code import sessions  # noqa: E402


def end_session(data, session_id, cwd):
    ownership.release(session_id, data.get("reason"), cwd)
    if os.path.exists(vc_state.socket_path(session_id)):
        try:
            client.request(session_id, {"cmd": "shutdown"}, timeout=0.5)
        except (OSError, ValueError):
            pass
    ownership.forget(session_id)
    sessions.forget(session_id)
    from vc_agents.claude_code import command_output
    command_output.stop(session_id)
    try:
        # A question kept for the end of the turn has no turn to end any more.
        from vc_agents.claude_code import reply_hook
        reply_hook.forget_question(session_id)
    except Exception:
        pass
    try:
        # Nor has a reply Brief held for a spoken version that never came, as after an Esc: it is not kept.
        from vc_agents.claude_code import brief
        brief.forget(session_id)
    except Exception:
        pass
    try:
        # Nor is the question the last turn ended on there to answer: Confirm forgets it, with the words of the reply
        # buttons under it, which the agent wrote. A request that waits for the user's answer stays.
        from vc_agents import confirm
        confirm.forget_question(session_id)
    except Exception:
        pass


def main():
    platforms.utf8_stdio()
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else {}
    except Exception:
        return 0
    if not isinstance(data, dict) or data.get("agent_id"):
        return 0
    if harness.codex(data):
        from vc_agents.codex import hooks as codex_hooks
        return codex_hooks.run("session", data)  # Codex runs this script too: its events are told apart there
    session_id = str(data.get("session_id") or "unknown")
    sessions.use_language(session_id)  # the lines of this process, in the session's language
    cwd = data.get("cwd")
    event = data.get("hook_event_name")
    if event == "SessionEnd":
        end_session(data, session_id, cwd)
    elif event == "Notification":
        from vc_agents.claude_code import prompt_hook
        prompt_hook.on_notification(data, session_id, cwd)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(0)
