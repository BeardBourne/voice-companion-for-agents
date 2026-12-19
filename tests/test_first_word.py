#!/usr/bin/env python3
"""The first word comes within a second of the end of a reply, and of a prompt line.

The time is taken from the start of the hook, as Claude Code starts it when a reply ends (the Stop
hook) or when something waits for the user, to the moment the first chunk reaches the stand-in
voice: a script that writes down what it is asked to say and plays nothing. All that lies between
is real: the hook, the rulebook, a playback controller and its speech.

A controller that is running already, as one is for every reading but the first of its hour, is
held to a second. The first reading of a controller has more to do: the controller starts, and
the engine asks `say` for the list of voices, which takes about 0.7 seconds on a Mac with many
voices. So that reading is held to three seconds, which still catches a hook that has become slow.

The machine is shared and tests of other modules run at once, so a reading is timed three times and
the quickest counts: a hook that became slow is slow every time.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing but the hook it
# starts by its file name.
REACHES = []
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]
import test_hook as base  # noqa: E402
import transcript_events as notes  # noqa: E402
import test_reliability as helpers  # noqa: E402

PROMPT_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "prompt_hook.py")
WARM_LIMIT = 1.0
COLD_LIMIT = 3.0
RUNS = 3
# The ways something reaches the voice: the end of a reply, and the two kinds of thing that wait for the user.
KINDS = ("reply", "permission", "question")


class FirstWordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        base.write_say(self.dir)
        base.write_config(self.dir)
        self.log = os.path.join(self.dir, "say.log")
        self.transcript = os.path.join(self.dir, "transcript.jsonl")
        # A cold reading lists the voices, and keeps the list in the home: each cold one here starts with none
        # kept, so each really asks, whatever the suite around it keeps for its own run.
        self.saved_kept = os.environ.pop("VC_SYSTEM_VOICES", None)

    def tearDown(self):
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)
        if self.saved_kept is not None:
            os.environ["VC_SYSTEM_VOICES"] = self.saved_kept

    def forget_voices(self):
        """Remove the list of voices kept in the home, so the next controller has to ask for it."""
        try:
            os.unlink(os.path.join(self.dir, "home", "system-voices.json"))
        except OSError:
            pass

    def claim(self):
        """Let this session take the voice, as its first event does, so that a prompt line is its to say."""
        code = "import sys; sys.path.insert(0, %r); from voice_companion import ownership; ownership.is_owner(%r, %r)" % (
            ENGINE, base.SESSION, "/work/alpha")
        subprocess.run([sys.executable, "-c", code], env=helpers.env_for(self.dir), check=True, timeout=10)

    def hook(self, kind, number):
        """Run the hook of a kind of reading, with words that no other reading shares. Return what to listen for."""
        if kind == "reply":
            helpers.run(self.dir, "Stop", self.transcript, last_assistant_message="Reply number %d is ready. The "
                        "fix is in, and all the tests pass." % number, prompt_id="p%d" % number)
            return "Reply number %d is ready" % number
        if kind == "permission":
            payload = {"hook_event_name": "PermissionRequest", "session_id": base.SESSION, "cwd": "/work/alpha",
                       "tool_name": "Bash", "tool_input": {"command": "make test",
                                                           "description": "Run test batch %d" % number}}
            subprocess.run([sys.executable, PROMPT_HOOK], input=json.dumps(payload), text=True, capture_output=True,
                           env=helpers.env_for(self.dir), timeout=10)
            return "test batch %d." % number
        notes.write(self.transcript, [notes.event("q-%d" % number, "m-%d" % number, notes.tool("AskUserQuestion"))])
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="AskUserQuestion",
                    tool_input={"questions": [{"question": "Which name number %d should it use?" % number}]},
                    tool_use_id="toolu_%d" % number)
        return "Which name number %d should" % number

    def first_word(self, kind, number):
        """Seconds from the start of the hook to the first chunk that the stand-in voice is asked to say."""
        started = time.time()
        needle = self.hook(kind, number)
        deadline = started + 20
        while time.time() < deadline:
            try:
                if needle in base.read(self.log):
                    return time.time() - started
            except OSError:
                pass
            time.sleep(0.005)
        self.fail("%s: nothing was said for %r" % (kind, needle))

    def test_a_controller_that_is_running_says_the_first_word_within_a_second(self):
        notes.write(self.transcript, [notes.USER])
        helpers.run(self.dir, "Stop", self.transcript, last_assistant_message="Warm up.", prompt_id="warm")
        base.wait_for(self.log, "Warm up.")
        time.sleep(0.8)  # it has said it, and the voices are known: what comes next has the controller to itself
        for kind in KINDS:
            times = []
            for number in range(1, RUNS + 1):
                times.append(self.first_word(kind, number + 10 * KINDS.index(kind)))
                time.sleep(0.8)
            self.assertLess(min(times), WARM_LIMIT, "%s: seconds to the first word: %s" % (kind, times))

    def test_the_first_reading_of_a_controller_says_the_first_word_within_three_seconds(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                times = []
                for number in range(1, RUNS + 1):
                    helpers.stop_controllers(self.dir)
                    self.forget_voices()
                    notes.write(self.transcript, [notes.USER])
                    self.claim()
                    times.append(self.first_word(kind, number + 10 * KINDS.index(kind)))
                    time.sleep(0.8)
                self.assertLess(min(times), COLD_LIMIT, "%s: seconds to the first word: %s" % (kind, times))


if __name__ == "__main__":
    unittest.main()
