#!/usr/bin/env python3
"""Replies in other languages: the spoken question and the voice of the language."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing: it names the
# checkout only to import the engine's copy.
REACHES = []
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor"), os.path.dirname(os.path.abspath(__file__))]
import test_hook as base  # noqa: E402
import test_reliability as helpers  # noqa: E402

# Languages other than English are out of scope until the plan of record is done: the owner's word of 2026-11-28. These tests come back with them.
# The plan sentence and the announcements that the plugin said in each language went with the prompt
# line: its words are lines of the engine's word list, which has English only until languages return,
# and the git history of vc_agents/phrases.py keeps the translations.
# The skip is raised in setUpModule: raised at import, it would stop every other module
# loaded by name in the same run.
def setUpModule():
    raise unittest.SkipTest("other languages are out of scope until the plan of record is done")
from vc_agents.claude_code import reply_hook  # noqa: E402


class ReplyShapeTest(unittest.TestCase):
    """The spoken question works in any language."""

    def test_question_in_another_script_is_added_once(self):
        added = reply_hook.add_question("2つの選択肢があります。", "どちらの名前にしますか？")
        self.assertEqual(added, "2つの選択肢があります。\n\nどちらの名前にしますか？")
        same = reply_hook.add_question("どちらの名前にしますか？", "どちらの名前にしますか？")
        self.assertEqual(same, "どちらの名前にしますか？")


class HookLanguageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        base.write_executable(os.path.join(self.dir, "say-stub"), base.STUB_SAY)
        self.log = os.path.join(self.dir, "say.log")

    def tearDown(self):
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def test_reply_is_read_by_a_voice_of_its_language(self):
        # The test names the Japanese voice itself, so it never depends on
        # which voices this Mac has and always goes through the `say` stub.
        base.write_config(self.dir, voices={"ja": "Kyoko (Japanese (Japan))"})
        helpers.run(self.dir, "Stop", last_assistant_message="修正は完了しました。テストはすべて成功しました。", prompt_id="p1")
        log = base.wait_for(self.log, "修正は完了しました。")
        self.assertIn("Kyoko (Japanese (Japan))", log)
        self.assertNotIn(base.VOICE, log)

        helpers.run(self.dir, "Stop", last_assistant_message="The fix is done and the tests pass.", prompt_id="p2")
        log = base.wait_for(self.log, "The fix is done and the tests pass.")
        self.assertIn(base.VOICE, log)

    def test_detection_can_be_turned_off(self):
        base.write_config(self.dir, languages=False, voices={"ja": "Kyoko (Japanese (Japan))"})
        helpers.run(self.dir, "Stop", last_assistant_message="修正は完了しました。テストはすべて成功しました。", prompt_id="p1")
        log = base.wait_for(self.log, "this.")  # an English voice cannot read it, and says "this" for it
        self.assertIn(base.VOICE, log)
        self.assertNotIn("Kyoko", log)


if __name__ == "__main__":
    unittest.main()
