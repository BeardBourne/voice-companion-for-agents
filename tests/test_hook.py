#!/usr/bin/env python3
"""End-to-end test of the speaking hook with a stub voice and a synthetic transcript."""
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vendor"))
from voice_companion import platforms  # noqa: E402
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing but the hook it
# starts by its file name.
REACHES = []
HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "reply_hook.py")
VOICE = "Samantha (English (US))"
SESSION = "test-session"

STUB_SAY = """#!/bin/sh
printf '%s\\n' "$@" >> "$VC_SAY_LOG"
cat >> "$VC_SAY_LOG"
printf '\\n' >> "$VC_SAY_LOG"
[ -n "$VC_VOLUME" ] && printf 'volume %s\\n' "$VC_VOLUME" >> "$VC_SAY_LOG"
sleep "${VC_SAY_SLEEP:-0.1}"
"""

# Windows cannot run the POSIX shell stub above. Its engine accepts a Python stand-in named *.py;
# it receives the same arguments and text, and writes the same log lines.
STUB_SAY_PY = """import os, sys, time
log = os.environ.get("VC_SAY_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        for word in sys.argv[1:]:
            handle.write(word + "\\n")
        text = sys.stdin.buffer.read().decode("utf-8", "replace")
        if text:
            handle.write(text)
        handle.write("\\n")
        volume = os.environ.get("VC_VOLUME")
        if volume:
            handle.write("volume %s\\n" % volume)
time.sleep(float(os.environ.get("VC_SAY_SLEEP") or "0.1"))
"""


def say_stub_path(tmp):
    return os.path.join(tmp, "say-stub.py" if os.name == "nt" else "say-stub")


def write_say(tmp):
    """Write the stand-in voice this system can start; return the VC_SAY path to name."""
    write_executable(say_stub_path(tmp), STUB_SAY_PY if os.name == "nt" else STUB_SAY)
    return say_stub_path(tmp)


def write_executable(path, content):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(path, 0o755)


def append_turn(path, turn, text):
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"type": "user", "uuid": "u-" + turn,
                                "message": {"content": "turn " + turn}}) + "\n")
        handle.write(json.dumps({"type": "assistant", "uuid": "a-" + turn,
                                "message": {"content": [{"type": "text", "text": text}]}}) + "\n")


def write_config(tmp, **updates):
    """The settings of a test: Read mode at the final rung, so an update is read only where a test asks."""
    home_dir = os.path.join(tmp, "home")
    os.makedirs(home_dir, exist_ok=True)
    config = {
        "mode": "read",
        "ladder": "final",
        "voice": "Samantha (English (US))",
    }
    config.update(updates)
    with open(os.path.join(home_dir, "config.json"), "w", encoding="utf-8") as handle:
        json.dump(config, handle)


def own(tmp, session=SESSION):
    """Give a session the voice, as its start does while nobody has it, or the user's message does.

    The reply hook never takes the voice: a session that does not have it pings. A test of
    what a session reads makes it the owner first.
    """
    home = os.path.join(tmp, "home")
    os.makedirs(home, exist_ok=True)
    with open(os.path.join(home, "owner.json"), "w", encoding="utf-8") as handle:
        json.dump({"session": session, "since": time.time()}, handle)


def run_hook(transcript, tmp, event="Stop", last_message=None):
    if not os.path.exists(os.path.join(tmp, "home", "config.json")):
        write_config(tmp)
    if not os.path.exists(os.path.join(tmp, "home", "owner.json")):
        own(tmp)  # the session of these tests started before its replies, and took the voice nobody had
    env = dict(os.environ)
    for name in ("CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT", "VC_OFF"):
        env.pop(name, None)
    env["VC_HOME"] = os.path.join(tmp, "home")
    env["VC_SAY"] = say_stub_path(tmp)
    env["VC_SAY_LOG"] = os.path.join(tmp, "say.log")
    env["VC_SAY_SLEEP"] = "0.1"
    env["VC_MEDIA"] = "0"
    payload_data = {
        "hook_event_name": event,
        "transcript_path": transcript,
        "session_id": SESSION,
    }
    if last_message is not None:
        payload_data["last_assistant_message"] = last_message
    payload = json.dumps(payload_data)
    return subprocess.run([sys.executable, HOOK], input=payload, text=True,
                          capture_output=True, env=env, timeout=10)


def controller_history(tmp):
    path = os.path.join(tmp, "home", "control", SESSION + ".sock")
    sock, token = platforms.connect(path, timeout=2)
    try:
        payload = {"cmd": "history"}
        if token:
            payload["token"] = token
        sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode("utf-8")) if data.strip() else {}
    finally:
        sock.close()


def long_detail(phrase="The complete detail stays on screen and is never shortened."):
    return " ".join([phrase] * 8)


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def clean_tmp(tmp, tries=100):
    """Remove a test's temporary folder, waiting out a helper that is still writing into it (a slow CI runner)."""
    for _ in range(tries):
        try:
            tmp.cleanup()
            return
        except OSError:
            time.sleep(0.05)


def wait_for(path, needle, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            data = read(path)
            if needle in data:
                return data
        except OSError:
            pass
        time.sleep(0.05)
    raise AssertionError(f"{needle!r} did not appear in {path}")


def wait_for_count(path, needle, count, timeout=20.0):
    """Wait until `needle` is in the file `count` times, with line breaks read as spaces."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if read(path).replace("\n", " ").count(needle) >= count:
                return
        except OSError:
            pass
        time.sleep(0.05)
    raise AssertionError(f"{needle!r} did not appear {count} times in {path}")


def shutdown(tmp):
    path = os.path.join(tmp, "home", "control", SESSION + ".sock")
    if not os.path.exists(path):
        return
    try:
        sock, token = platforms.connect(path, timeout=2)
        payload = {"cmd": "shutdown"}
        if token:
            payload["token"] = token
        sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        sock.recv(4096)
        sock.close()
    except OSError:
        pass
    deadline = time.time() + 3
    while os.path.exists(path) and time.time() < deadline:
        time.sleep(0.05)


class HookTest(unittest.TestCase):
    def test_renders_speaks_once_and_dedupes(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_say(tmp)
            transcript = os.path.join(tmp, "transcript.jsonl")
            append_turn(transcript, "1", "It runs `npm run dev`. The file is here.")
            try:
                result = run_hook(transcript, tmp)
                self.assertEqual(result.returncode, 0, result.stderr)
                log = wait_for(os.path.join(tmp, "say.log"), "N P M run dev")
                log = wait_for(os.path.join(tmp, "say.log"), "The file is here")
                self.assertIn("It runs", log)
                self.assertIn(VOICE, log)
                self.assertIn("204", log)
                self.assertNotIn("[[emph", log)
                self.assertNotIn("[[inpt", log)
                self.assertNotIn("this code", log)

                state_path = os.path.join(tmp, "home", "hook-state.json")
                with open(state_path, encoding="utf-8") as handle:
                    state = json.load(handle)
                self.assertIn("a-1", state["spoken"])
                if os.name != "nt":
                    self.assertEqual(stat.S_IMODE(os.stat(state_path).st_mode), 0o600)

                before = read(os.path.join(tmp, "say.log")).count("N P M run dev")
                result = run_hook(transcript, tmp)
                self.assertEqual(result.returncode, 0, result.stderr)
                time.sleep(0.6)
                after = read(os.path.join(tmp, "say.log")).count("N P M run dev")
                self.assertEqual(before, after)

                append_turn(transcript, "2", "Deploy with `aws s3 ls` now.")
                result = run_hook(transcript, tmp)
                self.assertEqual(result.returncode, 0, result.stderr)
                log = wait_for(os.path.join(tmp, "say.log"), "A W S S 3 ls")
                self.assertIn("Deploy with", log)
            finally:
                shutdown(tmp)

    def test_stop_prefers_last_assistant_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_say(tmp)
            transcript = os.path.join(tmp, "transcript.jsonl")
            append_turn(transcript, "old", "Old transcript reply.")
            try:
                result = run_hook(
                    transcript,
                    tmp,
                    last_message="New final reply.",
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                log = wait_for(os.path.join(tmp, "say.log"), "New final reply")
                self.assertNotIn("Old transcript reply", log)
                self.assertEqual(len(controller_history(tmp).get("history", [])), 1)
            finally:
                shutdown(tmp)

    def test_voice_config_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_say(tmp)
            transcript = os.path.join(tmp, "transcript.jsonl")
            append_turn(transcript, "1", "placeholder")
            write_config(tmp, voice="Test Voice")
            try:
                result = run_hook(transcript, tmp, last_message="A voice test reply.")
                self.assertEqual(result.returncode, 0, result.stderr)
                log = wait_for(os.path.join(tmp, "say.log"), "A voice test reply")
                self.assertIn("Test Voice", log)
                self.assertNotIn(VOICE, log)
            finally:
                shutdown(tmp)

    def test_stop_marks_transcript_blocks_spoken(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_say(tmp)
            transcript = os.path.join(tmp, "transcript.jsonl")
            append_turn(transcript, "1", "The final reply.")
            write_config(tmp, ladder="updates")
            try:
                result = run_hook(transcript, tmp, last_message="The final reply.")
                self.assertEqual(result.returncode, 0, result.stderr)
                wait_for(os.path.join(tmp, "say.log"), "The final reply")
                time.sleep(0.4)
                before = read(os.path.join(tmp, "say.log")).count("The final reply")
                self.assertEqual(len(controller_history(tmp).get("history", [])), 1)

                result = run_hook(transcript, tmp, event="PreToolUse")
                self.assertEqual(result.returncode, 0, result.stderr)
                time.sleep(0.8)
                after = read(os.path.join(tmp, "say.log")).count("The final reply")
                self.assertEqual(before, after)
                self.assertEqual(len(controller_history(tmp).get("history", [])), 1)
            finally:
                shutdown(tmp)

    def test_the_whole_reply_is_read_as_it_was_written(self):
        # Nothing is split or taken out: a reply that looks like an old brief and detail is one reading,
        # its heading read as words, and the rules between the parts are left out by the rulebook.
        with tempfile.TemporaryDirectory() as tmp:
            write_say(tmp)
            transcript = os.path.join(tmp, "transcript.jsonl")
            append_turn(transcript, "1", "placeholder")
            message = "## Brief\n\nThe controller is ready.\n\n---\n---\n\n" + long_detail()
            write_config(tmp, cues=False)
            try:
                result = run_hook(transcript, tmp, last_message=message)
                self.assertEqual(result.returncode, 0, result.stderr)
                wait_for(os.path.join(tmp, "say.log"), "The controller is ready")
                # All eight copies of the detail: the last one is the end of the whole reply.
                wait_for_count(os.path.join(tmp, "say.log"), "is never shortened.", 8)
                log = read(os.path.join(tmp, "say.log"))
                self.assertIn("Brief", log)
                self.assertNotIn("---", log)
                self.assertEqual(len(controller_history(tmp).get("history", [])), 1)
                # Nothing is written about the reply: there is no trace of it.
                self.assertFalse(os.path.exists(os.path.join(tmp, "home", "brief-trace.jsonl")))
            finally:
                shutdown(tmp)

    def test_an_update_is_not_read_at_the_final_rung(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_say(tmp)
            transcript = os.path.join(tmp, "transcript.jsonl")
            append_turn(transcript, "1", "An update between tool calls.")
            write_config(tmp, ladder="final")
            try:
                result = run_hook(transcript, tmp, event="PreToolUse")
                self.assertEqual(result.returncode, 0, result.stderr)
                time.sleep(3.0)  # a reading reaches the voice about a second after its hook; this waits longer
                log_path = os.path.join(tmp, "say.log")
                self.assertFalse(os.path.exists(log_path) and read(log_path).strip())
            finally:
                shutdown(tmp)


if __name__ == "__main__":
    unittest.main()
