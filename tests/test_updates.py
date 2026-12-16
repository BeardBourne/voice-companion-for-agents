#!/usr/bin/env python3
"""The updates an agent writes between its tool calls: how a turn is read, and at which rungs of the ladder."""
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing: it names the
# checkout only to import the engine's copy.
REACHES = []
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor"), os.path.dirname(os.path.abspath(__file__))]
import test_hook as base  # noqa: E402
import transcript_events as notes  # noqa: E402
import test_reliability as helpers  # noqa: E402
from vc_agents import kinds  # noqa: E402
from vc_agents.claude_code import transcript  # noqa: E402



class ReadTurnTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(base.clean_tmp, self.tmp)
        self.path = os.path.join(self.tmp.name, "transcript.jsonl")

    def test_a_turn_is_its_messages_with_what_they_wrote_and_ran(self):
        user = dict(notes.USER, timestamp="2026-11-22T10:00:00.000Z")
        tool_call = {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "ls"}}
        notes.write(self.path, [
            {"type": "user", "uuid": "u-0", "message": {"role": "user", "content": "an earlier turn"}},
            {"type": "assistant", "uuid": "a-0", "message": {"id": "m0", "role": "assistant",
                                                              "content": [notes.text("Not this turn.")]}},
            user,
            notes.event("a-1", "m1", notes.thinking("Short note before the tool.")),
            notes.event("a-2", "m1", tool_call),
            {"type": "user", "uuid": "r-1", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]}},
            notes.event("a-3", "m2", notes.text("The listing is fine.")),
            notes.event("a-4", "m2", notes.tool("Read")),
        ])
        turn = transcript.read_turn(self.path)
        self.assertEqual(turn.id, "u-1")
        self.assertEqual([message.key for message in turn.messages], ["m1", "m2"])
        first, second = turn.messages
        self.assertEqual(first.tools, [("toolu_1", "Bash", {"command": "ls"})])
        self.assertEqual([text[1] for text in second.texts], ["The listing is fine."])
        # A thinking block is not read: the ladder is about what the agent writes.
        self.assertEqual([block[1] for block in turn.blocks()], ["The listing is fine."])

    def test_a_missing_transcript_has_no_turn(self):
        self.assertIsNone(transcript.read_turn(os.path.join(self.tmp.name, "missing.jsonl")))
        self.assertEqual(transcript.collect_turn(os.path.join(self.tmp.name, "missing.jsonl")), (None, []))


class RungsTest(unittest.TestCase):
    """What is read of two updates at each rung of the ladder."""

    FIRST = "I will read the session code first."
    SECOND = "It is probably where the cookie is compared."

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        base.write_executable(os.path.join(self.dir, "say-stub"), base.STUB_SAY)
        self.log = os.path.join(self.dir, "say.log")
        self.transcript = os.path.join(self.dir, "transcript.jsonl")
        base.own(self.dir)  # the session of these tests has the voice

    def tearDown(self):
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def update(self, ladder, **config):
        base.write_config(self.dir, ladder=ladder, **config)
        notes.write(self.transcript, [
            notes.USER,
            notes.event("a-1", "m1", notes.text(self.FIRST + " " + self.SECOND)),
            notes.event("a-2", "m1", notes.tool("Read")),
        ])
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="Read", tool_input={})

    def test_updates_reads_every_update_whole(self):
        self.update("updates")
        base.wait_for(self.log, "where the cookie is compared")
        self.assertIn(self.FIRST, " ".join(helpers.spoken(self.dir)))

    def test_steps_reads_the_updates_too(self):
        self.update("steps")
        base.wait_for(self.log, "where the cookie is compared")
        self.assertIn(self.FIRST, " ".join(helpers.spoken(self.dir)))

    def test_final_reads_none(self):
        # Control: at updates the first update is read, so the voice is known to be reached in time.
        self.update("updates")
        base.wait_for(self.log, "where the cookie is compared")
        # A later update at the final rung is not read. The silence is checked for longer than a reading takes.
        notes.write(self.transcript, [
            notes.USER,
            notes.event("a-1", "m1", notes.text(self.FIRST + " " + self.SECOND)),
            notes.event("a-2", "m1", notes.tool("Read")),
            notes.event("a-3", "m2", notes.text("A later update, after the final rung.")),
            notes.event("a-4", "m2", notes.tool("Read")),
        ])
        base.write_config(self.dir, ladder="final")
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="Read", tool_input={})
        time.sleep(3.0)
        self.assertNotIn("A later update", " ".join(helpers.spoken(self.dir)))

    def test_a_question_is_read_at_every_rung_and_the_update_before_it_is_not(self):
        # The line of a question cuts a playing update after one sentence, so the update that leads up to it is
        # not read at all, whatever the rung: it would be the label "Update." and nothing more.
        question = {"questions": [{"question": "Which cookie name should we use?"}]}
        for ladder in ("final", "updates", "steps"):
            with tempfile.TemporaryDirectory() as tmp:
                base.write_executable(os.path.join(tmp, "say-stub"), base.STUB_SAY)
                base.write_config(tmp, ladder=ladder)
                base.own(tmp)
                path = os.path.join(tmp, "transcript.jsonl")
                notes.write(path, [notes.USER, notes.event("a-1", "m1", notes.text(self.FIRST + " " + self.SECOND)),
                                   notes.event("a-2", "m1", notes.tool("AskUserQuestion"))])
                helpers.run(tmp, "PreToolUse", path, tool_name="AskUserQuestion", tool_input=question)
                log = base.wait_for(os.path.join(tmp, "say.log"), "Which cookie name should we use?")
                helpers.stop_controllers(tmp)
                self.assertNotIn(self.FIRST, log, ladder)

    def test_a_final_reply_cuts_the_update_that_plays(self):
        # The plan's priorities: a final reply cuts a playing update gently, after the sentence being
        # said; the update's later sentences are never said. Updates play live and are not listed.
        base.write_config(self.dir, ladder="updates", cues=False)
        notes.write(self.transcript, [notes.USER, notes.event("a-1", "m1", notes.text(self.FIRST + " " + self.SECOND)),
                                      notes.event("a-2", "m1", notes.tool("Read"))])
        helpers.run(self.dir, "PreToolUse", self.transcript, sleep="1.5", tool_name="Read", tool_input={})
        base.wait_for(self.log, self.FIRST)
        helpers.run(self.dir, "Stop", self.transcript, sleep="1.5", last_assistant_message="The answer is here.",
                    prompt_id="p1")
        base.wait_for(self.log, "The answer is here.", timeout=20)
        self.assertNotIn(self.SECOND, base.read(self.log))
        listed = [entry.get("kind") for entry in helpers.request(self.dir, base.SESSION, {"cmd": "history"})["history"]]
        self.assertNotIn(kinds.UPDATE, listed)

    def test_a_thinking_note_is_not_read(self):
        # The ladder reads the final reply, the updates the agent writes and the steps it takes.
        # A thinking note is none of them, even when the agent wrote nothing before a tool.
        base.write_config(self.dir, ladder="updates")
        notes.write(self.transcript, [
            notes.USER,
            notes.event("a-1", "m1", notes.thinking("Now I write the installer. Then I test it.")),
            notes.event("a-2", "m1", notes.tool("Write")),
        ])
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="Write", tool_input={})
        time.sleep(1.0)
        self.assertEqual(helpers.spoken(self.dir), [])


if __name__ == "__main__":
    unittest.main()
