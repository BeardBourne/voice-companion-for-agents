#!/usr/bin/env python3
"""The dry run: the real hooks in a temporary home, with a stand-in voice, showing what a turn would read."""
import os
import subprocess
import sys
import unittest

_WINDOWS_SKIP = "dry-run driver uses the POSIX shell test rig; engine/CLI tests cover Windows"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the dry run, started by its
# file name.
REACHES = ["scripts/dev/dry_run.py"]
DRY_RUN = os.path.join(ROOT, "scripts", "dev", "dry_run.py")


def run(*args):
    return subprocess.run([sys.executable, DRY_RUN] + list(args), capture_output=True, text=True, timeout=180)


class DryRunTest(unittest.TestCase):
    def test_at_the_final_rung_only_the_final_reply_is_read_and_the_agent_is_told_nothing(self):
        done = run("--rungs", "final")
        self.assertEqual(done.returncode, 0, done.stderr)
        said = " ".join(done.stdout.split())  # the output is wrapped
        self.assertIn("== ladder=final ==", said)
        self.assertIn("You hear replies: the final reply of each turn, read in full.", said)
        self.assertIn("first run Voice Companion reads replies aloud.", said)  # said once, at the session's start
        self.assertIn("slash V C to change what is read.", said)
        self.assertIn("nothing for the agent", said)
        self.assertEqual(said.count("(nothing is read)"), 3)  # the two updates and the steps
        # With no updates before it, a short final reply needs no label: it starts with its first words.
        self.assertIn("final I fixed the login bug and all 212 tests pass.", said)
        self.assertIn("[cue: Table on screen.] Run make test", said)
        self.assertEqual(said.count("[cue:"), 1)

    def test_at_the_rung_of_updates_a_run_of_updates_and_the_final_reply_are_labelled(self):
        done = run("--rungs", "updates")
        self.assertEqual(done.returncode, 0, done.stderr)
        said = " ".join(done.stdout.split())
        self.assertIn("[cue: Update.] I will read the session code first.", said)
        self.assertNotIn("[cue: Update.] Found it", said)  # the run is announced once
        self.assertIn("[cue: Final reply.] I fixed the login bug", said)
        self.assertIn("[cue: Table on screen.] Run make test", said)
        self.assertEqual(said.count("[cue:"), 3)  # the first update, the final reply and the table
        self.assertIn("steps (nothing is read)", said)

    def test_at_the_rung_of_steps_a_command_with_nothing_written_before_it_is_said_as_a_step(self):
        done = run("--rungs", "steps")
        self.assertEqual(done.returncode, 0, done.stderr)
        said = " ".join(done.stdout.split())
        self.assertIn("You hear everything (experimental): the steps, the updates and the final reply, read in full.",
                      said)
        # Said faster, as a cue is: its start in the agent's own words, and its end after 48 seconds.
        self.assertIn("steps [cue: Running the tests.] [cue: Finished.]", said)
        # An update the agent wrote before its call is read, and the step of that call is not.
        self.assertIn("[cue: Update.] I will read the session code first.", said)
        self.assertNotIn("Reading.", said)
        self.assertNotIn("Editing.", said)

    def test_a_rung_it_does_not_know_is_refused(self):
        done = run("--rungs", "loud")
        self.assertEqual(done.returncode, 1)
        self.assertIn("Unknown rung 'loud'", done.stdout)


if __name__ == "__main__":
    unittest.main()


# The legacy fixtures above are POSIX-only; on Windows every test in this module is reported as
# skipped with its reason, rather than failing at import. Windows-specific coverage lives in
# test_windows.py and the engine's Windows suites.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
