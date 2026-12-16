#!/usr/bin/env python3
"""The speed of what is spoken is the setting's normal speed times its multiple (`vc speed 1.5x`, `vc faster`).

The engine gives the speed in `state.speech_rate(config)`. Every place of this plugin that chooses the
speed of a reading, a controller or a heartbeat takes it from there, so that faster and slower change what
an agent's replies sound like too, and not only what `vc say` reads.
"""
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the folders whose files it
# reads.
REACHES = ["vc_agents", "scripts", "hooks", "bin"]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_hook as base  # noqa: E402
import test_reliability as helpers  # noqa: E402
import test_step_hook  # noqa: E402

NORMAL, MULTIPLE, SPEED = 200, 1.5, 300  # the normal speed of the setting, its multiple, and what a voice is given


class FinalReplyTest(unittest.TestCase):
    def test_a_final_reply_is_said_at_the_multiple_of_the_normal_speed(self):
        with helpers.temporary_home() as tmp:
            base.write_config(tmp, rate=NORMAL, speed=MULTIPLE)
            base.write_executable(os.path.join(tmp, "say-stub"), base.STUB_SAY)
            transcript = os.path.join(tmp, "transcript.jsonl")
            base.append_turn(transcript, "1", "The fix is in and it passes.")
            done = base.run_hook(transcript, tmp)
            self.assertEqual(done.returncode, 0, done.stderr)
            say_log = os.path.join(tmp, "say.log")
            base.wait_for(say_log, "The fix is in and it passes.")
            time.sleep(0.2)
            self.assertEqual([rate for rate, _text in helpers.calls(tmp)], [SPEED])


class StepTest(test_step_hook.StepCase):
    def setUp(self):
        super().setUp()
        base.write_config(self.dir, ladder="steps", rate=NORMAL, speed=MULTIPLE)

    def test_a_step_and_the_heartbeat_are_given_the_multiple_of_the_normal_speed(self):
        self.step("PostToolUse", tool_name="Bash", tool_input={"command": "sleep 11", "description": "Wait a moment"},
                  tool_response={"stdout": "", "stderr": "", "interrupted": False}, tool_use_id="toolu_1",
                  duration_ms=11039)
        self.assertEqual(self.recorder.readings(1)[0]["rate"], SPEED)
        self.assertEqual(self.recorder.commands("heartbeat")[0]["rate"], SPEED)

    def test_a_line_handed_to_the_voice_of_the_session_is_given_it_too(self):
        # A ping, or any line of another session, and what a controller hands over when the voice moves.
        code = ("import sys; sys.path[:0] = [%r, %r]\n"
                "from vc_agents.claude_code import sessions\n"
                "print(sessions.deliver(%r, 'Engine session replied: done.', 'ping-1', 'ping', {'rate': %d, 'speed': %s}))\n"
                % (ROOT, os.path.join(ROOT, "vendor"), test_step_hook.SESSION, NORMAL, MULTIPLE))
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20,
                              env=helpers.env_for(self.dir))
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "True"), done.stderr)
        self.assertEqual(self.recorder.readings(1)[0]["rate"], SPEED)


class SourceTest(unittest.TestCase):
    def test_no_place_reads_the_plain_rate_of_the_setting(self):
        # `config.get("rate")` is the normal speed alone; a place that chooses the speed of something spoken
        # asks `state.speech_rate(config)`, which counts the multiple and keeps the speed in its range.
        found = []
        for folder in ("vc_agents", "scripts", "hooks", "bin"):
            for base_dir, _dirs, names in os.walk(os.path.join(ROOT, folder)):
                for name in names:
                    path = os.path.join(base_dir, name)
                    if not name.endswith(".py") and not os.access(path, os.X_OK):
                        continue
                    try:
                        with open(path, encoding="utf-8") as handle:
                            text = handle.read()
                    except (OSError, UnicodeDecodeError):
                        continue
                    if re.search(r"""config(?:\.get\(|\[)["']rate["']""", text):
                        found.append(os.path.relpath(path, ROOT))
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
