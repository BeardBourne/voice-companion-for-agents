#!/usr/bin/env python3
"""A reply too short to tell — "Listo." — is read in the language its session was last in."""
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing: it names the
# checkout only to import the engine's copy.
REACHES = []
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]
from vc_agents.claude_code import reply_hook, sessions  # noqa: E402

CONFIG = {"languages": True, "voice": "auto"}


class ShortReplyLanguageTest(unittest.TestCase):
    def test_a_reply_with_no_evidence_of_its_own_borrows_the_session_language(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(sessions, "LANGUAGES", os.path.join(folder, "session-languages.json")):
                sessions.note_language("s-es", "es")
                # One word, a number: nothing to tell the language by.
                self.assertEqual(reply_hook._languages("Listo.", CONFIG, "s-es"), ("es", "es"))
                self.assertEqual(reply_hook._languages("3.5", CONFIG, "s-es"), ("es", "es"))
                # Evidence still wins: an English reply in a Spanish session is English.
                self.assertEqual(reply_hook._languages("The tests pass.", CONFIG, "s-es"), ("en", "en"))
                # Without a session, nothing is borrowed.
                self.assertEqual(reply_hook._languages("Listo.", CONFIG), ("en", "en"))


if __name__ == "__main__":
    unittest.main()
