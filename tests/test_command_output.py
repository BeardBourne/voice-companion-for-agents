#!/usr/bin/env python3
"""The output of Claude Code's own commands, such as /recap, read aloud: found in the transcript, by a watcher per session."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

_WINDOWS_SKIP = "legacy command-output watcher fixtures use POSIX processes and executable scripts"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]
from voice_companion import state as vc_state  # noqa: E402
from vc_agents import settings  # noqa: E402
from vc_agents.claude_code import command_output  # noqa: E402


def typed(name, uuid="u1"):
    return {"type": "user", "uuid": uuid, "message": {"role": "user", "content":
            "<command-name>/%s</command-name>\n            <command-message>%s</command-message>\n"
            "            <command-args></command-args>" % (name, name)}}


def shown(text, uuid="s1"):
    return {"type": "system", "subtype": "local_command", "uuid": uuid, "level": "info",
            "content": "<local-command-stdout>%s</local-command-stdout>" % text}


CAVEAT = {"type": "user", "isMeta": True, "message": {"role": "user", "content": "<local-command-caveat>The command "
          "below was run directly in Claude Code.</local-command-caveat>"}}
PROMPT = {"type": "user", "message": {"role": "user", "content": "fix the login bug"}}
REPLY = {"type": "assistant", "message": {"id": "m1", "role": "assistant", "content": [{"type": "text", "text": "Done."}]}}


class OutputsTest(unittest.TestCase):
    def test_the_output_of_a_chosen_command_is_found(self):
        found, waiting = command_output.outputs([typed("recap"), shown("We fixed the login. Next: review.")], ["recap"])
        self.assertEqual(found, [("s1", "We fixed the login. Next: review.")])
        self.assertIsNone(waiting)

    def test_another_command_is_not_read(self):
        events = [typed("reload-plugins"), shown("Reloaded: 4 plugins"), typed("model", "u2"), shown("Set model", "s2")]
        self.assertEqual(command_output.outputs(events, ["recap"])[0], [])
        self.assertEqual(command_output.outputs(events, ["recap", "model"])[0], [("s2", "Set model")])

    def test_an_output_belongs_only_to_the_command_typed_right_before_it(self):
        self.assertEqual(command_output.outputs([typed("recap"), PROMPT, shown("late")], ["recap"])[0], [])
        self.assertEqual(command_output.outputs([typed("recap"), REPLY, shown("late")], ["recap"])[0], [])
        self.assertEqual(command_output.outputs([typed("recap"), CAVEAT, shown("still it")], ["recap"])[0],
                         [("s1", "still it")])

    def test_a_command_typed_in_one_look_and_shown_in_the_next(self):
        found, waiting = command_output.outputs([typed("recap")], ["recap"])
        self.assertEqual((found, waiting), ([], "recap"))
        self.assertEqual(command_output.outputs([shown("Summary.")], ["recap"], waiting)[0], [("s1", "Summary.")])

    def test_nothing_shown_and_a_helper_agents_entries_are_not_read(self):
        self.assertEqual(command_output.outputs([typed("recap"), shown("  ")], ["recap"])[0], [])
        side = dict(typed("recap"), isSidechain=True)
        self.assertEqual(command_output.outputs([side, shown("x")], ["recap"])[0], [])
        error = {"type": "system", "subtype": "local_command", "content": "<local-command-stderr>oops</local-command-stderr>"}
        self.assertEqual(command_output.outputs([typed("recap"), error], ["recap"])[0], [])

    def test_recap_is_read_by_default(self):
        self.assertEqual(list(settings.defaults()["read_commands"]), ["recap"])


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = mock.patch.object(vc_state, "VC_HOME", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        loads = mock.patch.object(settings, "load", return_value={"read_commands": ["recap"]})
        loads.start()
        self.addCleanup(loads.stop)
        self.transcript = os.path.join(self.tmp, "session.jsonl")
        self.write(typed("recap", "old"), shown("An old recap.", "old-s"))
        self.heard = []

    def write(self, *events):
        with open(self.transcript, "a", encoding="utf-8") as handle:
            for event in events:
                handle.write(json.dumps(event) + "\n")

    def start(self):
        thread = threading.Thread(target=command_output.watch, daemon=True, args=("abc", self.transcript, os.getpid()),
                                  kwargs={"poll": 0.02, "read": lambda *args: self.heard.append(args[2:])})
        thread.start()
        deadline = time.time() + 5
        while not command_output.running("abc") and time.time() < deadline:
            time.sleep(0.01)
        return thread

    def wait_for(self, count):
        deadline = time.time() + 5
        while len(self.heard) < count and time.time() < deadline:
            time.sleep(0.01)

    def test_a_recap_written_while_it_watches_is_read_and_one_of_the_past_never(self):
        thread = self.start()
        self.write(typed("recap", "u9"), CAVEAT)
        with open(self.transcript, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(shown("Where we are.", "s9"))[:20])  # a line not yet whole is left for later
        time.sleep(0.1)
        self.assertEqual(self.heard, [])
        with open(self.transcript, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(shown("Where we are.", "s9"))[20:] + "\n")
        self.wait_for(1)
        self.assertEqual(self.heard, [("s9", "Where we are.")])
        command_output.stop("abc")
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_one_watcher_per_session_and_it_ends_with_the_session_or_its_transcript(self):
        thread = self.start()
        self.assertTrue(command_output.running("abc"))
        second = threading.Thread(target=command_output.watch, args=("abc", self.transcript, os.getpid()))
        second.start()
        second.join(2)
        self.assertFalse(second.is_alive())  # the lock was taken: it left at once
        os.unlink(self.transcript)
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertFalse(command_output.running("abc"))

    def test_a_marker_made_again_after_the_end_is_not_the_old_watchers(self):
        thread = self.start()
        command_output.stop("abc")
        open(command_output._marker("abc"), "a").close()  # the next watcher makes the file anew
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_it_ends_when_the_agent_is_gone(self):
        with mock.patch.object(command_output, "_alive", return_value=False):
            command_output.watch("abc", self.transcript, 12345, poll=0.01, read=lambda *a: self.heard.append(a))
        self.assertEqual(self.heard, [])


class HooksTest(unittest.TestCase):
    """The real hooks, in processes of their own: a session's start starts its watcher, and its end ends it."""

    def hook(self, name, payload, home):
        env = dict(os.environ, VC_HOME=home, VC_ATTENDED="1", VC_MEDIA="0", VC_SAY="/usr/bin/true")
        env.pop("VC_OFF", None)
        return subprocess.run([sys.executable, os.path.join(ROOT, "vc_agents", "claude_code", name + "_hook.py")],
                              input=json.dumps(payload), text=True, capture_output=True, env=env, timeout=20)

    def test_the_start_starts_one_watcher_and_the_end_ends_it(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        home = os.path.join(tmp, "home")
        os.makedirs(home)
        open(os.path.join(home, "first-run"), "a").close()
        transcript = os.path.join(tmp, "s1.jsonl")
        with open(transcript, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(PROMPT) + "\n")
        payload = {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup", "cwd": tmp,
                   "transcript_path": transcript}
        self.hook("start", payload, home)
        marker = os.path.join(home, "watchers", "s1")
        with mock.patch.object(vc_state, "VC_HOME", home):
            deadline = time.time() + 10
            while not command_output.running("s1") and time.time() < deadline:
                time.sleep(0.05)
            self.assertTrue(command_output.running("s1"))
            with open(marker, encoding="utf-8") as handle:
                pid = int(handle.read())
            self.hook("start", dict(payload, hook_event_name="UserPromptSubmit", prompt="hello"), home)
            self.assertTrue(command_output.running("s1"))
            self.hook("session", {"hook_event_name": "SessionEnd", "session_id": "s1", "reason": "exit", "cwd": tmp},
                      home)
            deadline = time.time() + 5
            while command_output._alive(pid) and time.time() < deadline:
                time.sleep(0.05)
            self.assertFalse(command_output.running("s1"))
        listed = subprocess.run(["ps", "-o", "pid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        self.assertEqual(listed, "")  # the watcher has gone


class AgentTest(unittest.TestCase):
    def test_the_first_parent_that_is_no_shell(self):
        found = command_output.agent_pid()
        self.assertIsNotNone(found)
        self.assertNotIn(os.path.basename(os.popen("ps -o comm= -p %d" % found).read().strip()).lstrip("-"),
                         command_output.SHELLS)


if __name__ == "__main__":
    unittest.main()


# The legacy fixtures above are POSIX-only; on Windows every test in this module is reported as
# skipped with its reason, rather than failing at import. Windows-specific coverage lives in
# test_windows.py and the engine's Windows suites.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
