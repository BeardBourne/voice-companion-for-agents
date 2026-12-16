#!/usr/bin/env python3
"""A background session can be read when a person asks for it; scripted runs stay silent."""
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing: it names the
# checkout only to import the engine's copy.
REACHES = []
sys.path.insert(0, ROOT)
from vc_agents.claude_code import context  # noqa: E402


class AttendedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = self.tmp.name

    def env(self, **values):
        return mock.patch.dict(os.environ, {"VC_HOME": self.home, **values}, clear=True)

    def marker(self):
        with open(os.path.join(self.home, "attended"), "w", encoding="utf-8"):
            pass

    def test_a_scripted_run_is_not_read(self):
        with self.env(CLAUDE_CODE_SESSION_ATTENDED="0"):
            self.assertFalse(context.attended())

    def test_the_environment_can_opt_in(self):
        with self.env(CLAUDE_CODE_SESSION_ATTENDED="0", VC_ATTENDED="1"):
            self.assertTrue(context.attended())
        with self.env(CLAUDE_CODE_SESSION_ATTENDED="1", VC_ATTENDED="0"):
            self.assertFalse(context.attended())

    def test_the_marker_opts_in_a_running_session(self):
        self.marker()
        with self.env(CLAUDE_CODE_SESSION_ATTENDED="0"):
            self.assertTrue(context.attended())
        with self.env(CLAUDE_CODE_SESSION_ATTENDED="0", VC_ATTENDED="0"):
            self.assertFalse(context.attended())

    def test_vc_off_wins(self):
        self.marker()
        with self.env(CLAUDE_CODE_SESSION_ATTENDED="1", VC_OFF="1"):
            self.assertFalse(context.attended())


if __name__ == "__main__":
    unittest.main()
