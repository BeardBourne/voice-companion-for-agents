#!/usr/bin/env python3
"""The dry run at the rungs of updates and of steps. Split from test_dry_run.py, which has the final rung, so that the
long runs go side by side."""
import os
import sys
import unittest

# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the dry run, started by its
# file name.
REACHES = ["scripts/dev/dry_run.py"]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_dry_run import _WINDOWS_SKIP, run  # noqa: E402


class DryRunRungsTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()


# As in test_dry_run.py: on Windows every test here is reported as skipped, with its reason.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
