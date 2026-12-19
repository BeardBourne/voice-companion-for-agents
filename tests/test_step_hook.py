#!/usr/bin/env python3
"""True verbose: the steps a turn takes, said at the rung of steps, and the heartbeat of the turn.

The hooks run as Claude Code runs them, with payloads shaped as it sends them (captured on
2026-11-28), and hand what they say to a stand-in controller that writes it down and plays
nothing (recorder.py). So these tests say what goes to the engine: which line, as which kind,
and when the heartbeat is armed and ended. The engine's own tests say how a step and the
heartbeat are then played.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the hooks' folder.
REACHES = ["vc_agents/claude_code"]
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor"), os.path.dirname(os.path.abspath(__file__))]
import recorder  # noqa: E402
import test_hook as base  # noqa: E402
import transcript_events as notes  # noqa: E402
import test_reliability as helpers  # noqa: E402
from vc_agents import kinds  # noqa: E402

HOOKS = os.path.join(ROOT, "vc_agents", "claude_code")
SESSION = base.SESSION
TURN = "8a1645a7-0054-42b2-bcf3-c4fdbca49ff9"
# What the engine looks for in the transcript before "Still working.": the line of a turn stopped with Esc, whole.
STOPPED = ('"text":"[Request interrupted by user]"', '"text":"[Request interrupted by user for tool use]"')


def plain(text):
    """What a voice says of a text, without the pauses."""
    import re
    return " ".join(re.sub(r"\[\[slnc \d+\]\]", " ", text).split())


class StepCase(unittest.TestCase):
    """A session that has the voice, at the rung of steps unless a test says otherwise."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.recorder = recorder.Recorder(self.dir, SESSION)
        base.write_config(self.dir, ladder="steps")
        self.own(SESSION)
        self.transcript = os.path.join(self.dir, "transcript.jsonl")
        notes.write(self.transcript, [notes.USER])

    def tearDown(self):
        self.recorder.stop()
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def own(self, session):
        with open(os.path.join(self.dir, "home", "owner.json"), "w", encoding="utf-8") as handle:
            json.dump({"session": session, "since": time.time()}, handle)

    def hook(self, name, event, **fields):
        """Run one hook module with one event, and check that it printed nothing."""
        payload = {"hook_event_name": event, "session_id": SESSION, "transcript_path": self.transcript,
                   "cwd": self.dir, "prompt_id": TURN}
        payload.update(fields)
        done = subprocess.run([sys.executable, os.path.join(HOOKS, name + "_hook.py")], input=json.dumps(payload),
                              text=True, capture_output=True, env=helpers.env_for(self.dir), timeout=10)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), (name, event))
        return done

    def step(self, event, **fields):
        return self.hook("step", event, **fields)

    def before(self, tool_name, tool_input, **fields):
        """The PreToolUse of a tool call: the reply hook reads any update, then says the step."""
        return self.hook("reply", "PreToolUse", tool_name=tool_name, tool_input=tool_input,
                         tool_use_id="toolu_%d" % int(time.time() * 1000000), **fields)

    def said(self, count=1):
        """The steps handed over, once there are `count`: [(kind, words)]."""
        return [(sent["kind"], plain(sent["text"])) for sent in self.recorder.readings(count)]

    def nothing_said(self, wait=1.5):
        return self.recorder.no_more_readings(0, wait)

    def step_state_at(self):
        """When a hook worker last wrote the step state of the session, or 0.0."""
        from voice_companion import state as vc_state
        try:
            with open(os.path.join(self.dir, "home", "step-state.json"), encoding="utf-8") as handle:
                entry = json.load(handle).get(vc_state.session_key(SESSION)) or {}
            return float(entry.get("at") or 0.0)
        except (OSError, ValueError, TypeError, AttributeError):
            return 0.0

    def wait_worker_saved(self, after, timeout=8.0):
        """Wait until a hook worker has written the step state after the moment `after`."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.step_state_at() > after:
                return
            time.sleep(0.02)
        self.fail("the hook worker did not write the step state")

    def kept(self, words, timeout=8.0):
        """Wait until the state of the steps holds these words: a hook in the background has written it."""
        path = os.path.join(self.dir, "home", "step-state.json")
        deadline = time.time() + timeout
        while time.time() < deadline:
            if os.path.exists(path) and words in base.read(path):
                return
            time.sleep(0.05)
        self.fail("the state of the steps never held %r" % words)


class EventTest(StepCase):
    def test_a_long_step_says_finished_and_renews_the_heartbeat(self):
        self.step("PostToolUse", tool_name="Bash", tool_input={"command": "sleep 11", "description": "Wait a moment"},
                  tool_response={"stdout": "", "stderr": "", "interrupted": False}, tool_use_id="toolu_1",
                  duration_ms=11039)
        self.assertEqual(self.said(), [(kinds.STEP, "Finished.")])
        beat = self.recorder.commands("heartbeat")[0]
        self.assertEqual((beat["on"], beat["turn"], beat["after"]), (True, TURN, 20.0))

    def test_a_short_step_says_nothing_but_renews_the_heartbeat(self):
        self.step("PostToolUse", tool_name="Read", tool_input={"file_path": "/x/notes.txt"}, tool_use_id="toolu_2",
                  tool_response={"type": "text"}, duration_ms=3)
        beat = self.recorder.commands("heartbeat")[0]
        self.assertTrue(beat["on"])
        # The renewal names the transcript, where a turn stopped with Esc leaves its line; it plays no sound.
        self.assertEqual((beat["watch"], beat["ends_on"]), (self.transcript, list(STOPPED)))
        self.assertNotIn("chime", beat)
        self.assertTrue(self.nothing_said())

    def test_the_line_of_a_stopped_turn_is_found_as_claude_code_writes_it_and_not_inside_a_tools_output(self):
        from vc_agents.claude_code import step_hook
        self.assertEqual(step_hook.STOPPED, STOPPED)

        def found(line):
            return [mark for mark in STOPPED if mark in line]

        for number, variant in enumerate(("]", " for tool use]")):  # Esc while the agent writes, and while a tool runs
            line = json.dumps({"type": "user", "message": {"role": "user", "content": [
                {"type": "text", "text": "[Request interrupted by user" + variant}]}}, separators=(",", ":"))
            self.assertEqual(found(line), [STOPPED[number]])
            # The next turn's first request, written after that turn was armed, copies the line with a newline at
            # its end (an api-request-blob record): that copy is no stop of the next turn.
            copy = json.dumps({"type": "api-request-blob", "messages": [{"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"},
                {"type": "text", "text": "[Request interrupted by user" + variant + "\n"},
                {"type": "text", "text": "go on"}]}]}, separators=(",", ":"))
            self.assertEqual(found(copy), [], variant)
        quoted = json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "content": "grep found: " + " ".join(STOPPED)}]}}, separators=(",", ":"))
        self.assertEqual(found(quoted), [])

    def test_a_failed_step_says_failed_unless_the_user_cut_it_short(self):
        self.step("PostToolUseFailure", tool_name="Bash", tool_input={"command": "false"}, tool_use_id="toolu_3",
                  error="Exit code 1", is_interrupt=False, duration_ms=31)
        self.assertEqual(self.said(), [(kinds.STEP, "Failed.")])
        self.step("PostToolUseFailure", tool_name="Bash", tool_input={"command": "sleep 60"}, tool_use_id="toolu_4",
                  error="Interrupted", is_interrupt=True, duration_ms=900)
        self.assertTrue(self.recorder.no_more_readings(1, 1.5))

    def test_a_helper_that_was_seen_to_start_is_done_and_claude_codes_own_agents_are_no_helpers(self):
        self.step("SubagentStart", agent_id="a46b0630dc7552866", agent_type="Explore")
        self.kept("a46b0630dc7552866")  # noted long before the helper can stop: a helper runs for seconds
        self.step("SubagentStop", agent_id="a46b0630dc7552866", agent_type="Explore", stop_hook_active=False,
                  last_assistant_message="alpha", agent_transcript_path="/x/agent.jsonl")
        self.assertEqual(self.said(), [(kinds.STEP, "The helper is done.")])
        # The summary of a compaction stops as an agent that never started, with no type.
        self.step("SubagentStop", agent_id="a07588da7fa405a5d", agent_type="", stop_hook_active=False,
                  last_assistant_message="<analysis>")
        # A helper stops only once.
        self.step("SubagentStop", agent_id="a46b0630dc7552866", agent_type="Explore", stop_hook_active=False)
        self.assertTrue(self.recorder.no_more_readings(1, 1.5))

    def test_a_task_that_is_completed_and_a_compaction(self):
        self.step("TaskCompleted", task_id="1", task_subject="Check the notes file")
        self.assertEqual(self.said(), [(kinds.STEP, "Finished.")])
        self.step("PreCompact", trigger="manual", custom_instructions=None)  # its output would be instructions
        self.assertEqual(self.said(2)[1], (kinds.STEP, "Making room in the conversation."))

    def test_the_end_of_the_turn_ends_the_heartbeat(self):
        # The reply hook ends it at Stop: a session open before an update runs that hook and not this one.
        self.hook("reply", "Stop", stop_hook_active=False, last_assistant_message="Done.")
        beat = self.recorder.commands("heartbeat")[0]
        self.assertEqual((beat["on"], beat["turn"]), (False, TURN))
        self.assertEqual(self.said(), [(kinds.FINAL, "Done.")])
        self.step("StopFailure", error="rate_limit")
        self.assertFalse(self.recorder.commands("heartbeat", 2)[1]["on"])
        # A turn that ends on an error says so once, at once, in the voice of the session that has it.
        failed = self.said(2)[1]
        self.assertEqual(failed[0], kinds.PROMPT)
        self.assertTrue(failed[1].endswith("stopped on an error."), failed)
        self.assertTrue(self.recorder.no_more_readings(2, 0.5))

    def test_below_the_rung_of_steps_the_end_of_a_turn_ends_a_heartbeat_armed_before(self):
        self.step("PostToolUse", tool_name="Read", tool_input={}, duration_ms=3, tool_use_id="toolu_10")
        self.assertTrue(self.recorder.commands("heartbeat")[0]["on"])
        self.kept(TURN)  # the turn whose heartbeat is armed
        base.write_config(self.dir, ladder="final")
        self.hook("reply", "Stop", stop_hook_active=False, last_assistant_message="Done.")
        self.assertFalse(self.recorder.commands("heartbeat", 2)[1]["on"])

    def test_a_helpers_own_steps_are_not_said(self):
        helper = {"agent_id": "ac4cbe184bb8c0ba9", "agent_type": "general-purpose"}
        self.step("PostToolUse", tool_name="Bash", tool_input={"command": "sleep 11"}, duration_ms=11039, **helper)
        self.step("PostToolUseFailure", tool_name="Read", tool_input={}, error="File does not exist.", **helper)
        self.step("TaskCompleted", task_id="2", task_subject="Theirs", **helper)
        self.assertTrue(self.nothing_said())
        self.assertEqual([p for p in self.recorder.every() if p.get("cmd") == "heartbeat"], [])


class RungTest(StepCase):
    def test_below_the_rung_of_steps_nothing_is_said_and_no_heartbeat_is_armed(self):
        for ladder in ("final", "updates"):
            base.write_config(self.dir, ladder=ladder)
            self.step("PostToolUse", tool_name="Bash", tool_input={}, duration_ms=11039, tool_use_id="toolu_5")
            self.step("PostToolUseFailure", tool_name="Bash", tool_input={}, error="Exit code 1")
            self.step("PreCompact", trigger="auto")
            self.step("StopFailure", error="rate_limit")
            self.hook("reply", "Stop", stop_hook_active=False)  # a turn that ended with no words to read
            self.before("Read", {"file_path": "/x/notes.txt"})
        # Only the end of a turn that failed is said, at every rung, as the end of any turn is: no step.
        self.assertTrue(self.recorder.no_more_readings(2, 2.0))
        self.assertEqual([kind for kind, _words in self.said(2)], [kinds.PROMPT, kinds.PROMPT])
        self.assertTrue(all(words.endswith("stopped on an error.") for _kind, words in self.said(2)))
        self.assertEqual([p for p in self.recorder.every() if p.get("cmd") == "heartbeat"], [])

    def test_a_session_that_does_not_have_the_voice_says_no_step(self):
        self.own("another-session")
        self.step("PostToolUse", tool_name="Bash", tool_input={}, duration_ms=11039, tool_use_id="toolu_6")
        self.step("PreCompact", trigger="auto")
        self.before("Read", {"file_path": "/x/notes.txt"})
        self.assertTrue(self.nothing_said(2.0))

    def test_a_ladder_that_moved_down_in_the_middle_of_a_turn_ends_the_heartbeat(self):
        self.step("PostToolUse", tool_name="Read", tool_input={}, duration_ms=3, tool_use_id="toolu_7")
        self.assertTrue(self.recorder.commands("heartbeat")[0]["on"])
        base.write_config(self.dir, ladder="updates")
        self.step("PostToolUse", tool_name="Read", tool_input={}, duration_ms=3, tool_use_id="toolu_8")
        self.assertFalse(self.recorder.commands("heartbeat", 2)[1]["on"])


class BeforeToolTest(StepCase):
    """The step a tool call starts, said by the reply hook when the agent wrote nothing before the call."""

    def test_each_tool_says_its_step(self):
        for number, (tool_name, tool_input, words) in enumerate((
                ("Read", {"file_path": "/x/notes.txt"}, "Reading."),
                ("Bash", {"command": "make test", "description": "Run the tests"}, "Running the tests."),
                ("WebSearch", {"query": "Claude Code hooks reference", "mode": "standard"},
                 "Searching the web for Claude Code hooks reference."),
                # The rulebook says a colon as the pause of a comma, as in any text.
                ("Agent", {"description": "Count TODO lines", "prompt": "...", "subagent_type": "Explore",
                           "run_in_background": False}, "A helper starts, count TODO lines."),
                ("mcp__github__create_issue", {"title": "x"}, "Using a tool.")), 1):
            self.before(tool_name, tool_input)
            self.assertEqual(self.said(number)[-1], (kinds.STEP, words), tool_name)

    def test_what_the_agent_wrote_before_the_call_is_read_and_its_step_is_not(self):
        notes.write(self.transcript, [notes.event("a-1", "m1", notes.text("I will read the notes file first.")),
                                      notes.event("a-2", "m1", notes.tool("Read"))])
        self.before("Read", {"file_path": "/x/notes.txt"})
        sent = self.recorder.readings(1)
        self.assertEqual((sent[0]["kind"], plain(sent[0]["text"])), (kinds.UPDATE, "I will read the notes file first."))
        self.assertTrue(self.recorder.no_more_readings(1, 1.5))

    def test_bookkeeping_says_nothing(self):
        for tool_name in ("ToolSearch", "TaskList", "mcp__ccd_turn__wrap_up", "mcp__ccd_session__mark_chapter"):
            self.before(tool_name, {"query": "select:TaskCreate"})
        self.assertTrue(self.nothing_said())

    def test_a_task_that_starts_says_its_words_from_when_it_was_made(self):
        # The task tools: TaskCreate gives the words and, after the call, the id; TaskUpdate names only the id.
        created = {"subject": "Check the notes file", "description": "Find and read the notes file.",
                   "activeForm": "Checking the notes file"}
        self.before("TaskCreate", created)
        self.step("PostToolUse", tool_name="TaskCreate", tool_input=created, tool_use_id="toolu_9", duration_ms=65,
                  tool_response={"task": {"id": "1", "subject": "Check the notes file"}})
        self.recorder.commands("heartbeat")
        self.before("TaskUpdate", {"taskId": "1", "status": "in_progress"})
        self.assertEqual(self.said(), [(kinds.STEP, "Checking the notes file.")])
        self.before("TaskUpdate", {"taskId": "1", "status": "completed"})  # TaskCompleted says this one
        self.before("TaskUpdate", {"taskId": "7", "status": "in_progress"})  # made before the rung of steps
        self.assertTrue(self.recorder.no_more_readings(1, 1.5))

    def test_the_desktop_task_tool(self):
        self.before("mcp__ccd_turn__update_plan", {"items": [{"content": "Read the issue", "status": "in_progress"},
                                                             {"content": "Write the code", "status": "pending"}],
                                                   "scope": "first_task"})
        self.assertEqual(self.said(), [(kinds.STEP, "Reading the issue.")])
        self.before("mcp__ccd_turn__update_plan", {"advance": True})
        self.assertEqual(self.said(2)[1], (kinds.STEP, "Writing the code."))
        self.before("mcp__ccd_turn__update_plan", {"advance": True})
        self.assertEqual(self.said(3)[2], (kinds.STEP, "Finished."))

    def test_the_older_todo_list(self):
        todos = [{"content": "Read the code", "status": "in_progress", "activeForm": "Reading the code"},
                 {"content": "Fix the cookie check", "status": "pending", "activeForm": "Fixing the cookie check"}]
        self.before("TodoWrite", {"todos": todos})
        self.assertEqual(self.said(), [(kinds.STEP, "Reading the code.")])
        # The hook returns before its worker has read the list; this call says nothing, so wait for its worker to
        # have saved it before the next list comes, or the two workers could take the lists in the other order.
        saved = self.step_state_at()
        self.before("TodoWrite", {"todos": todos})  # the same list again
        self.wait_worker_saved(saved)
        todos[0]["status"], todos[1]["status"] = "completed", "in_progress"
        self.before("TodoWrite", {"todos": todos})
        self.assertEqual(self.said(2)[1], (kinds.STEP, "Fixing the cookie check."))
        self.assertTrue(self.recorder.no_more_readings(2, 1.0))


class TurnStartTest(StepCase):
    """The start hook arms the heartbeat of a turn at the rung of steps."""

    def start(self, prompt, **fields):
        return self.hook("start", "UserPromptSubmit", prompt=prompt, **fields)

    def setUp(self):
        super().setUp()
        open(os.path.join(self.dir, "home", "first-run"), "a").close()  # the first-run line has tests of its own

    def test_a_prompt_arms_the_heartbeat_of_its_turn(self):
        self.start("fix the login bug")
        beat = self.recorder.commands("heartbeat")[0]
        self.assertEqual((beat["on"], beat["turn"], beat["after"]), (True, TURN, 20.0))
        # The engine ends the beat of a turn stopped with Esc, which fires no hook, by the line it leaves here.
        self.assertEqual((beat["watch"], beat["ends_on"]), (self.transcript, list(STOPPED)))
        # The user's own message is greeted with the short sound (the plan's "Your message received").
        self.assertIs(beat["chime"], True)

    def test_a_prompt_nobody_typed_plays_no_sound(self):
        self.start("<task-notification>\n<task-id>b3k1</task-id>\n<status>completed</status>\n</task-notification>")
        beat = self.recorder.commands("heartbeat")[0]
        self.assertEqual((beat["on"], beat["turn"]), (True, TURN))
        self.assertNotIn("chime", beat)

    def test_not_below_the_rung_of_steps(self):
        # Neither the heartbeat nor the sound of a message: both are steps of true verbose.
        base.write_config(self.dir, ladder="updates")
        self.start("fix the login bug")
        time.sleep(1.5)
        self.assertEqual([p for p in self.recorder.every() if p.get("cmd") == "heartbeat"], [])

    def test_a_typed_command_starts_no_turn(self):
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": SESSION, "prompt": "/vc status",
                   "prompt_id": TURN, "cwd": self.dir}
        done = subprocess.run([sys.executable, os.path.join(HOOKS, "start_hook.py")], input=json.dumps(payload),
                              text=True, capture_output=True, env=helpers.env_for(self.dir), timeout=20)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout)["decision"], "block")  # run at once, with no model turn
        time.sleep(1.5)
        self.assertEqual([p for p in self.recorder.every() if p.get("cmd") == "heartbeat"], [])


class SessionLanguageTest(unittest.TestCase):
    def test_the_language_is_remembered_and_read_back(self):
        import tempfile
        from unittest import mock
        from vc_agents.claude_code import sessions
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(sessions, "LANGUAGES", os.path.join(folder, "session-languages.json")):
                self.assertEqual(sessions.session_language("s-one"), "en")
                sessions.note_language("s-one", "ja")
                self.assertEqual(sessions.session_language("s-one"), "ja")
                self.assertEqual(sessions.use_language("s-one"), "ja")
                from voice_companion import words
                self.assertEqual(words.LANGUAGE, "ja")
                words.LANGUAGE = "en"


if __name__ == "__main__":
    unittest.main()
