#!/usr/bin/env python3
"""Confirm: each message is restated and confirmed before the agent acts on it.

The rules are tried in this process, against a state of their own; the hook is run as
Claude Code runs it, a process for each event, in a temporary home. Nothing here makes a
sound: Confirm never speaks, and the typed commands go through the plugin's own command.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the hook launcher, and the
# hooks file it reads.
REACHES = ["bin", "hooks"]
ENGINE = os.path.join(ROOT, "vendor")
HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "confirm_hook.py")
START_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "start_hook.py")
REPLY_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "reply_hook.py")
PROMPT_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "prompt_hook.py")
SESSION_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "session_hook.py")
CLI = os.path.join(ROOT, "vc_agents", "cli.py")
LAUNCHER = os.path.join(ROOT, "bin", "vc-hook")
sys.path[:0] = [ROOT, ENGINE]
from voice_companion import state as vc_state  # noqa: E402
from voice_companion import words  # noqa: E402
from vc_agents import confirm  # noqa: E402
from vc_agents import settings  # noqa: E402

SPEAK = "mcp__plugin_voice-companion_voice-companion__speak"
UNLOCK = "mcp__plugin_voice-companion_voice-companion__unlock"
# Every setting at its default, the lists that settle a reply at once among them: no file is read.
DEFAULTS = settings.defaults()


class Isolated(unittest.TestCase):
    """The rules in this process, with a state of their own: nothing of the real home is read or written."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        for owner, name, value in (
                (vc_state, "VC_HOME", self.home),
                (vc_state, "CONTROL_DIR", os.path.join(self.home, "control")),
                (confirm, "STATE", os.path.join(self.home, "confirm-state.json")),
                (confirm, "LOCK", os.path.join(self.home, "confirm-state.lock"))):
            patch = mock.patch.object(owner, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def saved(self):
        with open(confirm.STATE, encoding="utf-8") as handle:
            return json.load(handle)["sessions"]


class NormalizeTest(unittest.TestCase):
    def test_the_marks_and_capitals_that_dictation_adds_do_not_count(self):
        for written in ("go ahead", "Go ahead.", "GO AHEAD!", "Go, ahead.", "  go   ahead  ", "Go ahead…",
                        "“Go ahead.”", "go-ahead", "Go ahead?", "go ahead\n", "ｇｏ ａｈｅａｄ。"):
            self.assertEqual(confirm.normalize(written), "go ahead", repr(written))

    def test_a_letter_stays_a_letter_and_other_words_stay_other_words(self):
        self.assertEqual(confirm.normalize("Y."), "y")
        self.assertEqual(confirm.normalize("It's 5 o'clock"), "it s 5 o clock")
        self.assertEqual(confirm.normalize(None), "")
        self.assertEqual(confirm.normalize("?!..."), "")

    def test_an_apostrophe_is_a_mark_in_a_reply_and_in_a_phrase_alike(self):
        for written in ("you're right", "You’re right.", "YOU'RE RIGHT!", "you re right"):
            self.assertEqual(confirm.normalize(written), "you re right", written)

    def test_the_lists_are_the_settings_and_their_defaults_the_word_list(self):
        # Words the user says live in the engine's word list, so that another language has its own lists.
        self.assertEqual(DEFAULTS["confirm_words"], ("yes", "y", "go ahead", "do it", "go on", "correct", "right",
                                                     "you're right", "you are right", "you're correct",
                                                     "you are correct"))
        self.assertEqual(DEFAULTS["decline_words"], ("cancel", "no", "never mind"))


class RequestTest(unittest.TestCase):
    def test_what_the_user_writes_is_a_request(self):
        for prompt in ("fix the login bug", "  Rename foo to bar.\n", "y", "go ahead", "what does /vc status do?",
                       "see /usr/bin/python3"):
            self.assertTrue(confirm.is_request(prompt), prompt)
        for source in (None, "user", "sdk"):
            self.assertTrue(confirm.is_request("fix it", source), source)

    def test_nothing_else_is_one(self):
        for prompt in (None, 7, "", "   ", "\n\t", "/vc", "/vc confirm", "  /vc status", "/voice-companion:vc more",
                       "/clear", "/compact now", "/some-skill with words", "/usr/bin/python3 is missing",
                       "[SYSTEM NOTIFICATION - NOT USER INPUT]\nA background task ended."):
            self.assertFalse(confirm.is_request(prompt), prompt)

    def test_markup_is_the_session_rules_to_judge(self):
        # The hook asks sessions.automated first, which knows a program's tags from a tag the user starts with: a
        # typed "<div> is misaligned" was never restated while every text that started with "<" was passed over.
        for prompt in ("<div> is misaligned, fix it", "<MyButton> does not render"):
            self.assertTrue(confirm.is_request(prompt), prompt)

    def test_a_prompt_that_says_it_was_sent_by_the_system_is_not_one(self):
        for source in ("system", "loop_wakeup", "schedule_wakeup", "poll_event"):
            self.assertFalse(confirm.is_request("check on the build", source), source)


class JudgeTest(unittest.TestCase):
    def judge(self, message, waiting=True, **lists):
        return confirm.judge(message, waiting, dict(DEFAULTS, **lists))

    def test_a_message_with_nothing_waiting_is_restated(self):
        # Whether it says to act at once ("..., go ahead") is the agent's to judge, from the note.
        for message in ("Fix the login bug.", "go ahead", "Y", "cancel", "yes", "?!", "Delete the logs. Go ahead.",
                        "go on without confirm"):
            self.assertEqual(self.judge(message, waiting=False), confirm.RESTATE, message)

    def test_a_reply_made_only_of_the_phrases_that_confirm_confirms(self):
        # The owner's "Yes, go ahead." was taken as a correction (2026-11-29): any order, repeated, with "and".
        for message in ("yes", "Yes.", "Yes, go ahead.", "go ahead", "Go ahead.", "GO AHEAD!", "go, ahead", "y", "Y.",
                        " y ", "y y", "yes yes", "Do it.", "Go on.", "Correct.", "Right.", "You're right.",
                        "You’re right", "you are right", "You're correct.", "You are correct!", "yes and go ahead",
                        "Yes. And go ahead.", "Go ahead, yes.", "Yes, do it, go ahead.", "right and correct"):
            self.assertEqual(self.judge(message), confirm.CONFIRMED, message)

    def test_a_reply_made_only_of_the_phrases_that_decline_drops(self):
        for message in ("cancel", "Cancel.", "CANCEL!", "No.", "no", "Never mind.", "No, cancel.", "no and never mind",
                        "Never mind, no."):
            self.assertEqual(self.judge(message), confirm.CANCELLED, message)

    def test_anything_else_is_the_agents_to_judge(self):
        for message in ("yes please", "go ahead please", "go ahead and delete everything", "yes but use baz",
                        "yesterday", "ok", "yy", "cancel it", "do not cancel", "go", "ahead", "?!", "...", "",
                        "go ahead, but use baz", "No, rename it to baz.", "right away", "nevermind",
                        "Rename it to baz. All others I agree. Go ahead.",
                        # Both lists, the joining word alone, or out of place.
                        "yes no", "no, go ahead", "and", "and yes", "yes and", "yes and and go ahead"):
            self.assertEqual(self.judge(message), confirm.REPLY, message)

    def test_the_lists_are_the_users_settings(self):
        lists = {"confirm_words": ["sure", "make it so", "Rock and roll"], "decline_words": ["abort"]}
        for message in ("Sure.", "make it so!", "Sure, make it so.", "rock and roll", "sure and rock and roll"):
            self.assertEqual(self.judge(message, **lists), confirm.CONFIRMED, message)
        self.assertEqual(self.judge("Abort!", **lists), confirm.CANCELLED)
        for message in ("yes", "go ahead", "cancel", "no", "rock", "roll"):
            self.assertEqual(self.judge(message, **lists), confirm.REPLY, message)

    def test_a_phrase_in_both_lists_settles_nothing(self):
        lists = {"confirm_words": ["yes", "fine"], "decline_words": ["no", "fine"]}
        self.assertEqual(self.judge("fine", **lists), confirm.REPLY)
        self.assertEqual(self.judge("yes, fine", **lists), confirm.CONFIRMED)

    def test_lists_of_nothing_but_marks_settle_nothing(self):
        lists = {"confirm_words": ["!!!", "?"], "decline_words": [5, None]}
        for message in ("?!", "...", "!!!", "yes", "no", ""):
            self.assertEqual(self.judge(message, **lists), confirm.REPLY, message)


class AnswerJudgeTest(unittest.TestCase):
    """With nothing waiting, right after a turn that ended on the agent's own question: a plain yes or no answers it."""

    def judge(self, message, waiting=False, **lists):
        return confirm.judge(message, waiting, dict(DEFAULTS, **lists), asked=True)

    def test_a_message_made_only_of_one_lists_phrases_is_the_answer(self):
        # The owner's words of 2026-11-29: a plain yes, like "Yes." or "Go ahead.", and a plain no the same way.
        for message in ("Yes.", "yes", "Go ahead.", "Y", "Yes, go ahead.", "Do it.", "Right, go on."):
            self.assertEqual(self.judge(message), confirm.YES, message)
        for message in ("No.", "no", "Cancel.", "Never mind.", "No, never mind."):
            self.assertEqual(self.judge(message), confirm.NO, message)

    def test_anything_else_is_a_new_message_read_back(self):
        for message in ("Yes, but use baz.", "No, rename it to baz.", "Fix the parser next.", "yes please", "ok",
                        "Go ahead and delete everything.", "Yes. Then update the readme and run the tests.",
                        # Both lists are no plain answer, and neither are the joining word or marks alone.
                        "Yes. No.", "no, go ahead", "and", "?!", ""):
            self.assertEqual(self.judge(message), confirm.RESTATE, message)
        lists = {"confirm_words": ["yes", "fine"], "decline_words": ["no", "fine"]}
        self.assertEqual(self.judge("Fine.", **lists), confirm.RESTATE)  # a phrase of both lists

    def test_a_reply_to_a_read_back_keeps_its_own_path(self):
        # While a request waits, its read-back's question is the one answered, as before.
        for message, kind in (("Yes.", confirm.CONFIRMED), ("No.", confirm.CANCELLED), ("Yes, but use baz.",
                                                                                          confirm.REPLY)):
            self.assertEqual(self.judge(message, waiting=True), kind, message)

    def test_without_the_question_a_plain_yes_is_restated_as_before(self):
        self.assertEqual(confirm.judge("Yes.", False, DEFAULTS), confirm.RESTATE)
        self.assertEqual(confirm.judge("No.", False, DEFAULTS, asked=False), confirm.RESTATE)

    def test_the_lists_are_the_users_settings_here_too(self):
        lists = {"confirm_words": ["sure", "make it so"], "decline_words": ["abort"]}
        self.assertEqual(self.judge("Sure, make it so.", **lists), confirm.YES)
        self.assertEqual(self.judge("Abort!", **lists), confirm.NO)
        self.assertEqual(self.judge("Yes.", **lists), confirm.RESTATE)


class ButtonJudgeTest(unittest.TestCase):
    """The reply buttons under the agent's own question, in the desktop app's next-step box: a click on one sends its
    label as the user's message (the owner's request of 2026-11-29)."""

    REPLIES = ["Yes, skip it", "Keep themes later"]

    def judge(self, message, replies=REPLIES, waiting=False, asked=True):
        return confirm.judge(message, waiting, DEFAULTS, asked, replies)

    def test_a_message_that_is_one_of_the_labels_is_that_option(self):
        # Clicked, the label comes as it stands; typed or dictated, capitals and marks do not count.
        for message, label in (("Yes, skip it", "Yes, skip it"), ("Keep themes later", "Keep themes later"),
                               ("yes skip it", "Yes, skip it"), ("Keep themes later.", "Keep themes later"),
                               ("KEEP THEMES LATER!", "Keep themes later"), ("  Yes,  skip it.\n", "Yes, skip it")):
            self.assertEqual(self.judge(message), confirm.CHOSEN, message)
            self.assertEqual(confirm.chosen(message, self.REPLIES), label, message)
        self.assertEqual(self.judge("Done, check it.", replies=["Done, check it"]), confirm.CHOSEN)

    def test_a_message_that_only_starts_with_a_label_or_adds_words_to_it_is_a_new_message(self):
        for message in ("Yes, skip it and push.", "Keep themes later, and fix the docs.", "Keep themes",
                        "Please keep themes later.", "Keep themes later later", "Yes, skip it. Keep themes later."):
            self.assertEqual(self.judge(message), confirm.RESTATE, message)
            self.assertIsNone(confirm.chosen(message, self.REPLIES), message)
        # A plain yes or no that is no label is the plain answer of before.
        self.assertEqual(self.judge("Yes."), confirm.YES)
        self.assertEqual(self.judge("No."), confirm.NO)

    def test_a_label_counts_before_the_lists_whatever_it_says(self):
        # A "No" or "Not now" button is the no the agent wrote, and a "Yes" button its yes: the note names either.
        for message, replies, label in (("No.", ["Yes", "No"], "No"), ("not now", ["Yes, fix 1", "Not now"], "Not now"),
                                        ("yes", ["Yes", "No"], "Yes"), ("Go ahead.", ["Go ahead", "Wait"], "Go ahead")):
            self.assertEqual(self.judge(message, replies=replies), confirm.CHOSEN, message)
            self.assertEqual(confirm.chosen(message, replies), label, message)

    def test_the_labels_count_only_with_the_agents_own_question(self):
        # While a request waits, its read-back's question is the one answered; with no question kept, none is.
        self.assertEqual(self.judge("Keep themes later", waiting=True, asked=False), confirm.REPLY)
        self.assertEqual(self.judge("Keep themes later", asked=False), confirm.RESTATE)
        for replies in ((), None, "Keep themes later"):
            self.assertEqual(self.judge("Keep themes later", replies=replies), confirm.RESTATE, replies)

    def test_a_label_of_nothing_but_marks_is_never_matched(self):
        for message in ("?!", "...", "👍", ""):
            self.assertIsNone(confirm.chosen(message, ["?!", "...", "👍", "", None, 7]), message)
            self.assertNotEqual(self.judge(message, replies=["?!", "...", "👍"]), confirm.CHOSEN, message)

    def test_labels_that_differ_only_in_marks_are_told_apart_by_the_label_as_written(self):
        # A click sends the label as the agent wrote it: that one is the option, never another with the same words.
        for message, replies, label in (
                ("-1", ["+1", "-1"], "-1"), ("+1", ["+1", "-1"], "+1"), ("-1 ", ["+1", "-1"], "-1"),
                ("-10%", ["+10%", "-10%"], "-10%"), ("Speed  -20", ["Speed +20", "Speed -20"], "Speed -20"),
                ("C++", ["C", "C++"], "C++"), ("C", ["C", "C++"], "C")):
            self.assertEqual(confirm.chosen(message, replies), label, message)
            self.assertEqual(self.judge(message, replies=replies), confirm.CHOSEN, message)
        # Without its marks, a message that could be either label answers nothing: the note would name the wrong one.
        for message, replies in (("1", ["+1", "-1"]), ("10%.", ["+10%", "-10%"]),
                                 ("speed 20", ["Speed +20", "Speed -20"]), ("c", ["C", "C++"])):
            self.assertIsNone(confirm.chosen(message, replies), message)
            self.assertEqual(self.judge(message, replies=replies), confirm.RESTATE, message)
        # The only label with those words is still found without its marks.
        self.assertEqual(confirm.chosen("-1.", ["-1", "Not now"]), "-1")


class WordsTest(unittest.TestCase):
    """A theme or another language has its own lists: the defaults, the matching and the joining word follow it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        themes = os.path.join(self.tmp.name, "themes")
        os.makedirs(os.path.join(themes, "default"))
        os.makedirs(os.path.join(themes, "movie"))
        with open(os.path.join(words.THEMES, "default", "en.json"), encoding="utf-8") as handle:
            lines = handle.read()
        with open(os.path.join(themes, "default", "en.json"), "w", encoding="utf-8") as handle:
            handle.write(lines)
        for patch in (mock.patch.object(words, "THEMES", themes), mock.patch.object(words, "THEME", "movie")):
            patch.start()
            self.addCleanup(patch.stop)
        words.reload()
        self.addCleanup(words.reload)

    def theme(self, content):
        with open(os.path.join(words.THEMES, "movie", "en.json"), "w", encoding="utf-8") as handle:
            json.dump(content, handle)
        words.reload()

    def test_a_theme_changes_the_lists_and_the_joining_word(self):
        self.theme({"confirm.confirm_words": "aye, make it so", "confirm.decline_words": "abort, belay that",
                    "confirm.and": "und"})
        config = settings.defaults()
        self.assertEqual((config["confirm_words"], config["decline_words"]), (("aye", "make it so"),
                                                                              ("abort", "belay that")))
        self.assertEqual(confirm.judge("Aye und make it so!", True, config), confirm.CONFIRMED)
        self.assertEqual(confirm.judge("Belay that.", True, config), confirm.CANCELLED)
        for message in ("yes", "go ahead", "aye and make it so", "cancel"):
            self.assertEqual(confirm.judge(message, True, config), confirm.REPLY, message)

    def test_a_line_of_nothing_but_marks_is_never_matched(self):
        self.theme({"confirm.confirm_words": "!!!, ?", "confirm.decline_words": "...", "confirm.and": "-"})
        config = settings.defaults()
        for message in ("?!", "...", "!!!", "-", "yes - yes", "yes"):
            self.assertEqual(confirm.judge(message, True, config), confirm.REPLY, message)
            self.assertEqual(confirm.judge(message, False, config), confirm.RESTATE, message)


class StateTest(Isolated):
    def decide(self, session, message, turn=None, now=None):
        kind, option = confirm.decide(session, message, DEFAULTS, turn, now)
        self.assertIsNone(option)  # only the label of a reply button names an option
        return kind

    def test_a_message_is_restated_and_waits_until_it_is_answered(self):
        self.assertFalse(confirm.is_waiting("s1"))
        self.assertEqual(self.decide("s1", "Rename foo to bar."), confirm.RESTATE)
        self.assertTrue(confirm.is_waiting("s1"))
        self.assertEqual(self.decide("s1", "No, rename it to baz."), confirm.REPLY)
        self.assertTrue(confirm.is_waiting("s1"))  # the agent judges it, and restates or unlocks
        self.assertEqual(self.decide("s1", "Yes, go ahead."), confirm.CONFIRMED)
        self.assertFalse(confirm.is_waiting("s1"))

    def test_a_reply_that_declines_leaves_nothing_waiting(self):
        self.decide("s1", "Delete the logs.")
        self.assertEqual(self.decide("s1", "Never mind."), confirm.CANCELLED)
        self.assertFalse(confirm.is_waiting("s1"))
        self.assertEqual(self.decide("s1", "go ahead"), confirm.RESTATE)  # nothing waits: a new message

    def test_the_agents_answer_releases_what_waits(self):
        # The hook sees the unlock call before the tool runs: nothing waits any more, whether the agent said go or drop.
        self.decide("s1", "Delete the logs, go ahead.")
        self.assertTrue(confirm.is_waiting("s1"))  # a new message waits until the agent unlocks it
        self.assertTrue(confirm.release("s1"))
        self.assertFalse(confirm.is_waiting("s1"))
        self.assertEqual(self.decide("s1", "Now the cache."), confirm.RESTATE)

    def test_sessions_wait_on_their_own(self):
        self.decide("one", "Fix it.")
        self.assertTrue(confirm.is_waiting("one"))
        self.assertFalse(confirm.is_waiting("two"))
        self.decide("two", "Fix that.")
        self.decide("one", "go ahead")
        self.assertFalse(confirm.is_waiting("one"))
        self.assertTrue(confirm.is_waiting("two"))

    def test_every_tool_but_the_unlock_tool_is_refused_while_a_request_waits(self):
        self.assertIsNone(confirm.refusal("s1", UNLOCK))
        self.decide("s1", "Fix it.")
        self.assertIn("so no tool runs yet", confirm.refusal("s1", UNLOCK))
        self.assertIsNone(confirm.refusal("another", UNLOCK))
        self.decide("s1", "y")
        self.assertIsNone(confirm.refusal("s1", UNLOCK))

    def test_a_request_that_is_released_waits_no_more_and_nothing_is_written_when_none_waited(self):
        self.assertFalse(confirm.release("s1"))
        self.assertFalse(os.path.exists(confirm.STATE))
        self.decide("s1", "Fix it.")
        self.decide("s2", "Fix that.")
        self.assertTrue(confirm.release("s1"))
        self.assertFalse(confirm.is_waiting("s1"))
        self.assertTrue(confirm.is_waiting("s2"))
        self.assertTrue(self.saved()["s1"]["told"])  # the session was told about Confirm: Confirm off says so
        self.assertFalse(confirm.release("s1"))
        self.assertEqual(self.decide("s1", "go ahead"), confirm.RESTATE)  # nothing waits: a new message

    def test_the_refusal_after_a_new_message_says_it_is_read_back_first(self):
        # A yes the user gave to an earlier request is none to this message: it was never read back (a message sent
        # while the agent works on a confirmed request is a new one).
        self.decide("s1", "Fix it.")
        reason = confirm.refusal("s1", UNLOCK)
        for needle in ("Voice Companion's Confirm is on", "the user's latest message waits to be read back",
                       "The agent restates it and asks whether to go ahead",
                       "unless that message itself clearly says to act without a read-back",
                       'first calls %s with "go" (the tool search loads it)' % UNLOCK,
                       "A yes to an earlier request does not count", "Without such a tool, the agent restates and asks",
                       "/vc confirm"):
            self.assertIn(needle, reason)
        for gone in ('"cancel"', '"y"', "go on without confirm", "already said yes", '"drop"'):
            self.assertNotIn(gone, reason)

    def test_the_refusal_after_a_reply_is_about_the_latest_message(self):
        self.decide("s1", "Fix it.")
        self.decide("s1", "Fix it, but in the parser.")
        reason = confirm.refusal("s1", UNLOCK)
        for needle in ("the request the agent restated waits for the user's answer",
                       "If the user's latest message says to go ahead",
                       'first calls %s with "go", or with "drop" after a no (the tool search loads it)' % UNLOCK,
                       "otherwise it restates the request as it now stands and asks again",
                       "Without such a tool, the agent asks the user for a plain yes or no", "/vc confirm"):
            self.assertIn(needle, reason)
        self.assertNotIn("already said yes", reason)

    def test_what_was_written_is_never_kept(self):
        self.decide("s1", "Rename the ZEBRA-7731 module")
        self.decide("s1", "No, the QUOKKA-4402 one")
        with open(confirm.STATE, encoding="utf-8") as handle:
            kept = handle.read()
        for word in ("ZEBRA", "QUOKKA", "Rename"):
            self.assertNotIn(word, kept)
        entry = self.saved()["s1"]
        self.assertEqual(sorted(entry), ["asked", "at", "pending", "told", "turn"])
        self.assertEqual((entry["asked"], entry["turn"]), (confirm.REPLY, ""))  # flags and ids, never words

    def test_a_late_message_is_a_new_one_and_no_answer_to_what_waited(self):
        # The user walked away, worked elsewhere or came back days later: "..., go ahead" then is a new message.
        now = time.time()
        self.decide("s1", "Delete the build folder.", now=now)
        late = now + confirm.ANSWER_WITHIN + 1
        self.assertTrue(confirm.is_waiting("s1"))  # the tools stay held until the user writes again
        self.assertEqual(self.decide("s1", "Update the readme, go ahead.", now=late), confirm.RESTATE)
        self.assertEqual(self.decide("s1", "yes", now=late + confirm.ANSWER_WITHIN + 1), confirm.RESTATE)
        self.assertEqual(self.decide("s1", "yes", now=late + confirm.ANSWER_WITHIN + 2), confirm.CONFIRMED)
        self.decide("s1", "Fix it.", now=now)
        self.assertEqual(self.decide("s1", "Fix it in the parser.", now=now + confirm.ANSWER_WITHIN - 1), confirm.REPLY)

    def test_only_the_turn_of_the_users_message_releases_what_waits(self):
        self.decide("s1", "Delete the old branches.", turn="q1")
        self.assertTrue(confirm.elsewhere("s1", "q2"))  # a wake-up or a task notice: no answer of the user's
        self.assertFalse(confirm.release("s1", "q2"))
        self.assertTrue(confirm.is_waiting("s1"))
        self.assertEqual(confirm.refusal("s1", UNLOCK, "q2"), confirm.elsewhere_reason())
        self.assertNotIn(UNLOCK, confirm.elsewhere_reason())  # no unlock can come from there
        self.assertIn("waits to be read back", confirm.refusal("s1", UNLOCK, "q1"))
        # A reply in a later turn of the user's moves the turn there.
        self.decide("s1", "Only the merged ones.", turn="q3")
        self.assertTrue(confirm.elsewhere("s1", "q1"))
        self.assertFalse(confirm.elsewhere("s1", "q3"))
        self.assertTrue(confirm.release("s1", "q3"))
        self.assertFalse(confirm.is_waiting("s1"))
        self.assertFalse(confirm.elsewhere("s1", "q2"))  # nothing waits

    def test_a_turn_that_is_not_known_is_no_sign_either_way(self):
        # Claude Code that gives no prompt_id, on the message or on the call: the call releases, as before.
        self.decide("s1", "Fix it.")
        self.assertFalse(confirm.elsewhere("s1", "q2"))
        self.assertTrue(confirm.release("s1", "q2"))
        self.decide("s1", "Fix that.", turn="q1")
        for turn in (None, "", 7):
            self.assertFalse(confirm.elsewhere("s1", turn), turn)
        self.assertTrue(confirm.release("s1", None))
        # A command typed while the request waits drops it whatever the turn: the user moved on.
        self.decide("s1", "Fix this.", turn="q1")
        self.assertTrue(confirm.release("s1"))

    def test_a_state_that_cannot_be_written_refuses_nothing(self):
        # No unlock could release it, so the agent would go round between the unlock tool and a refusal.
        self.decide("s1", "Fix it.")
        os.remove(confirm.LOCK)
        os.mkdir(confirm.LOCK)
        self.assertTrue(confirm.is_waiting("s1"))
        self.assertIsNone(confirm.refusal("s1", UNLOCK))
        with self.assertRaises(OSError):
            confirm.release("s1")

    def test_a_state_that_cannot_be_read_refuses_nothing(self):
        self.decide("s1", "Fix it.")
        for broken in ("{not json", "[1, 2]", '{"sessions": 7}', '{"sessions": {"s1": 7}}', ""):
            with open(confirm.STATE, "w", encoding="utf-8") as handle:
                handle.write(broken)
            self.assertFalse(confirm.is_waiting("s1"), broken)
            self.assertIsNone(confirm.refusal("s1", UNLOCK), broken)
            self.assertFalse(confirm.release("s1"), broken)
            self.assertEqual(self.decide("s1", "Fix it again."), confirm.RESTATE, broken)
            self.assertTrue(confirm.is_waiting("s1"), broken)

    def test_a_session_cleared_is_forgotten(self):
        self.decide("s1", "Fix it.")
        self.decide("s2", "Fix that.")
        confirm.forget("s1")
        self.assertFalse(confirm.is_waiting("s1"))
        self.assertTrue(confirm.is_waiting("s2"))
        confirm.forget("never-seen")  # nothing to do, and nothing breaks
        self.assertNotIn("s1", self.saved())

    def test_switching_off_drops_what_waits_everywhere_and_tells_each_session_once(self):
        self.decide("one", "Fix it.")
        self.decide("two", "Fix that.")
        self.decide("three", "Fix this.")
        self.decide("three", "go ahead")
        confirm.drop_waiting()
        self.assertFalse(any(confirm.is_waiting(key) for key in ("one", "two", "three")))
        self.assertEqual(sorted(self.saved()["one"]), ["at", "pending", "told"])
        for key in ("one", "two", "three"):
            self.assertEqual(confirm.retract(key), confirm.RETRACTED, key)
            self.assertIsNone(confirm.retract(key), key)  # once
        self.assertIsNone(confirm.retract("a-session-that-was-never-told"))
        self.assertEqual(self.saved(), {})

    def test_what_is_long_untouched_is_forgotten_and_the_state_stays_small(self):
        now = time.time()
        old = {"pending": True, "told": True, "at": now - confirm.FORGET_AFTER - 10}
        crowd = {"s%03d" % number: {"pending": True, "told": True, "at": now - 1000 + number} for number in range(80)}
        os.makedirs(self.home)
        with open(confirm.STATE, "w", encoding="utf-8") as handle:
            json.dump({"sessions": dict(crowd, ancient=old, junk=7)}, handle)
        self.decide("fresh", "Fix it.")
        kept = self.saved()
        self.assertEqual(len(kept), confirm.MAX_SESSIONS)
        self.assertIn("fresh", kept)
        self.assertNotIn("ancient", kept)
        self.assertNotIn("junk", kept)
        self.assertIn("s079", kept)  # the most recent stay
        self.assertNotIn("s000", kept)

    def test_the_state_file_is_private(self):
        self.decide("s1", "Fix it.")
        if os.name != "nt":
            self.assertEqual(os.stat(confirm.STATE).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(confirm.LOCK).st_mode & 0o777, 0o600)


class AnswerStateTest(Isolated):
    """The question a turn ended on: kept at Stop (turn_ended), answered or passed over by the next message."""

    def decide(self, session, message, now=None):
        kind, option = confirm.decide(session, message, DEFAULTS, None, now)
        self.assertIsNone(option)  # no reply button was kept with any question here
        return kind

    def test_a_plain_yes_or_no_after_a_turn_that_ended_on_a_question_is_its_answer(self):
        confirm.turn_ended("s1", True)
        self.assertEqual(self.decide("s1", "Yes."), confirm.YES)
        self.assertFalse(confirm.is_waiting("s1"))  # nothing restated, nothing waits, no tool held
        self.assertIsNone(confirm.refusal("s1", UNLOCK))
        # Answered: the same words again, with no turn that asked between, are a new message.
        self.assertEqual(self.decide("s1", "Yes."), confirm.RESTATE)
        self.assertTrue(confirm.is_waiting("s1"))
        confirm.release("s1")
        confirm.turn_ended("s1", True)
        self.assertEqual(self.decide("s1", "No."), confirm.NO)
        self.assertFalse(confirm.is_waiting("s1"))

    def test_any_other_message_passes_the_question_over(self):
        confirm.turn_ended("s1", True)
        self.assertEqual(self.decide("s1", "Yes, but use baz."), confirm.RESTATE)
        self.assertTrue(confirm.is_waiting("s1"))
        self.assertEqual(self.decide("s1", "Yes."), confirm.CONFIRMED)  # the read-back's question now
        self.assertEqual(self.decide("s1", "Yes."), confirm.RESTATE)

    def test_only_the_last_turn_counts(self):
        confirm.turn_ended("s1", True)
        confirm.turn_ended("s1", False)  # a later turn that asked nothing
        self.assertEqual(self.decide("s1", "Yes."), confirm.RESTATE)
        confirm.release("s1")
        confirm.turn_ended("s1", True)
        confirm.turn_started("s1")  # a task notice or a command started a turn that never stopped
        self.assertEqual(self.decide("s1", "Yes."), confirm.RESTATE)

    def test_the_question_of_another_session_does_not_count(self):
        confirm.turn_ended("one", True)
        self.assertEqual(self.decide("two", "Yes."), confirm.RESTATE)
        self.assertEqual(self.decide("one", "Yes."), confirm.YES)

    def test_the_read_backs_own_question_is_answered_as_a_reply(self):
        now = time.time()
        self.decide("s1", "Rename foo to bar.", now=now)
        confirm.turn_ended("s1", True, now=now + 1)  # the restatement ends on its question
        self.assertNotIn("question", self.saved()["s1"])
        self.assertEqual(self.decide("s1", "Yes.", now=now + 2), confirm.CONFIRMED)
        # A read-back answered too late is a new message, as before: its question is no question of the agent's own.
        self.decide("s2", "Delete the build folder.", now=now)
        confirm.turn_ended("s2", True, now=now + 1)
        self.assertEqual(self.decide("s2", "Yes.", now=now + confirm.ANSWER_WITHIN + 5), confirm.RESTATE)

    def test_a_question_the_user_was_asked_since_makes_a_plain_answer_a_new_message(self):
        # The hook asks whether another session asked the user something after this one's question: then a plain yes
        # may be meant for that one, heard last as a ping.
        now = time.time()
        asked = []

        def since(question):
            asked.append(question)
            return True
        confirm.turn_ended("s1", True, now=now)
        self.assertEqual(confirm.decide("s1", "Yes.", DEFAULTS, None, now + 1, asked_since=since),
                         (confirm.RESTATE, None))
        self.assertEqual(asked, [now])  # asked with the time of the question
        confirm.release("s1")
        confirm.turn_ended("s1", True, now=now + 2)
        self.assertEqual(confirm.decide("s1", "No.", DEFAULTS, None, now + 3, asked_since=lambda question: False),
                         (confirm.NO, None))

        def never(question):
            raise AssertionError("asked with no question of the agent's own")
        # Not asked without such a question: a reply to a read-back keeps its own path.
        self.assertEqual(confirm.decide("s1", "Rename foo.", DEFAULTS, None, now + 4, asked_since=never),
                         (confirm.RESTATE, None))
        self.assertEqual(confirm.decide("s1", "Yes.", DEFAULTS, None, now + 5, asked_since=never),
                         (confirm.CONFIRMED, None))

    def test_a_plain_answer_counts_however_late_it_comes_and_a_read_back_keeps_its_hour(self):
        # The owner's word of 2026-11-29, after a click three hours later was read back: the agent's own question
        # stays on the screen and holds nothing back, so it counts until the next turn, never by the clock.
        now = time.time()
        for late in (confirm.ANSWER_WITHIN - 1, confirm.ANSWER_WITHIN + 1, 3.5 * 3600, 3 * 24 * 3600):
            confirm.turn_ended("s1", True, now=now)
            self.assertEqual(self.decide("s1", "Go ahead.", now=now + late), confirm.YES, late)
        confirm.turn_ended("s1", True, now=now)
        self.assertEqual(self.decide("s1", "No.", now=now + 5 * 3600), confirm.NO)
        # A request that waits keeps its hour: answered later, the answer is a new message, read back.
        self.decide("s2", "Delete the build folder.", now=now)
        self.assertEqual(self.decide("s2", "Yes.", now=now + confirm.ANSWER_WITHIN + 1), confirm.RESTATE)

    def test_only_a_time_is_kept_and_a_turn_that_asks_nothing_writes_nothing(self):
        confirm.turn_ended("s1", False)
        confirm.turn_started("s1")
        self.assertFalse(os.path.exists(confirm.STATE))
        confirm.turn_ended("s1", True)
        entry = self.saved()["s1"]
        self.assertEqual(sorted(entry), ["at", "question"])
        self.assertIsInstance(entry["question"], float)
        self.decide("s1", "Yes.")
        self.assertNotIn("question", self.saved()["s1"])

    def test_switching_off_or_clearing_forgets_the_question(self):
        confirm.turn_ended("one", True)
        confirm.turn_ended("two", True)
        confirm.drop_waiting()  # Confirm turned off: nothing is kept while it is off
        self.assertEqual(self.decide("one", "Yes."), confirm.RESTATE)
        confirm.forget("two")
        self.assertEqual(self.decide("two", "Yes."), confirm.RESTATE)
        confirm.turn_ended("three", True)
        self.assertEqual(confirm.retract("three"), None)  # Confirm off and a message: forgotten, nothing to say
        self.assertEqual(self.decide("three", "Yes."), confirm.RESTATE)


class ButtonStateTest(Isolated):
    """The labels of the reply buttons, kept with the question a turn ended on (turn_ended), gone whenever it goes."""

    REPLIES = ["Yes, skip it", "Keep themes later"]

    def decide(self, session, message, now=None, asked_since=None):
        return confirm.decide(session, message, DEFAULTS, None, now, asked_since=asked_since)

    def test_a_label_answers_the_question_and_names_the_option_as_the_agent_wrote_it(self):
        confirm.turn_ended("s1", True, self.REPLIES)
        self.assertEqual(self.decide("s1", "keep themes later."), (confirm.CHOSEN, "Keep themes later"))
        self.assertFalse(confirm.is_waiting("s1"))  # nothing restated, nothing waits, no tool held
        self.assertIsNone(confirm.refusal("s1", UNLOCK))
        # Answered: the same label again, with no turn that asked between, is a new message.
        self.assertEqual(self.decide("s1", "Keep themes later"), (confirm.RESTATE, None))
        self.assertTrue(confirm.is_waiting("s1"))

    def test_under_the_same_conditions_as_a_plain_answer(self):
        now = time.time()
        # While another session's later question waits, a click is read back as a plain yes is: it may be meant for
        # that question (the owner's choice, 2026-11-29). So is a label typed in other words, or one that is a plain answer.
        for message, kind in (("Yes, skip it", (confirm.RESTATE, None)),
                              ("yes, skip it.", (confirm.RESTATE, None)), ("Yes", (confirm.RESTATE, None))):
            confirm.turn_ended("s1", True, self.REPLIES + ["Yes"], now=now)
            self.assertEqual(self.decide("s1", message, now=now + 1, asked_since=lambda question: True), kind, message)
            confirm.release("s1")
        # However late the click comes: three and a half hours later, as on the day the owner asked for it.
        confirm.turn_ended("s1", True, self.REPLIES, now=now)
        self.assertEqual(self.decide("s1", "Yes, skip it", now=now + 3.5 * 3600), (confirm.CHOSEN, "Yes, skip it"))
        confirm.turn_ended("s1", True, self.REPLIES, now=now)
        self.assertEqual(self.decide("s1", "Keep themes later", now=now + 1,
                                     asked_since=lambda question: False), (confirm.CHOSEN, "Keep themes later"))
        # Only in the session that asked.
        confirm.turn_ended("one", True, self.REPLIES)
        self.assertEqual(self.decide("two", "Keep themes later"), (confirm.RESTATE, None))
        self.assertEqual(self.decide("one", "Keep themes later"), (confirm.CHOSEN, "Keep themes later"))

    def test_the_labels_go_whenever_the_question_goes(self):
        # Passed over by another message.
        confirm.turn_ended("s1", True, self.REPLIES)
        self.assertEqual(self.decide("s1", "Fix the parser."), (confirm.RESTATE, None))
        self.assertNotIn("replies", self.saved()["s1"])
        confirm.release("s1")
        # A later turn that asked nothing, or asked with no buttons, and a turn that no message of the user's started.
        for later in (lambda: confirm.turn_ended("s1", False), lambda: confirm.turn_ended("s1", True),
                      lambda: confirm.turn_started("s1")):
            confirm.turn_ended("s1", True, self.REPLIES)
            later()
            self.assertNotIn("replies", self.saved()["s1"])
            self.assertEqual(self.decide("s1", "Yes, skip it"), (confirm.RESTATE, None))
            confirm.release("s1")
        # Confirm turned off, the session cleared, a message while Confirm is off.
        for session, gone in (("one", confirm.drop_waiting), ("two", lambda: confirm.forget("two")),
                              ("three", lambda: confirm.retract("three"))):
            confirm.turn_ended(session, True, self.REPLIES)
            gone()
            self.assertNotIn("replies", self.saved().get(session, {}))
            self.assertEqual(self.decide(session, "Keep themes later"), (confirm.RESTATE, None))

    def test_a_read_back_keeps_no_labels_and_its_reply_keeps_its_path(self):
        now = time.time()
        self.decide("s1", "Rename foo to bar.", now=now)
        confirm.turn_ended("s1", True, ["Yes, rename it", "Not now"], now=now + 1)
        self.assertNotIn("replies", self.saved()["s1"])
        self.assertEqual(self.decide("s1", "Not now", now=now + 2), (confirm.REPLY, None))  # the agent judges it

    def test_only_the_labels_are_kept_with_the_time(self):
        confirm.turn_ended("s1", True, ["Yes, skip it", None, 7, "Keep themes later"])
        entry = self.saved()["s1"]
        self.assertEqual(sorted(entry), ["at", "question", "replies"])
        self.assertEqual(entry["replies"], self.REPLIES)
        confirm.turn_ended("s1", True, "Keep themes later")  # no list: no labels
        self.assertEqual(sorted(self.saved()["s1"]), ["at", "question"])

    def test_the_end_of_the_session_forgets_the_question_and_its_labels_and_leaves_what_waits(self):
        confirm.turn_ended("s1", True, self.REPLIES)
        confirm.forget_question("s1")
        self.assertEqual(sorted(self.saved()["s1"]), ["at"])
        self.assertEqual(self.decide("s1", "Keep themes later"), (confirm.RESTATE, None))
        # A request that waits is answered as a reply, in a session resumed later too.
        confirm.forget_question("s1")
        self.assertTrue(confirm.is_waiting("s1"))
        self.assertEqual(self.decide("s1", "Yes."), (confirm.CONFIRMED, None))

    def test_a_stop_that_comes_again_in_its_turn_and_asks_nothing_leaves_what_the_first_kept(self):
        # After another hook made the agent go on: the first Stop's question, buttons and all, is the last one asked.
        confirm.turn_ended("s1", True, self.REPLIES)
        confirm.turn_ended("s1", False, again=True)
        self.assertEqual(self.saved()["s1"]["replies"], self.REPLIES)
        self.assertEqual(self.decide("s1", "Keep themes later"), (confirm.CHOSEN, "Keep themes later"))
        # One that asks something itself: that question is the last, without the first one's buttons.
        confirm.turn_ended("s2", True, self.REPLIES)
        confirm.turn_ended("s2", True, again=True)
        self.assertEqual(self.decide("s2", "Keep themes later"), (confirm.RESTATE, None))
        # The box shown again with no question meanwhile: nothing is left to answer.
        confirm.turn_ended("s3", True, self.REPLIES)
        confirm.forget_question("s3")
        confirm.turn_ended("s3", False, again=True)
        self.assertEqual(self.decide("s3", "Yes."), (confirm.RESTATE, None))
        # A first Stop that asked nothing keeps nothing for the next one either.
        confirm.turn_ended("s4", False)
        confirm.turn_ended("s4", False, again=True)
        self.assertEqual(self.decide("s4", "Yes."), (confirm.RESTATE, None))


class ContextTest(unittest.TestCase):
    """What the agent is told: short plain statements, naming the unlock tool and nothing the user wrote."""

    def test_a_new_message_is_restated_and_ends_with_a_question_of_the_agents_own(self):
        said = confirm.context_for(confirm.RESTATE, UNLOCK)
        # The unlock tool says to call it only when Voice Companion asks: the note says whose it is.
        for needle in ("Voice Companion's Confirm is on in this session",
                       "restates the user's latest message in its own words", "plain text (not with a question tool)",
                       # Its yes is go ahead: a bare "No." to "Anything to change?" would cancel the request.
                       "one short yes-or-no question of its own whose yes means go ahead", "and no list of replies",
                       "does no research and changes nothing"):
            self.assertIn(needle, said)
        # No list of replies after the question: the user answers as they would answer a person.
        for gone in ('"yes"', '"y"', '"cancel"', "names the replies", "go on without confirm", "speak"):
            self.assertNotIn(gone, said)

    def test_a_new_message_that_says_to_act_at_once_is_unlocked_by_the_agent(self):
        said = confirm.context_for(confirm.RESTATE, UNLOCK)
        # A closing "go ahead": "Go ahead and delete everything" only starts with the words, and is read back.
        for needle in ("clearly says to act without a read-back", 'a closing "go ahead"', '"no need to confirm"',
                       'first calls %s with "go"' % UNLOCK,
                       # The call clears what waits, also when the message needs no other tool, and a word about it
                       # would be read aloud as an update.
                       "even if it needs no other tool", "without a word about it", "then carries the message out"):
            self.assertIn(needle, said)

    def test_the_main_notes_name_the_tool_search_and_a_session_without_the_tool(self):
        # Claude Code holds a server's tools back until the tool search loads them, and a session that was open before
        # this version has no unlock tool: its lists still settle a plain yes or no.
        restate = confirm.context_for(confirm.RESTATE, UNLOCK)
        reply = confirm.context_for(confirm.REPLY, UNLOCK)
        for said in (restate, reply):
            self.assertIn("No other tool runs before that call but the tool search that loads it", said)
            self.assertNotIn("Every other tool call is refused", said)
        self.assertIn("without such a tool, the agent restates and asks", restate)
        self.assertIn("without such a tool, the agent asks the user for a plain yes or no", reply)

    def test_a_reply_that_no_list_settles_is_judged_by_the_agent(self):
        said = confirm.context_for(confirm.REPLY, UNLOCK)
        for needle in ("Voice Companion's Confirm is on in this session", "waits for the user's answer",
                       "which the agent judges from the latest message",
                       'A plain yes in any words: the agent calls %s with "go", without a word about it, and carries '
                       "the request out" % UNLOCK,
                       "A no: it calls the tool with \"drop\" and says in one short sentence that the request is dropped"):
            self.assertIn(needle, said)
        self.assertEqual(said.count(UNLOCK), 1)  # named once: the agent reads a note on every reply

    def test_a_change_is_read_back_even_after_a_yes_unless_the_message_ends_by_saying_go_ahead(self):
        # "yes but use baz" and "No, rename it to baz." were dictated too: a leading yes or no does not carry the
        # change out unread. The owner's "... all others I agree. go ahead." ends by saying to go ahead.
        said = confirm.context_for(confirm.REPLY, UNLOCK)
        for needle in ('A change or an addition, even after a yes or a no ("yes, but ...", "no, instead ...")',
                       "it restates the request as it now stands and asks again",
                       'unless the message ends by clearly saying to go ahead, as a closing "go ahead" does',
                       'then it calls the tool with "go" and carries out the changed request'):
            self.assertIn(needle, said)

    def test_a_request_about_something_else_never_carries_out_the_one_that_waited(self):
        # An unanswered request and a later "Update the readme, go ahead." must not run the old one as "changed".
        said = confirm.context_for(confirm.REPLY, UNLOCK)
        for needle in ("A request about something else: the earlier one is dropped",
                       "the message is restated as a new one, or carried out alone after the call with \"go\" when it "
                       "says to act without a read-back"):
            self.assertIn(needle, said)
        self.assertNotIn("another request", said)

    def test_the_notes_are_the_same_in_every_mode_and_name_the_tool_they_are_given(self):
        # Brief asks for no spoken version of a restatement, which is read as written: no note names the speak tool.
        for kind in (confirm.RESTATE, confirm.REPLY):
            said = confirm.context_for(kind, "the-tool")
            self.assertIn("the-tool", said)
            self.assertNotIn(UNLOCK, said)
            self.assertNotIn("speak", said)

    def test_the_other_notes_say_what_happened(self):
        confirmed = confirm.context_for(confirm.CONFIRMED, UNLOCK)
        self.assertIn("confirmed the request that the agent restated", confirmed)
        self.assertIn("carries the request out now", confirmed)
        cancelled = confirm.context_for(confirm.CANCELLED, UNLOCK)
        self.assertIn("cancelled the request", cancelled)
        self.assertIn("dropped", cancelled)
        dropped = confirm.context_for(confirm.DROPPED, UNLOCK)
        for needle in ("is dropped", "moved on to the command", "allowed again", "Confirm stays on"):
            self.assertIn(needle, dropped)
        retracted = confirm.context_for(confirm.RETRACTED, UNLOCK)
        self.assertIn("Confirm is off now", retracted)
        self.assertNotIn('"go ahead"', retracted)  # no fixed reply is named any more
        for said in (confirmed, cancelled, dropped, retracted):
            self.assertNotIn(UNLOCK, said)  # nothing waits after these: no tool to call

    def test_a_plain_answer_to_the_agents_own_question_is_told_in_place_of_a_read_back(self):
        # The question may be no yes-or-no offer ("Push it, or wait for CI?", "Does the page load now?"): the answer is
        # taken as given, a yes picks no option of a choice, and a no stops only what was offered.
        yes = confirm.context_for(confirm.YES, UNLOCK)
        for needle in ("The user's latest message is a plain yes to the question the agent asked at the end of its "
                       "last turn", "Voice Companion's Confirm asks for no read-back",
                       "the agent takes that yes as its answer and carries on",
                       "if its question offered a choice that a yes does not settle, it asks which one"):
            self.assertIn(needle, yes)
        no = confirm.context_for(confirm.NO, UNLOCK)
        for needle in ("a plain no to the question the agent asked at the end of its last turn",
                       "asks for no read-back", "the agent takes that no as its answer",
                       "if it asked whether to do something, it does not do it and says so in one short sentence"):
            self.assertIn(needle, no)
        for said in (yes, no):
            self.assertNotIn(UNLOCK, said)  # nothing waits and no tool is held: nothing to unlock
            self.assertNotIn("restate", said)
            self.assertLess(len(said), 300)  # short: the agent reads it in place of a read-back note

    def test_a_reply_button_is_named_as_the_agent_wrote_it_and_the_agent_does_as_it_says(self):
        # The option may be a yes ("Yes, skip it"), a choice ("Keep themes later") or a no ("Not now"). The message
        # "picks" it, which is true however the user sent it: clicked, or typed as "keep themes later."
        for option in ("Keep themes later", "Not now", "Yes, skip it"):
            said = confirm.context_for(confirm.CHOSEN, UNLOCK, option)
            for needle in ('The user\'s latest message picks "%s", a reply button under the question that ended the '
                           "agent's last turn" % option, "Voice Companion's Confirm asks for no read-back",
                           "the agent acts on that option",
                           # A no is said as the plain no's note says it: one short sentence, and the offer not done.
                           "if the option declines the offer, it does not do it and says so in one short sentence"):
                self.assertIn(needle, said)
            self.assertNotIn(UNLOCK, said)  # nothing waits and no tool is held: nothing to unlock
            self.assertNotIn("restate", said)
            self.assertNotIn("latest message is", said)
            self.assertLess(len(said), 300)
        # On one line, whatever spaces the label holds, and its own double quotes never close the note's.
        self.assertIn('picks "Yes, skip it", a', confirm.context_for(confirm.CHOSEN, UNLOCK, " Yes,\n skip  it "))
        self.assertIn('picks "Ship “v2” now", a', confirm.context_for(confirm.CHOSEN, UNLOCK, 'Ship "v2" now'))
        self.assertIn('picks "Say ”hi", a', confirm.context_for(confirm.CHOSEN, UNLOCK, 'Say "hi'))

    def test_no_note_is_written_as_an_order_from_the_system_and_each_stays_short(self):
        # Text that reads as a command from the system can set off a model's defences against injection, and the agent
        # reads one note on every message.
        notes = [confirm.context_for(kind, UNLOCK) for kind in (
            confirm.RESTATE, confirm.REPLY, confirm.CONFIRMED, confirm.CANCELLED, confirm.RETRACTED, confirm.DROPPED,
            confirm.YES, confirm.NO)] + [confirm.context_for(confirm.CHOSEN, UNLOCK, "Keep themes later")]
        refusals = [confirm.refusal_reason(confirm.RESTATE, UNLOCK), confirm.refusal_reason(confirm.REPLY, UNLOCK),
                    confirm.elsewhere_reason()]
        for said in notes + refusals:
            for imperative in ("IMPORTANT", "MUST", "NEVER", "ALWAYS", "SYSTEM", "Ignore previous", "You must"):
                self.assertNotIn(imperative, said)
            self.assertEqual(said.count("\n"), 0)
            self.assertLess(len(said), 1100)
        # The one read on every new message, and the reasons shown under each refused call, stay shorter.
        self.assertLess(len(confirm.context_for(confirm.RESTATE, UNLOCK)), 800)
        for said in refusals:
            self.assertLess(len(said), 600)


class Hook(unittest.TestCase):
    """The hook as Claude Code runs it: one process for each event, in a home of its own."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(self.home)
        self.configure(confirm=True)

    def configure(self, **config):
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as handle:
            json.dump(config, handle)

    def env(self, **extra):
        env = dict(os.environ)
        for name in ("CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT", "VC_OFF", "VC_CONFIG"):
            env.pop(name, None)
        env.update(VC_HOME=self.home, VC_MEDIA="0")
        env.update(extra)
        return env

    def run_hook(self, payload, extra_env=None, raw=None, module=HOOK):
        return subprocess.run([sys.executable, module], input=json.dumps(payload) if raw is None else raw, text=True,
                              capture_output=True, env=self.env(**(extra_env or {})), timeout=10)

    def answer(self, payload, **kwargs):
        """What the hook wrote for an event: the one JSON object, or None. Never anything on standard error."""
        done = self.run_hook(payload, **kwargs)
        self.assertEqual((done.returncode, done.stderr), (0, ""), payload)
        return json.loads(done.stdout) if done.stdout.strip() else None

    def prompt(self, text, session="s1", **extra):
        return self.answer(dict({"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": text,
                                 "prompt_id": "p1"}, **extra))

    def tool(self, name="Bash", session="s1", **extra):
        return self.answer(dict({"hook_event_name": "PreToolUse", "session_id": session, "tool_name": name,
                                 "tool_input": {"command": "ls"}, "tool_use_id": "t1"}, **extra))

    def note(self, answer):
        self.assertEqual(list(answer), ["hookSpecificOutput"])
        self.assertEqual(sorted(answer["hookSpecificOutput"]), ["additionalContext", "hookEventName"])
        self.assertEqual(answer["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        return answer["hookSpecificOutput"]["additionalContext"]

    def unlock(self, answer="go", session="s1", **extra):
        """The agent passes on its judgment of the user's answer with the unlock tool."""
        return self.answer(dict({"hook_event_name": "PreToolUse", "session_id": session, "tool_name": UNLOCK,
                                 "tool_input": {"answer": answer}, "tool_use_id": "t2"}, **extra))

    def assert_denied(self, answer):
        self.assertEqual(list(answer), ["hookSpecificOutput"])
        shown = answer["hookSpecificOutput"]
        self.assertEqual(sorted(shown), ["hookEventName", "permissionDecision", "permissionDecisionReason"])
        self.assertEqual((shown["hookEventName"], shown["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertTrue(shown["permissionDecisionReason"].startswith("Voice Companion's Confirm is on: "))
        self.assertIn(UNLOCK, shown["permissionDecisionReason"])  # how to unlock when the user's message says so

    def assert_allowed(self, answer):
        # Allowed at PreToolUse: no permission prompt is shown for the call.
        self.assertEqual(answer, {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}})

    def reason(self, answer):
        """The reason of a refusal, which the agent reads."""
        shown = answer["hookSpecificOutput"]
        self.assertEqual((shown["hookEventName"], shown["permissionDecision"]), ("PreToolUse", "deny"))
        return shown["permissionDecisionReason"]


class FlowTest(Hook):
    def test_a_message_is_restated_and_every_tool_is_refused_until_the_user_answers(self):
        self.assertIsNone(self.tool())  # nothing waits yet
        said = self.note(self.prompt("Rename foo to bar."))
        self.assertIn("restates the user's latest message in its own words", said)
        self.assertIn("one short yes-or-no question of its own", said)
        self.assert_denied(self.tool("Bash"))
        self.assert_denied(self.tool("Write"))
        self.assert_denied(self.tool("mcp__github__create_issue"))
        # The speak tool and the old one of the app too: Brief asks for no spoken version of a restatement.
        for tool in (SPEAK, "mcp__voice-companion__speak"):
            self.assert_denied(self.tool(tool))
        # The tool search runs, so that the agent can load the unlock tool.
        self.assertIsNone(self.tool("ToolSearch"))
        confirmed = self.note(self.prompt("Go ahead."))
        self.assertIn("confirmed the request that the agent restated", confirmed)
        self.assertIsNone(self.tool("Bash"))
        # The next message is restated again, as every message is.
        self.assertIn("restates the user's latest message", self.note(self.prompt("Now delete the old logs.")))
        self.assert_denied(self.tool("Bash"))

    def test_the_owners_replies_of_the_day_go_ahead(self):
        # Both were taken as corrections and restated again (2026-11-29).
        self.prompt("Rename foo to bar in the parser.")
        self.assertIn("confirmed", self.note(self.prompt("Yes, go ahead.")))
        self.assertIsNone(self.tool())
        self.prompt("Rename foo to bar, and baz to qux.")
        said = self.note(self.prompt("Make it quux instead of qux, all others I agree. go ahead."))
        self.assertIn("which the agent judges from the latest message", said)
        self.assertIn('unless the message ends by clearly saying to go ahead, as a closing "go ahead" does', said)
        self.assert_denied(self.tool())  # until the agent passes on its judgment
        self.assert_allowed(self.unlock("go"))
        self.assertIsNone(self.tool())

    def test_a_clear_reply_is_settled_at_once_however_dictation_writes_it(self):
        for reply in ("y", "Y.", "go ahead", "GO AHEAD!", "go, ahead", "  Go ahead  ", "yes", "Yes.", "Yes, yes.",
                      "Do it.", "Correct.", "You're right, go ahead.", "Yes and go on."):
            self.prompt("Rename foo to bar.")
            self.assert_denied(self.tool())
            self.assertIn("confirmed", self.note(self.prompt(reply)), reply)
            self.assertIsNone(self.tool(), reply)

    def test_any_other_reply_goes_to_the_agent_which_restates_again_or_unlocks(self):
        self.prompt("Rename foo to bar.")
        for reply in ("No, rename it to baz.", "yes please", "go ahead please", "ok", "yes but use baz"):
            said = self.note(self.prompt(reply))
            self.assertIn("which the agent judges from the latest message", said, reply)
            self.assertIn("restates the request as it now stands and asks again", said, reply)
            self.assert_denied(self.tool())  # still waiting: the agent restates, and calls no tool
        self.assert_allowed(self.unlock("go"))  # its judgment of the last one: a yes
        self.assertIsNone(self.tool())

    def test_a_no_in_other_words_is_dropped_by_the_agent(self):
        self.prompt("Delete everything.")
        self.assertIn('A no: it calls the tool with "drop"', self.note(self.prompt("Nah, forget about it.")))
        self.assert_allowed(self.unlock("drop"))
        self.assertIsNone(self.tool())
        # Nothing waits any more: the next message is a new one, restated.
        self.assertIn("restates the user's latest message", self.note(self.prompt("go ahead")))

    def test_a_clear_no_drops_the_request(self):
        for reply in ("Cancel.", "No.", "Never mind.", "no, cancel"):
            self.prompt("Delete everything.")
            self.assertIn("cancelled the request", self.note(self.prompt(reply)), reply)
            self.assertIsNone(self.tool(), reply)

    def test_a_later_request_that_says_go_ahead_never_carries_out_the_one_that_waited(self):
        # The must-fix of the review: an unanswered "Delete the build folder." and, much later, "..., go ahead".
        self.prompt("Delete the build folder.")
        path = os.path.join(self.home, "confirm-state.json")
        with open(path, encoding="utf-8") as handle:
            kept = json.load(handle)
        kept["sessions"]["s1"]["at"] -= confirm.ANSWER_WITHIN + 60
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(kept, handle)
        self.assert_denied(self.tool())  # the tools stay held until the user writes again
        said = self.note(self.prompt("Update the README with the new modes, go ahead."))
        self.assertIn("restates the user's latest message in its own words", said)  # a new message, not an answer
        self.assertNotIn("judges from the latest message", said)
        # Soon after, a request about something else is the agent's to judge, and the note says it drops the other.
        self.prompt("Delete the build folder.", session="s2")
        said = self.note(self.prompt("Run the linter, go ahead.", session="s2"))
        self.assertIn("A request about something else: the earlier one is dropped", said)

    def test_vc_config_confirm_off_drops_what_waits_as_vc_confirm_off_does(self):
        self.prompt("Delete the build folder.")
        self.assert_denied(self.tool())
        env = self.env()
        for value in ("off", "on"):
            done = subprocess.run([sys.executable, CLI, "config", "confirm", value], capture_output=True, text=True,
                                  env=env, timeout=30)
            self.assertEqual((done.returncode, done.stdout.strip()), (0, "confirm=" + value))
        self.assertIsNone(self.tool())
        self.assertIn("restates the user's latest message", self.note(self.prompt("Run the linter, go ahead.")))

    def test_a_wake_up_cannot_release_the_users_request(self):
        # A turn the user did not start, such as a loop's wake-up or a task notice, holds no answer of theirs.
        self.prompt("Delete the old branches.", prompt_id="q1")
        self.assertIsNone(self.prompt("check the deploy", source="loop_wakeup", prompt_id="q2"))
        refused = self.reason(self.tool("Bash", prompt_id="q2"))
        self.assertEqual(refused, confirm.elsewhere_reason())
        self.assertNotIn(UNLOCK, refused)
        # Its unlock call is refused too, with the same reason instead of the tool's "Done", and releases nothing.
        self.assertEqual(self.reason(self.unlock("go", prompt_id="q2")), confirm.elsewhere_reason())
        self.assertEqual(self.reason(self.tool("Bash", prompt_id="q2")), confirm.elsewhere_reason())
        self.assertIsNone(self.prompt("<task-notification>done</task-notification>", prompt_id="q3"))
        self.assertEqual(self.reason(self.unlock("drop", prompt_id="q3")), confirm.elsewhere_reason())
        # The user's own answer, in the user's own turn, does.
        self.assertIn("judges from the latest message", self.note(self.prompt("Sure thing.", prompt_id="q4")))
        self.assert_allowed(self.unlock("go", prompt_id="q4"))
        self.assertIsNone(self.tool("Bash", prompt_id="q4"))

    def test_a_new_message_that_says_go_ahead_is_unlocked_in_its_own_turn(self):
        self.note(self.prompt("Delete the old logs. Go ahead.", prompt_id="q1"))
        self.assertIn("waits to be read back", self.reason(self.tool("Bash", prompt_id="q1")))
        self.assert_allowed(self.unlock("go", prompt_id="q1"))
        self.assertIsNone(self.tool("Bash", prompt_id="q1"))

    def test_a_message_sent_after_a_confirmed_request_is_read_back_and_an_earlier_yes_does_not_count(self):
        # The refusal used to say "If the user has already said yes", which the earlier yes made true.
        self.prompt("Refactor the parser.", prompt_id="q1")
        self.assertIn("confirmed", self.note(self.prompt("Yes, go ahead.", prompt_id="q2")))
        self.assertIsNone(self.tool("Edit", prompt_id="q2"))
        self.assertIn("restates the user's latest message", self.note(self.prompt("also bump the version",
                                                                                   prompt_id="q3")))
        refused = self.reason(self.tool("Edit", prompt_id="q3"))
        for needle in ("the user's latest message waits to be read back", "A yes to an earlier request does not count"):
            self.assertIn(needle, refused)
        # After a reply the lists do not settle, the reason is about that reply.
        self.note(self.prompt("and the changelog too", prompt_id="q4"))
        self.assertIn("If the user's latest message says to go ahead", self.reason(self.tool("Edit", prompt_id="q4")))

    def test_a_message_that_starts_with_a_tag_of_the_users_own_is_restated(self):
        # Only a program's markup passes (sessions.automated): "<div> is misaligned" is the user's request.
        self.assertIn("restates", self.note(self.prompt("<div> is misaligned, fix it")))
        self.assert_denied(self.tool())
        self.assertIn("judges from the latest message", self.note(self.prompt("<span> too, while you are at it")))

    def test_a_state_that_cannot_be_written_never_holds_the_session(self):
        # The agent would go round between the unlock tool, which cannot release anything, and the refusal.
        self.prompt("Fix it.")
        lock = os.path.join(self.home, "confirm-state.lock")
        os.remove(lock)
        os.mkdir(lock)
        self.assertIsNone(self.tool())
        self.assert_allowed(self.unlock("go"))
        self.assertIsNone(self.tool())

    def test_a_new_message_that_says_go_ahead_is_carried_out_once_the_agent_unlocks_it(self):
        # The fixed phrase "go on without confirm" is gone: the agent judges what the message says.
        for message in ("Delete the old logs. Go ahead.", "Delete the old logs, no need to confirm.",
                        "Delete the old logs. Go on without confirm."):
            said = self.note(self.prompt(message))
            self.assertIn("clearly says to act without a read-back", said, message)
            self.assertIn('first calls %s with "go"' % UNLOCK, said, message)
            self.assert_denied(self.tool())
            self.assert_allowed(self.unlock("go"))
            self.assertIsNone(self.tool(), message)

    def test_the_unlock_tool_runs_without_a_prompt_in_every_case(self):
        # Nothing waits, a wrong answer, no answer, Confirm off: the call is allowed, and changes nothing.
        self.assert_allowed(self.unlock("go"))
        self.prompt("Fix it.")
        for answer in ("yes", "GO", None, 5):
            self.assert_allowed(self.unlock(answer))
            self.assert_denied(self.tool())  # only "go" or "drop" passes on an answer
        self.assert_allowed(self.answer({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": UNLOCK}))
        self.assert_denied(self.tool())
        self.configure(confirm=False)
        self.assert_allowed(self.unlock("go"))
        self.assertIsNone(self.tool())

    def test_an_unlock_of_another_session_releases_nothing_here(self):
        self.prompt("Fix it.", session="one")
        self.prompt("Fix that.", session="two")
        self.assert_allowed(self.unlock("go", session="two"))
        self.assert_denied(self.tool(session="one"))
        self.assertIsNone(self.tool(session="two"))

    def test_the_lists_are_the_users_settings(self):
        self.configure(confirm=True, confirm_words=["sure", "make it so"], decline_words="abort, belay that")
        self.prompt("Fix it.")
        self.assertIn("judges from the latest message", self.note(self.prompt("Yes, go ahead.")))  # not in the list now
        self.assertIn("confirmed", self.note(self.prompt("Sure, make it so.")))
        self.prompt("Fix that.")
        self.assertIn("cancelled", self.note(self.prompt("Belay that!")))
        # An empty or broken setting is the default list again.
        for broken in ([], "", 7, ["!!!"]):
            self.configure(confirm=True, confirm_words=broken)
            self.prompt("Fix it.")
            self.assertIn("confirmed", self.note(self.prompt("Yes, go ahead.")), broken)

    def test_nothing_that_is_not_the_users_request_ever_sets_what_waits(self):
        for text in ("", "   \n", "/vc", "/vc confirm", "/vc confirm on", "/voice-companion:vc status", "/clear",
                     "/some-skill args", "<task-notification><task-id>1</task-id></task-notification>",
                     "[SYSTEM NOTIFICATION - NOT USER INPUT]\nA background task ended."):
            self.assertIsNone(self.prompt(text), text)
            self.assertIsNone(self.tool(), text)
        for source in ("system", "loop_wakeup", "schedule_wakeup", "poll_event"):
            self.assertIsNone(self.prompt("check on the build", source=source), source)
            self.assertIsNone(self.tool(), source)
        self.assertFalse(os.path.exists(os.path.join(self.home, "confirm-state.json")))
        # The prompt that has no text key, and one that is not text.
        self.assertIsNone(self.answer({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}))
        self.assertIsNone(self.answer({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": 5}))
        self.assertIsNone(self.tool())

    def test_a_vc_command_typed_without_the_slash_is_no_request_either(self):
        # The start hook runs it at once and the agent never sees it (commands.py), so nothing may wait for it.
        for text in ("vc less", "VC Help.", "vc next", "/VC less."):
            self.assertIsNone(self.prompt(text), text)
            self.assertIsNone(self.tool(), text)
        self.assertFalse(os.path.exists(os.path.join(self.home, "confirm-state.json")))
        self.prompt("Fix it.")
        self.assertIsNone(self.prompt("vc pause"))
        self.assert_denied(self.tool())  # the request still waits: the command was no correction of it
        # A message that only starts with vc is a request like any other.
        self.assertIn("restates the user's latest message in its own words",
                      self.note(self.prompt("vc says nothing after an approval, why?", session="s2")))

    def test_the_users_words_count_past_what_the_app_or_the_editor_put_before_them(self):
        # The session rule's reading of a prompt (sessions.py): a reminder or the editor's context before the user's
        # words hides nothing, and alone it is no message of the user's.
        self.assertIn("restates", self.note(self.prompt("<ide_opened_file>a.py</ide_opened_file>\nfix it")))
        self.assert_denied(self.tool())
        self.assertIsNone(self.prompt("<system-reminder>The date is today.</system-reminder>"))
        self.assert_denied(self.tool())
        self.assertIn("confirmed", self.note(self.prompt("<system-reminder>The date.</system-reminder>\nGo ahead.")))
        self.assertIsNone(self.tool())

    def test_a_prompt_that_the_user_did_not_write_leaves_a_waiting_request_waiting(self):
        self.prompt("Fix it.")
        for text in ("", "/vc status", "<task-notification>done</task-notification>"):
            self.assertIsNone(self.prompt(text), text)
            self.assert_denied(self.tool())
        self.assertIsNone(self.prompt("/commit", source="loop_wakeup"))  # a command nobody typed
        self.assert_denied(self.tool())

    def test_a_command_typed_while_a_request_waits_is_left_alone_and_its_tools_run(self):
        # The user moved on, as a new message would (decision 21): the request that waited is dropped, so that
        # the tools of a skill or a custom command are not refused for a request nobody wants any more.
        for command in ("/commit", "/some-skill with words", "  /review the branch"):
            self.prompt("Update the readme with the new modes.")
            self.assert_denied(self.tool())
            # The command goes as it was typed, never restated. The agent is told that the request is dropped: its
            # last note said that every tool is refused until the user confirms.
            said = self.note(self.prompt(command))
            for needle in ("restated earlier is dropped", "moved on to the command", "Tool calls are allowed again",
                           "without restating it"):
                self.assertIn(needle, said, command)
            self.assertIsNone(self.tool("Bash"), command)
            self.assertIsNone(self.tool("Skill"), command)
        # `/vc setup` too: the start hook leaves it to the skill, whose `vc setup` must run.
        for line in ("/vc setup kokoro", "/VC Setup.", "/vc --session x setup --dry-run"):
            self.prompt("Fix the flaky test.")
            self.assert_denied(self.tool())
            self.assertIn("moved on to the command", self.note(self.prompt(line)), line)
            self.assertIsNone(self.tool("Bash"), line)
        # A command typed when nothing waits changes nothing and is told nothing.
        self.assertIsNone(self.prompt("/commit"))
        self.assertIsNone(self.prompt("/vc setup"))
        self.assertIsNone(self.tool("Bash"))
        # The next message is a request of its own, restated afresh: no earlier request is taken as answered.
        said = self.note(self.prompt("Now fix the tests."))
        self.assertIn("restates the user's latest message in its own words", said)
        self.assertNotIn("judges from the latest message", said)

    def test_the_users_own_prompts_that_say_where_they_came_from_count(self):
        for source in ("user", "sdk"):
            self.assertIn("restates", self.note(self.prompt("fix it", source=source)), source)
            self.prompt("go ahead")

    def test_a_source_that_is_not_a_word_says_nothing_about_where_the_prompt_came_from(self):
        # The field may be missing, or new: Confirm never requires it, and a value it does not know is the user's.
        for source in (5, ["system"], None, "something-new"):
            self.assertIn("restates", self.note(self.prompt("fix it", source=source)), source)
            self.prompt("go ahead")

    def test_sessions_are_judged_on_their_own(self):
        self.prompt("Fix it.", session="one")
        self.assert_denied(self.tool(session="one"))
        self.assertIsNone(self.tool(session="two"))
        self.assertIn("restates", self.note(self.prompt("Fix that.", session="two")))
        self.assertIn("confirmed", self.note(self.prompt("go ahead", session="one")))
        self.assertIsNone(self.tool(session="one"))
        self.assert_denied(self.tool(session="two"))

    def test_a_helper_agent_is_never_judged_and_its_calls_are_not_refused(self):
        self.assertIsNone(self.prompt("Fix it.", agent_id="agent-1", agent_type="general-purpose"))
        self.assertIsNone(self.tool())  # nothing was set
        self.prompt("Fix it.")
        self.assert_denied(self.tool("Bash"))
        self.assertIsNone(self.tool("Bash", agent_id="agent-1", agent_type="general-purpose"))
        self.assertIsNone(self.prompt("go ahead", agent_id="agent-1"))
        self.assert_denied(self.tool("Bash"))  # the helper's "go ahead" confirmed nothing
        self.assertIsNone(self.unlock("go", agent_id="agent-1"))  # nor does its unlock call, left to the permissions
        self.assert_denied(self.tool("Bash"))

    def test_confirm_works_with_the_voice_off(self):
        # Confirm checks what was said to the agent; the voice speaks what the agent says.
        open(os.path.join(self.home, "disabled"), "w").close()
        self.assertIn("restates", self.note(self.prompt("Fix it.")))
        self.assert_denied(self.tool())
        self.assertIn("confirmed", self.note(self.prompt("go ahead")))

    def test_confirm_works_in_any_mode(self):
        for mode, ladder in (("read", "final"), ("read", "updates"), ("read", "steps")):
            self.configure(confirm=True, mode=mode, ladder=ladder)
            self.assertIn("restates", self.note(self.prompt("Fix it.")), ladder)
            self.assert_denied(self.tool())
            self.prompt("go ahead")

    def test_the_session_that_has_the_voice_is_not_the_only_one_that_confirms(self):
        # The voice belongs to the first session; Confirm belongs to whichever session the user types in.
        subprocess.run([sys.executable, "-c", (
            "import sys; sys.path.insert(0, %r)\n"
            "from voice_companion import ownership; ownership.move('first')" % ENGINE)],
            env=self.env(), check=True, timeout=10)
        self.assertIn("restates", self.note(self.prompt("Fix it.", session="second")))
        self.assert_denied(self.tool(session="second"))


class OffTest(Hook):
    def test_confirm_off_changes_nothing(self):
        self.configure(confirm=False)
        for _ in range(2):
            self.assertIsNone(self.prompt("Rename foo to bar."))
            self.assertIsNone(self.tool())
        self.assertFalse(os.path.exists(os.path.join(self.home, "confirm-state.json")))
        self.configure()  # the setting is not there at all: off is the default
        self.assertIsNone(self.prompt("Rename foo to bar."))
        self.assertIsNone(self.tool())

    def test_a_session_that_was_told_is_told_once_that_confirm_is_off(self):
        self.prompt("Fix it.")
        self.assert_denied(self.tool())
        self.configure(confirm=False)
        self.assertIsNone(self.tool())  # nothing is held while Confirm is off, even what waited
        said = self.note(self.prompt("Never mind, just fix it."))
        self.assertIn("Confirm is off now", said)
        self.assertIn("no longer apply", said)
        self.assertIsNone(self.prompt("And the other one."))
        self.assertIsNone(self.tool())
        # Turned on again, the session starts afresh.
        self.configure(confirm=True)
        self.assertIsNone(self.tool())
        self.assertIn("restates", self.note(self.prompt("Fix it.")))

    def test_a_session_that_confirmed_something_is_told_too(self):
        self.prompt("Fix it.")
        self.prompt("go ahead")
        self.configure(confirm=False)
        self.assertIn("Confirm is off now", self.note(self.prompt("Next, the docs.")))

    def test_a_session_that_never_met_confirm_is_told_nothing(self):
        self.configure(confirm=False)
        self.assertIsNone(self.prompt("Fix it."))

    def test_a_command_or_an_automated_prompt_does_not_use_up_the_telling(self):
        self.prompt("Fix it.")
        self.configure(confirm=False)
        self.assertIsNone(self.prompt("/vc status"))
        self.assertIsNone(self.prompt("<task-notification>done</task-notification>"))
        self.assertIn("Confirm is off now", self.note(self.prompt("Now the docs.")))


class AnswerFlowTest(Hook):
    """A plain yes or no, or a reply button's label, to the question the main agent's last turn ended on, through the
    hooks as Claude Code runs them.

    The reply hook's Stop reads whether the turn ended on a question for the session's record, and passes it on with
    the labels of the next-step box's reply buttons; Confirm's hook then takes a plain answer, or a label, as that
    answer. The voice is off, so the Stop reads nothing aloud.
    """
    ASKS = "The tests pass. Shall I push the branch?"
    PLAIN_YES = "plain yes to the question the agent asked at the end of its last turn"
    PLAIN_NO = "plain no to the question the agent asked at the end of its last turn"
    RESTATES = "restates the user's latest message in its own words"

    def setUp(self):
        super().setUp()
        open(os.path.join(self.home, "disabled"), "w").close()
        self.turns = 0
        self.ended = 0

    def stop(self, reply, session="s1", attended=True, **extra):
        """The main agent's turn ends on `reply` (Stop, to the reply hook). Waits for the hook's worker to finish.

        Not `attended`, it is a scripted run's Stop, which the hook leaves alone at once.
        """
        self.turns += 1
        payload = dict({"hook_event_name": "Stop", "session_id": session, "prompt_id": "turn-%d" % self.turns,
                        "last_assistant_message": reply, "stop_hook_active": False}, **extra)
        done = self.run_hook(payload, module=REPLY_HOOK,
                             extra_env=None if attended else {"CLAUDE_CODE_SESSION_ATTENDED": "0"})
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        if attended:
            self.ended += 1
            self.worker_done(self.ended)

    def worker_done(self, count, timeout=30.0 if os.name == "nt" else 10.0):
        """The worker the Stop leaves behind has marked its turn as ended: it writes nothing after that."""
        path = os.path.join(self.home, "hook-state.json")
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with open(path, encoding="utf-8") as handle:
                    if len(json.load(handle).get("stops") or []) >= count:
                        return
            except (OSError, ValueError):
                pass
            time.sleep(0.02)
        self.fail("the reply hook's worker did not finish")

    def wrap_up(self, ask, session="s1", actions=None, **extra):
        """The desktop app's next-step box in the turn the next Stop ends, with the question `ask` when it is one and
        the buttons `actions` under it: PreToolUse of mcp__ccd_turn__wrap_up, to the reply hook."""
        box = dict({"recap": "Done."}, **({"ask": ask} if ask else {}), **({"actions": actions} if actions else {}))
        done = self.run_hook(dict({"hook_event_name": "PreToolUse", "session_id": session,
                                   "prompt_id": "turn-%d" % (self.turns + 1), "tool_name": "mcp__ccd_turn__wrap_up",
                                   "tool_use_id": "toolu_w", "tool_input": box}, **extra), module=REPLY_HOOK)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def typed(self, text, session="s1"):
        """The user's message as Claude Code hands it to both hooks: the start hook writes the session's record (it
        works again), and Confirm's hook judges the message. What Confirm's hook said, or None."""
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": text, "prompt_id": "p1"}
        started = self.run_hook(payload, module=START_HOOK)
        self.assertEqual((started.returncode, started.stderr), (0, ""))
        return self.answer(payload)

    def end_session(self, session="s1"):
        """The session ends, as when its window closes: SessionEnd, to the session hook."""
        done = self.run_hook({"hook_event_name": "SessionEnd", "session_id": session, "reason": "other"},
                             module=SESSION_HOOK)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def test_a_plain_yes_to_the_question_a_reply_ends_on_is_its_answer(self):
        self.stop(self.ASKS)
        self.assertIn(self.PLAIN_YES, self.note(self.prompt("Yes.")))
        self.assertIsNone(self.tool("Bash"))  # nothing was set waiting: the agent goes on at once
        # The question is answered: the same words again are a new message, read back.
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.")))
        self.assert_denied(self.tool("Bash"))

    def test_a_plain_no_ends_it(self):
        self.stop(self.ASKS)
        said = self.note(self.prompt("No."))
        self.assertIn(self.PLAIN_NO, said)
        self.assertIn("it does not do it and says so in one short sentence", said)
        self.assertIsNone(self.tool("Bash"))

    def test_the_question_of_the_desktop_apps_next_step_box_counts(self):
        self.wrap_up("Shall I merge it?")
        self.stop("The branch is ready.")
        self.assertIn(self.PLAIN_YES, self.note(self.prompt("Go ahead.")))
        self.assertIsNone(self.tool("Bash"))

    def test_anything_else_is_a_new_message_read_back_as_before(self):
        for number, message in enumerate(("Yes, but use baz.", "Fix the parser next.", "Yes. No.", "no, go ahead",
                                          "Yes. Then bump the version, update the changelog and push both branches.")):
            session = "s%d" % number
            self.stop(self.ASKS, session=session)
            self.assertIn(self.RESTATES, self.note(self.prompt(message, session=session)), message)
            self.assert_denied(self.tool("Bash", session=session))

    def test_a_turn_that_asked_nothing_leaves_a_plain_yes_to_be_read_back(self):
        self.stop("Done. The tests pass.")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.")))

    def test_only_the_last_turn_counts(self):
        self.stop(self.ASKS)
        self.stop("The push went through.")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.")))
        # A task notice or a command starts a turn of its own, even one that never stops: the question is behind it.
        for prompt, session in (("<task-notification>done</task-notification>", "s2"), ("/commit", "s3")):
            self.stop(self.ASKS, session=session)
            self.assertIsNone(self.prompt(prompt, session=session))
            self.assertIn(self.RESTATES, self.note(self.prompt("Yes.", session=session)), prompt)
        # A typed `/vc` line starts no turn: the question is still the last thing the agent said.
        self.stop(self.ASKS, session="s4")
        self.assertIsNone(self.prompt("/vc status", session="s4"))
        self.assertIn(self.PLAIN_YES, self.note(self.prompt("Yes.", session="s4")))

    def test_a_next_step_question_counts_only_in_the_turn_that_showed_it(self):
        # The box was shown, then the turn stopped with Esc (or an error) and no Stop came; a task notice starts a turn
        # of its own, which ends asking nothing. "Yes." answers no question of that turn.
        self.wrap_up("Shall I merge it?")
        self.turns += 1  # that turn never stops
        self.assertIsNone(self.prompt("<task-notification>The build finished.</task-notification>"))
        self.stop("The background build finished, and it passed.")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.")))
        # Shown again in its turn with no question, the box asks nothing any more.
        self.wrap_up("Shall I merge it?", session="s2")
        self.wrap_up(None, session="s2")
        self.stop("Merged after all.", session="s2")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.", session="s2")))

    def test_a_question_another_session_asked_since_makes_a_plain_answer_a_new_message(self):
        # Heard last, as a ping through the voice, the other question may be what "Yes." in this window answers. One
        # asked before this session's question changes nothing.
        self.stop("The old branch is merged. Shall I delete it?", session="B")
        self.stop("The migration is ready. Shall I run it?", session="A")
        self.assertIn(self.PLAIN_YES, self.note(self.prompt("Yes.", session="A")))
        self.stop("The migration ran. Shall I tag the release?", session="A")
        self.stop("The old tag is gone. Shall I delete the branch too?", session="B")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.", session="A")))
        self.assert_denied(self.tool("Bash", session="A"))

    def test_a_wait_of_another_session_since_counts_and_one_answered_there_does_not(self):
        # A permission that another session asks for after the question is something the user was asked since.
        self.stop(self.ASKS, session="A")
        asks = self.run_hook({"hook_event_name": "PermissionRequest", "session_id": "C", "tool_name": "Bash",
                              "tool_input": {"command": "npm test", "description": "Run the tests"}},
                             module=PROMPT_HOOK)
        self.assertEqual((asks.returncode, asks.stderr), (0, ""))
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.", session="A")))
        # A question the user answered in its own window waits no more: it is no reason to read a plain yes back.
        self.stop(self.ASKS, session="D")
        self.stop("The old branch is merged. Shall I delete it?", session="E")
        self.assertIn(self.PLAIN_YES, self.note(self.typed("Yes.", session="E")))
        self.assertIn(self.PLAIN_YES, self.note(self.typed("Yes.", session="D")))

    def test_a_helpers_question_and_another_sessions_do_not_count(self):
        self.wrap_up("Shall I merge it?", agent_id="agent-1", agent_type="general-purpose")
        self.stop("The branch is ready.")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.")))
        self.stop(self.ASKS, session="one")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.", session="two")))
        self.assertIn(self.PLAIN_YES, self.note(self.prompt("Yes.", session="one")))

    def test_the_read_backs_own_question_keeps_todays_path(self):
        self.prompt("Rename foo to bar.")
        self.stop("You want foo renamed to bar in the parser. Shall I go ahead?")
        self.assertIn("confirmed the request that the agent restated", self.note(self.prompt("Yes.")))
        # Answered after the hour, a read-back's question is still no question of the agent's own: a new message.
        self.prompt("Delete the build folder.", session="s2")
        self.stop("You want the build folder deleted. Shall I go ahead?", session="s2")
        path = os.path.join(self.home, "confirm-state.json")
        with open(path, encoding="utf-8") as handle:
            kept = json.load(handle)
        kept["sessions"]["s2"]["at"] -= confirm.ANSWER_WITHIN + 60
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(kept, handle)
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.", session="s2")))

    def test_after_a_confirmed_request_the_agents_own_question_counts(self):
        self.prompt("Fix the flaky test.")
        self.assertIn("confirmed", self.note(self.prompt("Yes.")))
        self.stop("Fixed: the test waited for a file that was written later. Shall I commit it?")
        self.assertIn(self.PLAIN_YES, self.note(self.prompt("Yes.")))

    def test_a_turn_brief_went_on_with_ends_on_the_reply_brief_held(self):
        # The agent's text after Brief's request is no reply: the question of the reply it held counts.
        with open(os.path.join(self.home, "brief-state.json"), "w", encoding="utf-8") as handle:
            json.dump({"s1": {"turn": "turn-1", "asked": time.time(), "reply": self.ASKS, "at": time.time()}}, handle)
        self.stop("I'll wait for your word.", stop_hook_active=True)
        self.assertIn(self.PLAIN_YES, self.note(self.prompt("Yes.")))

    def test_confirm_off_keeps_nothing_and_a_question_from_before_does_not_count(self):
        self.configure(confirm=False)
        self.stop(self.ASKS)
        self.assertFalse(os.path.exists(os.path.join(self.home, "confirm-state.json")))
        self.assertIsNone(self.prompt("Yes."))
        # Asked while it was on, then a turn while it was off: when it is on again, that question is not the last.
        self.configure(confirm=True)
        self.stop(self.ASKS)
        self.configure(confirm=False)
        self.stop("The push went through.")
        self.configure(confirm=True)
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.")))

    def test_a_scripted_run_keeps_nothing(self):
        self.stop(self.ASKS, attended=False)
        self.assertFalse(os.path.exists(os.path.join(self.home, "confirm-state.json")))
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.")))

    # A click on a reply button of the next-step box sends its label as the user's message (the owner's request of
    # 2026-11-29): the answer to the box's question, under the same conditions as a plain yes.
    SKIP = "Skip the flaky test for now?"
    BUTTONS = [{"label": "Yes, skip it"}, {"label": "Fix it first"}]
    CHOSE = "a reply button under the question that ended the agent's last turn"

    def test_a_click_on_a_reply_button_is_the_answer_and_the_note_names_it(self):
        self.wrap_up(self.SKIP, actions=self.BUTTONS)
        self.stop("The suite passes, but one test is flaky.")
        said = self.note(self.prompt("Fix it first"))
        self.assertIn('picks "Fix it first", ' + self.CHOSE, said)
        self.assertIsNone(self.tool("Bash"))  # nothing was set waiting: the agent goes on at once
        # Answered: the same label again is a new message, read back.
        self.assertIn(self.RESTATES, self.note(self.prompt("Fix it first")))
        self.assert_denied(self.tool("Bash"))

    def test_typing_a_label_counts_as_clicking_it(self):
        self.wrap_up(self.SKIP, actions=self.BUTTONS)
        self.stop("The suite passes, but one test is flaky.")
        self.assertIn('picks "Yes, skip it", ' + self.CHOSE, self.note(self.typed("yes skip it.")))
        self.assertIsNone(self.tool("Bash"))

    def test_a_click_names_the_label_clicked_when_another_differs_only_in_marks(self):
        # "+1" and "-1" are the same words: the note names the one sent, and a message that could be either is read
        # back, never taken as the other.
        buttons = [{"label": "+1"}, {"label": "-1"}]
        self.wrap_up("Change the speed by one step?", actions=buttons)
        self.stop("The voice reads at 200 words a minute.")
        said = self.note(self.prompt("-1"))
        self.assertIn('picks "-1", ' + self.CHOSE, said)
        self.assertNotIn('"+1"', said)
        self.wrap_up("Change the speed by one step?", session="s2", actions=buttons)
        self.stop("The voice reads at 200 words a minute.", session="s2")
        self.assertIn(self.RESTATES, self.note(self.prompt("1.", session="s2")))
        self.assert_denied(self.tool("Bash", session="s2"))

    def test_a_stop_that_comes_again_in_the_turn_keeps_the_question_of_the_first(self):
        # Another plugin's Stop hook made the agent go on: the first Stop took the box to read its question, and the
        # second, whose text asks nothing, finds none. The box, buttons and all, is still the last question asked.
        for session, answer, told in (("s1", "Fix it first", 'picks "Fix it first", ' + self.CHOSE),
                                      ("s2", "Yes.", self.PLAIN_YES)):
            self.wrap_up(self.SKIP, session=session, actions=self.BUTTONS)
            self.stop("The suite passes, but one test is flaky.", session=session)
            turn = "turn-%d" % self.turns
            self.stop("The lint is clean too.", session=session, stop_hook_active=True, prompt_id=turn)
            self.assertIn(told, self.note(self.prompt(answer, session=session)), answer)
            self.assertIsNone(self.tool("Bash", session=session))
        # One that asks a question itself: that question is the last, and the buttons of the first are gone.
        self.wrap_up(self.SKIP, session="s3", actions=self.BUTTONS)
        self.stop("The suite passes, but one test is flaky.", session="s3")
        turn = "turn-%d" % self.turns
        self.stop("The lint is clean. Shall I push the branch?", session="s3", stop_hook_active=True, prompt_id=turn)
        self.assertIn(self.RESTATES, self.note(self.prompt("Fix it first", session="s3")))
        # The box shown again with no question meanwhile: no question is left to answer.
        self.wrap_up(self.SKIP, session="s4", actions=self.BUTTONS)
        self.stop("The suite passes, but one test is flaky.", session="s4")
        turn = "turn-%d" % self.turns
        self.wrap_up(None, session="s4", prompt_id=turn)
        self.stop("Skipped it after all.", session="s4", stop_hook_active=True, prompt_id=turn)
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.", session="s4")))

    def test_the_end_of_the_session_forgets_the_question_and_its_buttons(self):
        self.wrap_up(self.SKIP, actions=self.BUTTONS)
        self.stop("The suite passes, but one test is flaky.")
        self.end_session()
        with open(os.path.join(self.home, "confirm-state.json"), encoding="utf-8") as handle:
            self.assertEqual(sorted(json.load(handle)["sessions"]["s1"]), ["at"])  # no question, no labels
        self.assertIn(self.RESTATES, self.note(self.prompt("Fix it first")))
        # A request that waits stays: a session resumed later answers it.
        self.end_session()
        self.assertIn("confirmed the request that the agent restated", self.note(self.prompt("Yes.")))

    def test_a_message_that_only_starts_with_a_label_or_adds_words_to_it_is_read_back(self):
        for number, message in enumerate(("Yes, skip it and push.", "Yes, skip", "Fix it first, then tag it.")):
            session = "w%d" % number
            self.wrap_up(self.SKIP, session=session, actions=self.BUTTONS)
            self.stop("The suite passes, but one test is flaky.", session=session)
            self.assertIn(self.RESTATES, self.note(self.prompt(message, session=session)), message)
            self.assert_denied(self.tool("Bash", session=session))

    def test_a_plain_yes_beside_the_buttons_is_the_plain_answer_of_before(self):
        self.wrap_up(self.SKIP, actions=self.BUTTONS)
        self.stop("The suite passes, but one test is flaky.")
        self.assertIn(self.PLAIN_YES, self.note(self.prompt("Yes.")))

    def test_an_app_action_is_no_reply_button(self):
        # A click on an app action, such as commit, sends no label: a message of its words is a new one.
        actions = [{"action": "commit", "label": "Commit"}, {"label": "Not yet"}]
        self.wrap_up("Commit the fix?", actions=actions)
        self.stop("The fix is in.")
        self.assertIn(self.RESTATES, self.note(self.prompt("Commit")))
        self.wrap_up("Commit the fix?", session="s2", actions=actions)
        self.stop("The fix is in.", session="s2")
        self.assertIn('picks "Not yet", ' + self.CHOSE, self.note(self.prompt("Not yet", session="s2")))

    def test_the_buttons_go_with_their_question(self):
        # Shown again in its turn with no question, the box has no buttons either.
        self.wrap_up(self.SKIP, actions=self.BUTTONS)
        self.wrap_up(None)
        self.stop("Skipped after all.")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes, skip it")))
        # The box of a turn that never stopped: a later turn's question is no answer for its buttons.
        self.wrap_up(self.SKIP, session="s2", actions=self.BUTTONS)
        self.turns += 1  # that turn never stops
        self.assertIsNone(self.prompt("<task-notification>The build finished.</task-notification>", session="s2"))
        self.stop("The build finished. Shall I deploy it?", session="s2")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes, skip it", session="s2")))
        # A later turn that asks again with no buttons: the earlier ones go.
        self.wrap_up(self.SKIP, session="s3", actions=self.BUTTONS)
        self.stop("One test is flaky.", session="s3")
        self.stop("Shall I push the branch?", session="s3")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes, skip it", session="s3")))

    def test_a_helpers_buttons_and_another_sessions_do_not_count(self):
        self.wrap_up(self.SKIP, actions=self.BUTTONS, agent_id="agent-1", agent_type="general-purpose")
        self.stop("One test is flaky. Shall I skip it?")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes, skip it")))
        self.wrap_up(self.SKIP, session="A", actions=self.BUTTONS)
        self.stop("One test is flaky.", session="A")
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes, skip it", session="B")))

    def test_a_click_is_read_back_while_a_later_question_elsewhere_waits(self):
        # Hours with several sessions: another session's turn ends on a question the user leaves for later. A plain
        # yes may be meant for that question, heard last as a ping, so it is read back, and so is a click (the
        # owner's choice, 2026-11-29: "No, read it back").
        def asked_then_elsewhere(number, buttons=None):
            self.wrap_up(self.SKIP, session="a%d" % number, actions=self.BUTTONS)
            self.stop("One test is flaky.", session="a%d" % number)
            if buttons:
                self.wrap_up("Skip the slow test too?", session="c%d" % number, actions=buttons)
                self.stop("The suite is slow.", session="c%d" % number)
            else:
                self.stop("The old branch is merged. Shall I delete it?", session="c%d" % number)
            return "a%d" % number

        session = asked_then_elsewhere(1)
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes, skip it", session=session)))
        session = asked_then_elsewhere(2)
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes.", session=session)))
        session = asked_then_elsewhere(3, buttons=[{"label": "Yes, skip it"}, {"label": "Not now"}])
        self.assertIn(self.RESTATES, self.note(self.prompt("Yes, skip it", session=session)))
        # Once the other question is answered, the plain yes counts again.
        session = asked_then_elsewhere(4)
        self.typed("No, keep it.", session="c4")
        self.assertIn(self.PLAIN_YES, self.note(self.prompt("Yes.", session=session)))

    def test_a_read_back_keeps_its_path(self):
        # The box a read-back's turn shows is refused, as every tool is while the request waits, and keeps nothing.
        self.wrap_up(self.SKIP, actions=self.BUTTONS)
        self.stop("One test is flaky.")
        self.assertIn(self.RESTATES, self.note(self.prompt("Rename foo to bar.")))
        self.wrap_up("Shall I go ahead?", actions=[{"label": "Yes, rename it"}, {"label": "Yes, skip it"}])
        self.stop("You want foo renamed to bar. Shall I go ahead?")
        for message in ("Yes, rename it", "Yes, skip it"):
            self.assertIn("which the agent judges from the latest message", self.note(self.prompt(message)), message)
        self.assertIn("confirmed the request that the agent restated", self.note(self.prompt("Yes.")))

    def test_confirm_off_keeps_no_buttons(self):
        self.configure(confirm=False)
        self.wrap_up(self.SKIP, actions=self.BUTTONS)
        self.stop("The suite passes, but one test is flaky.")
        self.assertFalse(os.path.exists(os.path.join(self.home, "confirm-state.json")))
        self.assertIsNone(self.prompt("Yes, skip it"))


class ScriptedRunTest(Hook):
    def test_a_scripted_run_is_left_alone_even_when_scripted_runs_are_read(self):
        self.configure(confirm=True, unattended=True)
        for extra in ({"CLAUDE_CODE_SESSION_ATTENDED": "0"}, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, {"VC_OFF": "1"}):
            self.assertIsNone(self.answer({"hook_event_name": "UserPromptSubmit", "session_id": "s1",
                                           "prompt": "Fix it."}, extra_env=extra), extra)
            self.assertIsNone(self.answer({"hook_event_name": "PreToolUse", "session_id": "s1",
                                           "tool_name": "Bash"}, extra_env=extra), extra)
        self.assertFalse(os.path.exists(os.path.join(self.home, "confirm-state.json")))

    def test_a_scripted_run_is_not_held_by_a_request_that_waits_in_the_same_session(self):
        self.prompt("Fix it.")
        self.assertIsNone(self.answer({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash"},
                                      extra_env={"CLAUDE_CODE_SESSION_ATTENDED": "0"}))
        self.assertIn("restates", self.note(self.answer(
            {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "Fix it."},
            extra_env={"CLAUDE_CODE_SESSION_ATTENDED": "1"})))


class StartTest(Hook):
    def start(self, source, session="s1"):
        return self.answer({"hook_event_name": "SessionStart", "session_id": session, "source": source})

    def test_clearing_a_session_forgets_what_waited_in_it(self):
        self.prompt("Fix it.")
        self.assert_denied(self.tool())
        self.assertIsNone(self.start("clear"))
        self.assertIsNone(self.tool())
        self.assertIn("restates", self.note(self.prompt("go ahead")))  # nothing waits: a message like any other

    def test_a_resumed_or_compacted_session_keeps_what_waits(self):
        self.prompt("Fix it.")
        for source in ("startup", "resume", "compact"):
            self.assertIsNone(self.start(source), source)
            self.assert_denied(self.tool())

    def test_another_session_is_not_forgotten(self):
        self.prompt("Fix it.", session="one")
        self.prompt("Fix that.", session="two")
        self.start("clear", session="one")
        self.assertIsNone(self.tool(session="one"))
        self.assert_denied(self.tool(session="two"))


class SafetyTest(Hook):
    def test_noise_on_standard_input_is_silence(self):
        for raw in ("", "   ", "not json", "[1, 2]", "null", '{"hook_event_name": "Stop"}', '{"session_id": "s1"}'):
            done = self.run_hook(None, raw=raw)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), raw)

    def test_a_broken_state_file_holds_nothing_back(self):
        self.prompt("Fix it.")
        with open(os.path.join(self.home, "confirm-state.json"), "w", encoding="utf-8") as handle:
            handle.write("{broken")
        self.assertIsNone(self.tool())
        self.assertIn("restates", self.note(self.prompt("Fix it.")))
        self.assert_denied(self.tool())

    def test_a_state_that_cannot_be_written_is_silence_not_an_error(self):
        # The lock cannot be taken: the message goes to the agent as it was sent, and the session shows no error.
        os.mkdir(os.path.join(self.home, "confirm-state.lock"))
        done = self.run_hook({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "Fix it."})
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        self.assertIsNone(self.tool())

    def test_a_payload_without_a_session_id_is_one_session_of_its_own(self):
        self.assertIn("restates", self.note(self.answer({"hook_event_name": "UserPromptSubmit", "prompt": "Fix it."})))
        self.assert_denied(self.answer({"hook_event_name": "PreToolUse", "tool_name": "Bash"}))
        self.assertIsNone(self.tool(session="a-real-session"))

    def test_what_the_user_wrote_is_never_written_down(self):
        for text in ("Rename the ZEBRA-7731 module", "No, the QUOKKA-4402 one", "go ahead"):
            self.prompt(text)
        found = []
        for base, _dirs, names in os.walk(self.home):
            for name in names:
                with open(os.path.join(base, name), encoding="utf-8", errors="replace") as handle:
                    found.append(handle.read())
        self.assertTrue(found)
        for body in found:
            for word in ("ZEBRA", "QUOKKA", "Rename"):
                self.assertNotIn(word, body)

    def test_hooks_that_run_in_parallel_lose_nothing(self):
        sessions = ["s%02d" % number for number in range(12)]
        started = [subprocess.Popen([sys.executable, HOOK], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, env=self.env())
                   for _ in sessions]
        for process, session in zip(started, sessions):
            process.stdin.write(json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": session,
                                            "prompt": "Fix it."}))
            process.stdin.close()
        for process in started:
            self.assertEqual(process.wait(timeout=30), 0, process.stderr.read())
            process.stdout.close()
            process.stderr.close()
        with open(os.path.join(self.home, "confirm-state.json"), encoding="utf-8") as handle:
            kept = json.load(handle)["sessions"]
        self.assertEqual(sorted(kept), sessions)
        self.assertTrue(all(entry["pending"] for entry in kept.values()))


class BriefTest(Isolated):
    """Brief asks for no spoken version while a request waits: the restatement is read as written (reply_hook.py).

    So the note is the one of every mode, and the speak tool is held back like any other tool: a model that
    called it on its own would have the restatement heard twice.
    """

    def prompt(self, config, text, session):
        from vc_agents.claude_code import confirm_hook
        written = io.StringIO()
        with mock.patch.object(sys, "stdout", written):
            confirm_hook.on_prompt({"prompt": text}, session, config)
        if not written.getvalue():
            return None
        return json.loads(written.getvalue())["hookSpecificOutput"]["additionalContext"]

    def test_brief_mode_gets_the_note_of_every_mode(self):
        for text in ("Fix it.", "No, fix that.", "go ahead", "Now the docs."):
            reading = self.prompt(dict(DEFAULTS, confirm=True, mode="read"), text, "reading")
            listening = self.prompt(dict(DEFAULTS, confirm=True, mode="brief"), text, "listening")
            self.assertEqual(listening, reading, text)
            self.assertNotIn("speak", listening, text)


class WiringTest(Hook):
    def hooks(self):
        with open(os.path.join(ROOT, "hooks", "hooks.json"), encoding="utf-8") as handle:
            return json.load(handle)["hooks"]

    def test_the_hook_is_registered_for_messages_tools_and_cleared_sessions(self):
        command = 'sh "${CLAUDE_PLUGIN_ROOT}/bin/vc-hook" confirm'
        found = {}
        for event, entries in self.hooks().items():
            for entry in entries:
                for hook in entry["hooks"]:
                    if hook["command"] == command:
                        found[event] = entry.get("matcher")
                        self.assertEqual(hook["type"], "command")
                        self.assertLessEqual(hook["timeout"], 10)
        # No matcher on a message or a tool: every one of them. A session is forgotten only when it is cleared.
        self.assertEqual(found, {"SessionStart": "clear", "UserPromptSubmit": None, "PreToolUse": None})

    def test_the_unlock_tool_is_the_one_the_plugins_server_lists(self):
        # One server for the speak tool and the unlock tool: the engine's `vc mcp`, which plugin.json declares.
        from vc_agents.claude_code import brief
        from vc_agents.claude_code import confirm_hook
        from voice_companion import mcp_server
        self.assertEqual(confirm_hook.UNLOCK_TOOL, UNLOCK)
        self.assertEqual(UNLOCK, brief.tool_name(brief.PLUGIN, brief.SERVER, "unlock"))
        tool = [tool for tool in mcp_server.TOOLS if tool["name"] == "unlock"][0]
        self.assertEqual(tool["inputSchema"]["properties"]["answer"]["enum"], [confirm.GO, confirm.DROP])

    @unittest.skipIf(os.name == "nt", "starts the POSIX bin/vc-hook with sh; Windows uses bin/vc-hook.cmd")
    def test_the_launcher_runs_it(self):
        done = subprocess.run(["sh", LAUNCHER, "confirm"], input=json.dumps({
            "hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "Fix it."}),
            text=True, capture_output=True, env=self.env(), timeout=20)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("restates the user's latest message",
                      json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"])
        refused = subprocess.run(["sh", LAUNCHER, "confirm"], input=json.dumps({
            "hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash"}),
            text=True, capture_output=True, env=self.env(), timeout=20)
        self.assertEqual(json.loads(refused.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_the_start_hook_runs_a_typed_confirm_and_this_hook_leaves_the_line_alone(self):
        # The two hooks run side by side for one message. The start hook answers the command; this one adds nothing.
        open(os.path.join(self.home, "first-run"), "a").close()
        self.configure()
        line = {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "/vc confirm on"}
        both = (self.run_hook(line, module=START_HOOK), self.run_hook(line))
        shown = json.loads(both[0].stdout)
        self.assertEqual(shown["decision"], "block")
        self.assertIn("Confirm is on.", shown["reason"])
        self.assertEqual((both[1].returncode, both[1].stdout, both[1].stderr), (0, "", ""))
        self.assertIn("restates", self.note(self.prompt("Fix it.")))
        off = self.run_hook(dict(line, prompt="/vc confirm"), module=START_HOOK)
        self.assertIn("Confirm is off.", json.loads(off.stdout)["reason"])
        self.assertIsNone(self.tool())


class CommandTest(unittest.TestCase):
    """`vc confirm`: the switch, as a typed command and as a setting."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(self.home)
        self.env = dict(os.environ)
        for name in ("CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "VC_OFF",
                     "VC_CONFIG"):
            self.env.pop(name, None)
        self.env.update(VC_HOME=self.home, VC_MEDIA="0")

    def vc(self, *args):
        return subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, env=self.env, timeout=30)

    def setting(self):
        """What the file says about Confirm: True, False, or None when it says nothing (or is not there yet)."""
        try:
            with open(os.path.join(self.home, "config.json"), encoding="utf-8") as handle:
                return json.load(handle).get("confirm")
        except FileNotFoundError:
            return None

    def hook(self, payload):
        done = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), text=True, capture_output=True,
                              env=self.env, timeout=10)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return json.loads(done.stdout) if done.stdout.strip() else None

    def test_it_turns_confirm_on_and_off_and_says_what_it_does(self):
        on = self.vc("confirm")
        self.assertEqual(on.returncode, 0, on.stderr)
        self.assertIs(self.setting(), True)
        # A question asked while Confirm was off was not kept: the plain answer is promised from now on only, and so is
        # a reply button's label, which a click sends and which counts the same typed.
        for needle in ("Confirm is on.", "asks whether to go ahead", "yes or no in your own words",
                       "what to change", "To skip the read-back for one message, say so in it",
                       "From now on, when the agent ends a turn on a question of its own, a plain yes or no answers it "
                       "with no read-back, however long you take, unless a question another session asked you since "
                       "still waits", "A reply button under it in the desktop app, clicked or typed as it stands, "
                       "answers it too, on the same terms", "/vc confirm"):
            self.assertIn(needle, on.stdout)
        for gone in ('"y"', '"cancel"', "go on without confirm", '"go ahead"'):
            self.assertNotIn(gone, on.stdout)  # no fixed reply and no fixed phrase: the words a user says are theirs
        off = self.vc("confirm")
        self.assertEqual(off.stdout.strip(), "Confirm is off. Your messages go to the agent as you send them.")
        self.assertIs(self.setting(), False)
        self.assertIn("Confirm is on.", self.vc("confirm").stdout)

    def test_a_word_sets_it_instead_of_turning_it_over(self):
        for _ in range(2):
            self.assertIn("Confirm is on.", self.vc("confirm", "on").stdout)
            self.assertIs(self.setting(), True)
        for _ in range(2):
            self.assertIn("Confirm is off.", self.vc("confirm", "off").stdout)
            self.assertIs(self.setting(), False)

    def test_another_word_is_refused(self):
        done = self.vc("confirm", "maybe")
        self.assertNotEqual(done.returncode, 0)
        self.assertIsNone(self.setting())

    def test_it_is_a_setting_like_the_others(self):
        self.assertIn("confirm=off", self.vc("config").stdout)
        self.assertEqual(self.vc("config", "confirm", "on").stdout.strip(), "confirm=on")
        self.assertIs(self.setting(), True)
        self.assertIn("Confirm is on.", self.vc("confirm", "on").stdout)
        self.assertEqual(self.vc("config", "confirm", "off").stdout.strip(), "confirm=off")
        self.assertIn("Confirm is on.", self.vc("confirm").stdout)  # turned over from off
        self.assertNotEqual(self.vc("config", "confirm", "maybe").returncode, 0)

    def test_status_says_so_only_while_it_is_on(self):
        # `vc` alone shows the state (the commands of decision 15: `status` is gone).
        self.assertNotIn("Confirm", self.vc().stdout)
        self.vc("confirm", "on")
        status = self.vc().stdout
        # Each new message: a plain answer to the agent's own question is not read back.
        self.assertIn("Confirm is on: the agent restates each new message and waits for your answer.", status)
        self.assertIn("Type /vc confirm to turn it off.", status)
        self.vc("confirm", "off")
        self.assertNotIn("Confirm", self.vc().stdout)

    def test_the_lists_are_settings_that_vc_config_changes(self):
        listing = self.vc("config").stdout.splitlines()
        self.assertIn("confirm_words=yes, y, go ahead, do it, go on, correct, right, you're right, you are right, "
                      "you're correct, you are correct", listing)
        self.assertIn("decline_words=cancel, no, never mind", listing)
        done = self.vc("config", "confirm-words", "sure, go ahead")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "confirm_words=sure, go ahead"))
        with open(os.path.join(self.home, "config.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["confirm_words"], ["sure", "go ahead"])
        self.vc("confirm", "on")
        self.hook({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "Fix it."})
        said = self.hook({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "Sure."})
        self.assertIn("confirmed", said["hookSpecificOutput"]["additionalContext"])
        # Empty is the default again.
        self.assertEqual(self.vc("config", "decline-words", "").stdout.strip(), "decline_words=cancel, no, never mind")
        # A list typed without quotes is one value, as a list is typed or dictated.
        done = self.vc("config", "confirm-words", "sure,", "go", "ahead")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "confirm_words=sure, go ahead"))

    def test_a_list_is_typed_in_the_session_with_or_without_quotes_and_empty_quotes_bring_the_default_back(self):
        # The start hook runs a typed /vc line; its words keep a value typed empty for config.
        open(os.path.join(self.home, "first-run"), "a").close()

        def typed(line):
            done = subprocess.run([sys.executable, START_HOOK], input=json.dumps({
                "hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": line}), text=True,
                capture_output=True, env=self.env, timeout=30)
            self.assertEqual((done.returncode, done.stderr), (0, ""), line)
            return json.loads(done.stdout)["reason"]

        self.assertEqual(typed("/vc config confirm-words sure, make it so."), "confirm_words=sure, make it so")
        self.assertEqual(typed('/vc config confirm-words "yes, go ahead"'), "confirm_words=yes, go ahead")
        self.assertEqual(typed('/vc config confirm-words ""'), "confirm_words=yes, y, go ahead, do it, go on, correct, "
                                                              "right, you're right, you are right, you're correct, "
                                                              "you are correct")
        with open(os.path.join(self.home, "config.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["confirm_words"], [])
        # Without a value it shows the list, and the closing mark of dictation is no value.
        self.assertTrue(typed("/vc config confirm-words.").startswith("confirm_words=yes, y, go ahead"))

    def test_help_names_it(self):
        line = [line for line in self.vc("help").stdout.splitlines() if line.startswith("vc confirm")]
        self.assertEqual(len(line), 1)
        self.assertIn("[on | off]", line[0])
        self.assertIn("the agent restates each new message", line[0])

    def test_turning_it_off_drops_what_waits_in_every_session(self):
        self.vc("confirm", "on")
        for session in ("one", "two"):
            self.hook({"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": "Fix it."})
        tool = {"hook_event_name": "PreToolUse", "tool_name": "Bash"}
        self.assertEqual(self.hook(dict(tool, session_id="one"))["hookSpecificOutput"]["permissionDecision"], "deny")
        self.vc("confirm", "off")
        self.vc("confirm", "on")
        for session in ("one", "two"):
            self.assertIsNone(self.hook(dict(tool, session_id=session)), session)
        # What was told stays told, so each session hears once that it was off.
        self.vc("confirm", "off")
        said = self.hook({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": "Carry on."})
        self.assertIn("Confirm is off now", said["hookSpecificOutput"]["additionalContext"])


if __name__ == "__main__":
    unittest.main()
