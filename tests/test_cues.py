#!/usr/bin/env python3
"""The labels said before a run of updates and a final reply: where they go, how they reach the engine, and the words."""
import json
import os
import re
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing: it names the
# checkout only to import the engine's copy.
REACHES = []
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor"), os.path.dirname(os.path.abspath(__file__))]
import recorder  # noqa: E402
import test_hook as base  # noqa: E402
import transcript_events as notes  # noqa: E402
import test_reliability as helpers  # noqa: E402
from voice_companion import cues as engine  # noqa: E402
from voice_companion import state  # noqa: E402
from vc_agents import cues  # noqa: E402
from vc_agents import kinds  # noqa: E402

CONFIG = {}  # the labels have no setting; a reading is prepared with what the file holds, which here is nothing
TABLE = "| Check | Result |\n|---|---|\n| unit | passed |\n| lint | clean |\n"
# About a minute and a half to say: long enough for its label to say how long it is.
LONG = " ".join(["A long reply goes on and on about the change for quite some time today."] * 19) + " That is the end."
SHORT = "The cookie check was the cause, and it is fixed."


def plain(text):
    return re.sub(r"\s+", " ", re.sub(r"\[\[slnc \d+\]\]", " ", text)).strip()


class LabelTest(unittest.TestCase):
    def test_a_label_is_the_cue_segment_that_the_engine_describes(self):
        text = "Final reply" + engine.duration("en", 95) + "."
        hint = engine.hint("skip", "en")
        self.assertEqual((text, hint), ("Final reply, about two minutes.", "Press next twice to skip."))
        self.assertEqual(cues.label("final", "en", seconds=95),
                         [{"text": text, "cue": True, "hint": "skip", "with_hint": engine.join(text, hint, "en")}])

    def test_only_a_label_that_says_a_length_offers_the_hint(self):
        self.assertEqual(cues.label("update", "en"), [{"text": "Update.", "cue": True}])
        self.assertEqual(cues.label("final", "en"), [{"text": "Final reply.", "cue": True}])
        self.assertEqual(cues.label("final", "en", seconds=59), [{"text": "Final reply.", "cue": True}])

    def test_the_label_says_the_length_from_a_minute_on(self):
        self.assertEqual(cues.label("final", "en", seconds=60)[0]["text"], "Final reply, about one minute.")
        self.assertEqual(cues.label("final", "en", seconds=130)[0]["text"], "Final reply, about two minutes.")

    def test_the_words_are_the_plugins_own_in_each_language(self):
        self.assertEqual([cues.label(kind, "ja")[0]["text"] for kind in ("update", "final")],
                         ["アップデート。", "最終回答。"])
        self.assertEqual([cues.label(kind, "zh")[0]["text"] for kind in ("update", "final")],
                         ["进展。", "最终回复。"])
        self.assertEqual(cues.label("final", "ja", seconds=130)[0]["text"], "最終回答、約2分。")
        self.assertEqual([cues.label(kind, "es")[0]["text"] for kind in ("update", "final")],
                         ["Actualización.", "Respuesta final."])

    def test_another_language_gets_none(self):
        for language in ("fr", "de", "pt", "it", "ko", "zh-Hant", "zh-TW"):
            for kind in ("update", "final"):
                self.assertEqual(cues.label(kind, language), [], (language, kind))


class FinalTest(unittest.TestCase):
    """The segments of a final reply: a label only where it helps."""

    def pieces(self, made):
        return [(segment["text"], bool(segment.get("cue"))) for segment in made]

    def test_a_short_reply_on_its_own_is_read_as_it_is(self):
        self.assertEqual(self.pieces(cues.final(SHORT, "en", "en", CONFIG, seconds=4)), [(SHORT, False)])
        self.assertIsNone(cues.sent(cues.final(SHORT, "en", "en", CONFIG, seconds=4)))

    def test_after_updates_the_final_reply_is_labelled(self):
        self.assertEqual(self.pieces(cues.final(SHORT, "en", "en", CONFIG, after_updates=True, seconds=4)),
                         [("Final reply.", True), (SHORT, False)])

    def test_a_long_reply_says_how_long_it_is_and_offers_the_hint_once(self):
        for after_updates in (False, True):
            made = cues.final(SHORT, "en", "en", CONFIG, after_updates=after_updates, seconds=130)
            self.assertEqual(self.pieces(made), [("Final reply, about two minutes.", True), (SHORT, False)])
            self.assertEqual(made[0]["with_hint"], "Final reply, about two minutes. Press next twice to skip.")

    def test_without_words_there_is_nothing_to_send_but_the_text(self):
        made = cues.final(SHORT, "fr", "fr", CONFIG, after_updates=True, seconds=130)
        self.assertFalse(any(segment.get("cue") for segment in made))
        self.assertIsNone(cues.sent(made))

    def test_a_block_that_a_sentence_introduced_gets_the_engines_label_and_its_silence(self):
        made = cues.final("The checks are below.\n\n" + TABLE + "\nThat is all.", "en", "en", CONFIG)
        self.assertEqual(self.pieces(made), [("The checks are below.", False), ("Table on screen.", True),
                                             ("That is all.", False)])
        self.assertEqual(made[1]["after"], engine.BLOCK_SILENCE_MS)
        self.assertNotIn("hint", made[1])  # the hint to pause is the reader's, not this plugin's

    def test_a_block_that_nothing_introduced_stays_silent(self):
        made = cues.final("I changed it.\n\n## Results\n\n" + TABLE + "\nThat is all.", "en", "en", CONFIG)
        self.assertIsNone(cues.sent(made))  # a heading introduces nothing
        self.assertNotIn("Table", plain(" ".join(segment["text"] for segment in made)))


class HandoverTest(unittest.TestCase):
    """What the hooks hand to a controller, written down by a stand-in that plays nothing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.recorder = recorder.Recorder(self.dir, base.SESSION)
        self.transcript = os.path.join(self.dir, "transcript.jsonl")
        self.turns = 0
        base.own(self.dir)  # the session of these tests has the voice

    def tearDown(self):
        self.recorder.stop()
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def stop(self, message, prompt="p1"):
        helpers.run(self.dir, "Stop", self.transcript if os.path.exists(self.transcript) else None,
                    last_assistant_message=message, prompt_id=prompt)

    def update(self, said, new_turn=False):
        """The agent writes an update and calls a tool, and the hook that runs before the tool is run."""
        events = []
        if new_turn or not self.turns:
            self.turns += 1
            events.append({"type": "user", "uuid": "u-%d" % self.turns,
                           "message": {"role": "user", "content": "go on"}})
        key = re.sub(r"\W+", "", said)[:12]
        events += [notes.event("a-%s" % key, "m-%s" % key, notes.text(said)),
                   notes.event("t-%s" % key, "m-%s" % key, notes.tool("Read"))]
        notes.write(self.transcript, events)
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="Read", tool_input={})

    def cue_texts(self, sent):
        return [segment["text"] for segment in sent.get("segments", []) if segment.get("cue")]

    def test_a_long_reply_goes_as_segments_each_label_a_cue_and_none_of_them_in_the_text(self):
        base.write_config(self.dir)
        self.stop(LONG + "\n\nThe checks that ran are below.\n\n" + TABLE + "\nThat is all.")
        sent = self.recorder.readings()[0]
        self.assertEqual((sent["cmd"], sent["kind"]), ("enqueue", kinds.FINAL))
        segments = sent["segments"]
        self.assertEqual([(s["text"] if s.get("cue") else "text") for s in segments],
                         ["Final reply, about two minutes.", "text", "Table on screen.", "text"])
        self.assertTrue(plain(segments[1]["text"]).startswith("A long reply goes on"))
        self.assertTrue(plain(segments[1]["text"]).endswith("The checks that ran are below."))
        self.assertEqual(plain(segments[3]["text"]), "That is all.")
        # The label offers the hint to skip; the label of the table has its silence and no hint.
        self.assertEqual((segments[0]["hint"], segments[0]["with_hint"]),
                         ("skip", "Final reply, about two minutes. Press next twice to skip."))
        self.assertEqual(segments[2]["after"], engine.BLOCK_SILENCE_MS)
        self.assertNotIn("hint", segments[2])
        # `text` is the reading without a word of a label, for a controller that does not know cues.
        for word in ("Final reply", "Table on screen", "Press next"):
            self.assertNotIn(word, sent["text"])
        self.assertIn("A long reply goes on", sent["text"])
        self.assertIn("That is all", sent["text"])

    def test_a_reply_of_any_length_is_handed_over_whole(self):
        base.write_config(self.dir)
        paragraphs = ["Paragraph %d says one more thing about the change." % number for number in range(1, 121)]
        self.stop("\n\n".join(paragraphs))
        text = plain(self.recorder.readings()[0]["text"])
        for number in (1, 60, 120):
            self.assertIn("Paragraph %d says one more thing about the change." % number, text)

    def test_the_labels_are_always_said_whatever_an_earlier_version_left_in_the_file(self):
        # `cues` was a setting once: a file of an earlier version that turned it off changes nothing.
        base.write_config(self.dir, cues=False)
        self.stop(LONG)
        sent = self.recorder.readings()[0]
        self.assertEqual(self.cue_texts(sent), ["Final reply, about two minutes."])
        self.assertNotIn("Final reply", sent["text"])

    def test_a_short_reply_with_no_updates_before_it_has_no_label(self):
        base.write_config(self.dir)
        self.stop(SHORT)
        sent = self.recorder.readings()[0]
        self.assertEqual(sent["text"], SHORT)
        self.assertNotIn("segments", sent)

    def test_the_hint_is_offered_every_time_and_this_plugin_keeps_no_count_of_it(self):
        base.write_config(self.dir)
        for turn in range(1, 5):
            self.stop("Reply number %d is ready. %s" % (turn, LONG), prompt="p%d" % turn)
            self.recorder.readings(turn)
        for sent in self.recorder.readings(4):
            self.assertEqual(sent["segments"][0]["with_hint"], "Final reply, about two minutes. Press next twice to skip.")
        # The controller decides when it is due and counts it, in its own file.
        self.assertFalse(os.path.exists(os.path.join(self.dir, "home", "hints.json")))

    def test_a_japanese_reply_has_the_plugins_japanese_label_and_a_spanish_one_its_own(self):
        base.write_config(self.dir, voices={"ja": "Kyoko (Japanese (Japan))"})
        self.stop("修正は完了しました。" + "詳細は画面に残っています。省略はありません。" * 30 + "以上です。", prompt="j1")
        self.assertEqual(self.cue_texts(self.recorder.readings()[0]), ["最終回答、約2分。"])
        self.stop(" ".join(["El detalle completo sigue en la pantalla y no se acorta nunca."] * 22) + " Eso es todo.",
                  prompt="s1")
        sent = self.recorder.readings(2)[1]
        self.assertEqual(self.cue_texts(sent), ["Respuesta final, unos 2 minutos."])
        self.assertIn("segments", sent)

    def test_the_final_reply_is_labelled_after_updates_only(self):
        base.write_config(self.dir, ladder="updates")
        self.stop("A reply with no updates before it.", prompt="p0")
        self.assertEqual(self.cue_texts(self.recorder.readings()[0]), [])
        self.update("I will read the session code first.")
        self.recorder.readings(2)
        self.stop("The cookie check was the cause.", prompt="p1")
        sent = self.recorder.readings(3)[2]
        self.assertEqual(self.cue_texts(sent), ["Final reply."])
        self.assertEqual(sent["segments"][0], {"text": "Final reply.", "cue": True})
        self.assertNotIn("Final reply", sent["text"])

    def test_a_question_goes_as_a_prompt_line_at_every_rung(self):
        question = {"questions": [{"question": "Which cookie name should we use?"}]}
        for number, ladder in enumerate(("final", "updates", "steps"), 1):
            base.write_config(self.dir, ladder=ladder)
            notes.write(self.transcript, [{"type": "user", "uuid": "u-%s" % ladder,
                                           "message": {"role": "user", "content": "go on"}},
                                          notes.event("q-%s" % ladder, "m-%s" % ladder, notes.tool("AskUserQuestion"))])
            helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="AskUserQuestion", tool_input=question,
                        tool_use_id="toolu_%s" % ladder)
            sent = self.recorder.readings(number)[-1]
            self.assertEqual(sent["kind"], kinds.PROMPT, ladder)
            self.assertEqual(plain(sent["text"]), "Question, Which cookie name should we use?")
            self.wait_turn("u-%s" % ladder)  # the hook's worker goes on after the line: the next round waits for it

    def wait_turn(self, turn, timeout=8.0):
        """Wait until the hook's worker has written the turn into its state, its last write after a prompt line."""
        path = os.path.join(self.dir, "home", "hook-state.json")
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with open(path, encoding="utf-8") as handle:
                    entry = json.load(handle).get("sessions", {}).get(state.session_key(base.SESSION), {})
                if entry.get("turn") == turn:
                    return
            except (OSError, ValueError, AttributeError):
                pass
            time.sleep(0.05)
        self.fail("the hook never wrote the turn %s" % turn)

    def test_updates_are_announced_once_at_the_start_of_a_run(self):
        base.write_config(self.dir, ladder="updates")
        for count, said in enumerate(("I will read the session code first.", "Found it in the cookie check.",
                                      "Now I change the check."), 1):
            self.update(said)
            self.recorder.readings(count)
        first, second, third = self.recorder.readings(3)
        self.assertEqual(self.cue_texts(first), ["Update."])
        self.assertEqual((self.cue_texts(second), self.cue_texts(third)), ([], []))
        self.assertEqual((first["kind"], first["text"]), (kinds.UPDATE, "I will read the session code first."))

    def test_a_new_prompt_a_final_reply_or_two_quiet_minutes_start_a_new_run(self):
        base.write_config(self.dir, ladder="updates")
        self.update("I will read the session code first.")
        self.recorder.readings(1)
        self.update("Found it in the cookie check.")
        self.recorder.readings(2)
        seen = time.time()
        # Two minutes in which nothing was said: the run is over. The hook notes how long the voice has to go
        # just after it hands the update over; that note is waited for, or it would undo this one.
        path = os.path.join(self.dir, "home", "hook-state.json")
        deadline = time.time() + 5
        while time.time() < deadline and not all(float(entry.get("until") or 0) > seen for entry in
                                                 state.read_json(path).get("sessions", {}).values()):
            time.sleep(0.05)
        data = state.read_json(path)
        for entry in data["sessions"].values():
            entry["until"] = time.time() - 300
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        self.update("Now I change the check.")
        self.recorder.readings(3)
        self.update("Then I run the tests.")
        self.recorder.readings(4)
        # A final reply ends the run, and so does the next prompt, which is a new turn.
        self.stop("All done with the cookie check.", prompt="p1")
        self.recorder.readings(5)
        self.update("Another look at the logout code.", new_turn=True)
        readings = self.recorder.readings(6)
        self.assertEqual([bool(self.cue_texts(sent)) for sent in readings],
                         [True, False, True, False, True, True])

    def test_a_block_that_a_sentence_introduced_is_labelled_in_an_update_too(self):
        base.write_config(self.dir, ladder="updates")
        self.update("Here is the new check.\n\n```python\nif cookie.expired:\n    reject()\nelse:\n    accept()\n```\n\n"
                    "Now I run the tests.")
        sent = self.recorder.readings()[0]
        self.assertEqual([(s["text"], bool(s.get("cue"))) for s in sent["segments"]],
                         [("Update.", True), ("Here is the new check.", False), ("Code on screen.", True),
                          ("Now I run the tests.", False)])
        self.assertNotIn("on screen", sent["text"])

    def test_a_block_that_nobody_introduced_is_skipped_in_silence(self):
        base.write_config(self.dir, ladder="updates")
        self.update("I changed the check.\n\n## The change\n\n```python\nif cookie.expired:\n    reject()\n```\n")
        sent = self.recorder.readings()[0]
        self.assertEqual(self.cue_texts(sent), ["Update."])  # the run's label, and none for the block
        self.assertNotIn("Code on screen", json.dumps(sent))


class HooksSayTheLabelsTest(unittest.TestCase):
    """The labels through a real controller with the stand-in voice: said quieter than the text, and in order."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        base.write_executable(os.path.join(self.dir, "say-stub"), base.STUB_SAY)
        self.log = os.path.join(self.dir, "say.log")
        base.own(self.dir)  # the session of these tests has the voice

    def tearDown(self):
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def said(self, last, timeout=20.0):
        """What was said so far, as (a cue, words), once the reading that ends with `last` is over. The log starts afresh."""
        base.wait_for(self.log, last, timeout)
        time.sleep(0.5)
        found = helpers.heard(self.dir)
        open(self.log, "w").close()
        return found

    def test_a_long_final_reply_is_labelled_by_a_cue_that_is_said_quieter(self):
        base.write_config(self.dir)
        helpers.run(self.dir, "Stop", last_assistant_message=LONG, prompt_id="p1")
        found = self.said("That is the end")
        self.assertEqual(found[0], (True, "Final reply, about two minutes. Press next twice to skip."))
        self.assertEqual(found[1], (False, "A long reply goes on and on about the change for quite some time today."))
        self.assertTrue(all(not cue for cue, _text in found[1:]), found)
        self.assertEqual(len(helpers.request(self.dir, base.SESSION, {"cmd": "history"})["history"]), 1)

    def test_a_cue_is_not_a_sentence_of_the_reading(self):
        base.write_config(self.dir)
        helpers.run(self.dir, "Stop", last_assistant_message=LONG, prompt_id="p1", sleep="0.4")
        base.wait_for(self.log, "A long reply goes on")
        status = helpers.request(self.dir, base.SESSION, {"cmd": "status"})
        self.assertEqual(status["sentences"], 20)  # the reply's twenty sentences, never the label

    def test_the_hint_is_said_three_times_and_then_not_again(self):
        base.write_config(self.dir)
        said = []
        for turn in ("p1", "p2", "p3", "p4"):
            helpers.run(self.dir, "Stop", last_assistant_message="Reply %s is ready. %s" % (turn, LONG), prompt_id=turn)
            said.append(self.said("That is the end"))
        self.assertEqual([("Press next twice to skip." in " ".join(text for _cue, text in found)) for found in said],
                         [True, True, True, False])
        self.assertIn((True, "Final reply, about two minutes."), said[3])  # the label is still said, with no hint
        counted = state.read_json(os.path.join(self.dir, "home", "hints.json"))
        self.assertEqual(counted["skip"]["count"], 3)

    def test_a_table_after_a_sentence_that_introduced_it_is_labelled_and_the_silence_is_said(self):
        base.write_config(self.dir)
        reply = "The checks that ran are below.\n\n" + TABLE + "\nThat is all."
        helpers.run(self.dir, "Stop", last_assistant_message=reply, prompt_id="t1")
        raw = base.wait_for(self.log, "That is all")
        self.assertIn("[[slnc %d]] That is all." % engine.BLOCK_SILENCE_MS, raw)  # the silence leads the sentence after the label
        self.assertEqual(helpers.heard(self.dir), [(False, "The checks that ran are below."),
                                                   (True, "Table on screen."), (False, "That is all.")])


if __name__ == "__main__":
    unittest.main()
