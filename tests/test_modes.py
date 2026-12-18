#!/usr/bin/env python3
"""The ladder and the brief switch, and the settings that hold them.

The commands that move along the ladder are tested in test_cli.py, and what is
read at each rung in test_updates.py and test_cues.py.
"""
import json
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
from voice_companion import state  # noqa: E402
from vc_agents import modes  # noqa: E402
from vc_agents import settings  # noqa: E402


class ModesTest(unittest.TestCase):
    def test_updates_is_the_rung_of_a_new_user_and_brief_is_off(self):
        self.assertEqual(modes.LADDER, ("ping", "final", "updates", "steps"))
        defaults = settings.defaults()
        self.assertEqual((defaults["ladder"], defaults["brief"]), ("updates", False))
        self.assertEqual(modes.rung({}), "updates")

    def test_the_updates_are_read_at_their_rung_and_above(self):
        self.assertEqual([modes.reads_updates({"ladder": rung}) for rung in modes.LADDER], [False, False, True, True])

    def test_the_steps_are_read_at_their_rung_only(self):
        self.assertEqual([modes.reads_steps({"ladder": rung}) for rung in modes.LADDER], [False, False, False, True])
        self.assertFalse(modes.reads_steps({}))  # a new user is at the rung of updates

    def test_ping_is_the_bottom_rung_and_the_ladder_walks_both_ways(self):
        self.assertEqual([modes.pings({"ladder": rung}) for rung in modes.LADDER], [True, False, False, False])
        config, walked = {"ladder": "ping"}, []
        for by in (1, 1, 1, 1, -1, -1, -1, -1):
            config = dict(config, ladder=modes.step(config, by) or config["ladder"])
            walked.append(config["ladder"])
        self.assertEqual(walked, ["final", "updates", "steps", "steps", "updates", "final", "ping", "ping"])
        self.assertIsNone(modes.step({"ladder": "steps"}, 1))
        self.assertIsNone(modes.step({"ladder": "ping"}, -1))

    def test_each_rung_is_said_in_words(self):
        # In the words of the reader apps' menu: How Much You Hear, and How a Reply Is Read (in full, in brief).
        self.assertEqual(modes.describe({"ladder": "ping"}),
                         "You hear pings only: the first paragraph when a turn ends, and one line when something waits "
                         "for you.")
        self.assertEqual(modes.describe({"ladder": "final"}), "You hear replies: the final reply of each turn, read in full.")
        self.assertEqual(modes.describe({"ladder": "updates"}),
                         "You hear replies and updates: the updates between tool calls and the final reply, read in full.")
        self.assertEqual(modes.describe({"ladder": "steps"}),
                         "You hear everything (experimental): the steps, the updates and the final reply, read in full.")

    def test_with_brief_on_a_reply_is_read_in_brief_and_at_ping_it_waits(self):
        self.assertEqual(modes.describe({"ladder": "final", "brief": True}),
                         "You hear replies: the final reply of each turn, read in brief.")
        self.assertEqual(modes.describe({"ladder": "updates", "brief": True}),
                         "You hear replies and updates: the updates between tool calls and the final reply, read in "
                         "brief.")
        self.assertEqual(modes.describe({"ladder": "steps", "brief": True}),
                         "You hear everything (experimental): the steps, the updates and the final reply, read in brief.")
        self.assertEqual(modes.describe({"ladder": "ping", "brief": True}),
                         "You hear pings only: the first paragraph when a turn ends, and one line when something waits "
                         "for you. Above pings, a reply is read in brief.")

    def test_the_state_is_both_settings_as_data(self):
        self.assertEqual(modes.state({}), {"hear": "updates", "brief": False})
        self.assertEqual(modes.state({"ladder": "steps", "brief": True}), {"hear": "everything", "brief": True})
        self.assertEqual(modes.state({"ladder": "ping", "brief": True}), {"hear": "pings", "brief": True})  # Brief waits, on
        self.assertEqual(modes.state({"ladder": "loud", "brief": 1}), {"hear": "updates", "brief": True})

    def test_what_is_not_a_rung_is_read_as_the_default(self):
        for config in ({"ladder": "verbose"}, {"ladder": 3}, {}):
            self.assertEqual(modes.rung(config), "updates", config)


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "config.json")
        patch = mock.patch.object(state, "CONFIG", self.path)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, data):
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def test_every_setting_of_the_table_is_the_engines_to_read_and_check(self):
        settings.register()
        self.assertEqual(sorted(settings.SETTINGS), ["brief", "confirm", "confirm_words", "decline_words", "ladder",
                                                    "read_commands"])
        self.assertEqual(state.EXTRA_SETTINGS["brief"], (False, "switch"))
        self.assertEqual(state.EXTRA_SETTINGS["ladder"], ("updates", ("ping", "final", "updates", "steps")))
        # A setting that the engine defines itself is not defined again here.
        for name in ("voice", "rate", "languages", "media_keys", "now_playing_title"):
            self.assertIn(name, state.DEFAULT_CONFIG, name)
            self.assertNotIn(name, settings.SETTINGS, name)
        # What became fixed behavior is no setting of either: nothing can switch it.
        for name in ("hush_on_prompt", "instant_commands", "unattended", "cues", "mic_pause"):
            self.assertNotIn(name, state.DEFAULT_CONFIG, name)
            self.assertNotIn(name, settings.SETTINGS, name)

    def test_defaults_when_there_is_no_file(self):
        loaded = settings.load()
        self.assertEqual((loaded["ladder"], loaded["brief"]), ("updates", False))
        self.assertFalse(os.path.exists(self.path))  # reading writes nothing

    def test_the_words_are_read_whatever_their_case_and_any_other_is_the_default(self):
        self.write({"ladder": "FINAL"})
        self.assertEqual(settings.load()["ladder"], "final")
        self.write({"ladder": " Ping"})
        self.assertEqual(settings.load()["ladder"], "ping")
        self.write({"ladder": ["steps"]})
        self.assertEqual(settings.load()["ladder"], "updates")

    def test_the_mode_of_an_earlier_version_becomes_the_ladder_or_brief_once_and_goes(self):
        for mode, ladder, brief in ((" PING", "ping", False), ("brief", "final", True), ("read", "final", False)):
            self.write({"mode": mode, "ladder": "final", "rate": 230})
            loaded = settings.load()
            self.assertEqual((loaded["ladder"], loaded["brief"], loaded["rate"]), (ladder, brief, 230), mode)
            with open(self.path, encoding="utf-8") as handle:
                self.assertNotIn("mode", json.load(handle), mode)

    def test_the_settings_of_an_earlier_version_are_not_read_and_the_file_is_left_alone(self):
        old = {"contract": False, "final": "brief", "middle": "off", "brief_min_chars": 400, "brief_words": 50,
               "questions": False, "alerts": False, "summary": False, "hush_on_prompt": False,
               "instant_commands": False, "unattended": True, "cues": False, "mic_pause": False, "rate": 230}
        self.write(old)
        loaded = settings.load()
        self.assertEqual((loaded["ladder"], loaded["brief"], loaded["rate"]), ("updates", False, 230))
        for gone in ("contract", "final", "middle", "brief_min_chars", "brief_words", "questions", "alerts",
                     "hush_on_prompt", "instant_commands", "unattended", "cues", "mic_pause"):
            self.assertNotIn(gone, loaded, gone)
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), old)  # nothing is mapped or taken out



class HearTest(unittest.TestCase):
    """`vc hear` names the four rungs: pings, replies, updates, everything."""

    def test_the_four_names_are_the_four_rungs_in_order(self):
        self.assertEqual(modes.HEAR, ("pings", "replies", "updates", "everything"))
        self.assertEqual([modes.rung_named(word) for word in modes.HEAR], list(modes.LADDER))
        self.assertEqual([modes.hearing({"ladder": rung}) for rung in modes.LADDER], list(modes.HEAR))
        self.assertEqual(modes.hearing({}), "updates")  # the default rung, and an unknown one reads as it
        self.assertEqual(modes.hearing({"ladder": "loud"}), "updates")

    def test_any_other_word_names_no_rung(self):
        for word in ("ping", "final", "steps", "Pings", "", "most", None):
            self.assertIsNone(modes.rung_named(word), word)

    def test_a_line_says_the_rung_as_the_menu_names_it_and_everything_is_experimental(self):
        self.assertEqual([modes.HEARD[rung] for rung in modes.LADDER],
                         ["pings only", "replies", "replies and updates", "everything (experimental)"])
        for rung in modes.LADDER:
            self.assertTrue(modes.describe({"ladder": rung}).startswith("You hear %s: " % modes.HEARD[rung]), rung)

if __name__ == "__main__":
    unittest.main()
