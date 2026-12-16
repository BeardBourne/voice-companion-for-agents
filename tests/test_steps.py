#!/usr/bin/env python3
"""The words of a step: the agent's own where it gives some, in the "-ing" form, and the kind of work where it does not.

The tool inputs are shaped as Claude Code sends them (captured in hooks, 2026-11-28): Bash
{command, description}, Agent {description, prompt, subagent_type, run_in_background}, WebSearch
{query, mode}, TaskCreate {subject, description, activeForm}, TaskUpdate {taskId, status}, and the
desktop app's task tool in its four shapes.
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing: it names the
# checkout only to import the engine's copy.
REACHES = []
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]
from voice_companion import words  # noqa: E402
from vc_agents import steps  # noqa: E402


def line(found):
    """The line a (key, fields) says, from the word list; None stays None."""
    return words.say(found[0], **found[1]) if found else None


class SpeakableTest(unittest.TestCase):
    def test_a_number_of_words_between_the_bounds(self):
        self.assertFalse(steps.speakable("Now I check.", 4, 26))
        self.assertTrue(steps.speakable("Now I check files.", 4, 26))
        self.assertTrue(steps.speakable(" ".join(["word"] * 26), 4, 26))
        self.assertFalse(steps.speakable(" ".join(["word"] * 27), 4, 26))

    def test_at_most_two_backticks(self):
        self.assertTrue(steps.speakable("Now I read `session.py` first.", 1, 12))
        self.assertFalse(steps.speakable("Now I read `session.py` and `cookie.py` first.", 1, 12))
        self.assertFalse(steps.speakable("Now I read ```session.py``` first.", 1, 12))

    def test_none_of_the_marks_that_code_is_made_of(self):
        for mark in "_/=<>{}[]()#":
            self.assertFalse(steps.speakable("Now I check the file %s first today." % mark, 1, 12), mark)
        self.assertTrue(steps.speakable("Now I check the file, then the next one: it's fine.", 1, 12))

    def test_nine_in_ten_characters_are_letters_and_plain_punctuation(self):
        # Thirty characters: three digits is nine in ten, four is not.
        self.assertTrue(steps.speakable("Now I will check the 123 files", 1, 12))
        self.assertFalse(steps.speakable("Now I will check the 1234 files", 1, 12))

    def test_a_japanese_step_is_counted_by_its_characters(self):
        self.assertTrue(steps.speakable("次に期限を比較するように変更します。", 4, 26))
        self.assertFalse(steps.speakable("次に。", 4, 26))


class DoingTest(unittest.TestCase):
    """An order becomes what is going on: the agent's "Run the tests" is said "Running the tests"."""

    def test_the_first_verb_is_turned(self):
        for order, said in (("Run the tests", "Running the tests"),
                            ("Show working tree status", "Showing working tree status"),
                            ("List files in current directory", "Listing files in current directory"),
                            ("Install package dependencies", "Installing package dependencies"),
                            ("Print a greeting for the probe", "Printing a greeting for the probe"),
                            ("Wait a moment", "Waiting a moment"),
                            ("Look at how the hook is set up", "Looking at how the hook is set up"),
                            ("run the tests", "running the tests")):
            self.assertEqual(steps.doing(order), said, order)

    def test_the_spelling_of_the_ing_form(self):
        for verb, said in (("Make", "Making"), ("Use", "Using"), ("Queue", "Queuing"), ("See", "Seeing"),
                           ("Free", "Freeing"), ("Tie", "Tying"), ("Stop", "Stopping"), ("Quit", "Quitting"),
                           ("Grep", "Grepping"), ("Fix", "Fixing"), ("Show", "Showing"), ("Sync", "Syncing"),
                           ("Commit", "Committing"), ("Submit", "Submitting"), ("Format", "Formatting"),
                           ("Debug", "Debugging"), ("Rerun", "Rerunning"), ("Reset", "Resetting"),
                           ("Unzip", "Unzipping"), ("Unpin", "Unpinning"), ("Visit", "Visiting"),
                           ("Edit", "Editing"), ("Open", "Opening"), ("Read", "Reading"), ("Embed", "Embedding"),
                           ("Apply", "Applying"), ("Re-run", "Re-running"), ("Double-check", "Double-checking")):
            self.assertEqual(steps.doing(verb + " the thing"), said + " the thing", verb)

    def test_an_adverb_first_stays_and_the_verb_after_it_is_turned(self):
        self.assertEqual(steps.doing("Quietly search the logs"), "Quietly searching the logs")
        self.assertEqual(steps.doing("Recursively list files"), "Recursively listing files")

    def test_a_known_verb_after_and_or_then_is_turned_too(self):
        self.assertEqual(steps.doing("Find and delete all .tmp files recursively"),
                         "Finding and deleting all .tmp files recursively")
        self.assertEqual(steps.doing("Build the engine, then run the tests"), "Building the engine, then running the tests")
        self.assertEqual(steps.doing("Fetch the page and extract the title"), "Fetching the page and extracting the title")
        self.assertEqual(steps.doing("Read the issue and facts"), "Reading the issue and facts")

    def test_a_word_it_does_not_know_is_a_verb_when_what_it_acts_on_follows(self):
        self.assertEqual(steps.doing("Symlink the plugin into place"), "Symlinking the plugin into place")
        self.assertEqual(steps.doing("Dedupe all entries"), "Deduping all entries")
        self.assertEqual(steps.doing("Smoke test the command"), "Smoke test the command")

    def test_what_does_not_begin_with_a_verb_is_left_as_it_is(self):
        for text in ("Git status of the repository", "Tests for the parser", "Pre-commit hooks check",
                     "Python version check", "Checking the notes file", "`make` the target", ""):
            self.assertEqual(steps.doing(text), text, text)


class StartsTest(unittest.TestCase):
    """The line a tool call of the main agent starts with (the plan's table, "True verbose")."""

    def test_a_command_is_its_description_in_the_ing_form(self):
        self.assertEqual(line(steps.starts("Bash", {"command": "make test", "description": "Run the unit tests"})),
                         "Running the unit tests.")
        self.assertEqual(line(steps.starts("Bash", {"command": "false", "description": "Check a failing command."})),
                         "Checking a failing command.")

    def test_a_command_with_no_description_that_can_be_said_is_running_a_command(self):
        for tool_input in ({"command": "make test"}, {"description": "List files in src/auth"},
                           {"description": " ".join(["word"] * 13)}, {"description": 7}, None):
            self.assertEqual(line(steps.starts("Bash", tool_input)), "Running a command.", tool_input)

    def test_the_kind_of_work_of_the_other_tools(self):
        for tool, said in (("Read", "Reading."), ("Grep", "Searching."), ("Glob", "Searching."),
                           ("Edit", "Editing."), ("MultiEdit", "Editing."), ("NotebookEdit", "Editing."),
                           ("Write", "Writing."), ("WebFetch", "Browsing."), ("mcp__github__create_issue", "Using a tool."),
                           ("Skill", "Using a tool."), ("SomethingNew", "Using a tool.")):
            self.assertEqual(line(steps.starts(tool, {})), said, tool)

    def test_a_web_search_says_its_query(self):
        self.assertEqual(line(steps.starts("WebSearch", {"query": "Claude Code hooks reference", "mode": "standard"})),
                         "Searching the web for Claude Code hooks reference.")
        self.assertEqual(line(steps.starts("WebSearch", {"query": "site:example.com/docs [hooks]"})),
                         "Searching the web.")

    def test_a_helper_says_what_it_is_for_and_a_page_fetched_by_one_is_browsing(self):
        agent = {"description": "Explore the auth module", "prompt": "...", "subagent_type": "Explore",
                 "run_in_background": False}
        self.assertEqual(line(steps.starts("Agent", agent)), "A helper starts: explore the auth module.")
        self.assertEqual(line(steps.starts("Task", dict(agent, description="API audit"))), "A helper starts: API audit.")
        self.assertEqual(line(steps.starts("Agent", dict(agent, description="Read src/auth/session.py"))),
                         "A helper starts.")
        fetch = {"description": "Fetch Claude Code hooks docs page", "prompt": "...", "subagent_type": "web-fetch"}
        self.assertEqual(line(steps.starts("Agent", fetch)), "Browsing.")

    def test_bookkeeping_and_questions_to_the_user_are_no_step_of_their_own(self):
        for tool in ("ToolSearch", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "TodoWrite", "AskUserQuestion",
                     "ExitPlanMode", "EnterPlanMode", "mcp__ccd_turn__wrap_up", "mcp__ccd_turn__update_plan",
                     "mcp__ccd_session__mark_chapter", "mcp__plugin_voice-companion_voice-companion__speak",
                     "mcp__voice-companion__stop_speaking", "mcp__plugin_voice-companion_voice-companion__unlock"):
            self.assertIsNone(steps.starts(tool, {}), tool)


class FinishTest(unittest.TestCase):
    def test_a_long_step_is_one_of_more_than_ten_seconds(self):
        self.assertTrue(steps.long_step("Bash", {"command": "sleep 11"}, 11039))
        self.assertTrue(steps.long_step("WebSearch", {"query": "x"}, 111769))
        self.assertFalse(steps.long_step("Bash", {"command": "echo"}, 30))
        self.assertFalse(steps.long_step("Bash", {}, 10000))
        self.assertFalse(steps.long_step("Bash", {}, None))

    def test_a_helper_says_its_own_end_and_a_question_waits_for_the_user(self):
        self.assertFalse(steps.long_step("Agent", {"subagent_type": "Explore"}, 20046))
        self.assertTrue(steps.long_step("Agent", {"subagent_type": "web-fetch"}, 20046))
        for tool in ("AskUserQuestion", "ExitPlanMode", "mcp__ccd_turn__wrap_up"):
            self.assertFalse(steps.long_step(tool, {}, 60000), tool)

    def test_a_failed_step_unless_the_user_cut_it_short(self):
        self.assertTrue(steps.failed_step("Bash"))
        self.assertTrue(steps.failed_step("Read"))
        self.assertFalse(steps.failed_step("Bash", is_interrupt=True))
        self.assertFalse(steps.failed_step("ExitPlanMode"))


class TaskListTest(unittest.TestCase):
    def test_a_task_step_is_its_present_form(self):
        self.assertEqual(line(steps.task_step("Checking the notes file", False)), "Checking the notes file.")
        self.assertEqual(line(steps.task_step("Read the code", True)), "Reading the code.")  # the start says the end
        self.assertEqual(line(steps.task_step("", True)), "Finished.")
        self.assertEqual(line(steps.task_step("Edit src/auth/session.py", True)), "Finished.")
        self.assertIsNone(steps.task_step("Edit src/auth/session.py", False))
        self.assertIsNone(steps.task_step(None, False))

    def test_the_change_of_a_todo_list(self):
        first = steps.todos({"todos": [
            {"content": "Read the code", "status": "in_progress", "activeForm": "Reading the code"},
            {"content": "Fix the cookie check", "status": "pending", "activeForm": "Fixing the cookie check"},
        ]})
        self.assertEqual(steps.change([], first), ("Reading the code", False))
        self.assertEqual(steps.change(first, first), (None, False))  # the same list again starts nothing
        second = steps.todos({"todos": [
            {"content": "Read the code", "status": "completed", "activeForm": "Reading the code"},
            {"content": "Fix the cookie check", "status": "in_progress"},
        ]})
        self.assertEqual(steps.change(first, second), ("Fix the cookie check", True))
        third = steps.todos({"todos": [{"content": "Read the code", "status": "completed"},
                                       {"content": "Fix the cookie check", "status": "completed"}]})
        self.assertEqual(steps.change(second, third), (None, True))
        self.assertEqual(steps.change([], third), (None, False))  # a list seen for the first time finishes nothing
        self.assertEqual(steps.todos({"todos": "no list"}), [])

    def test_the_desktop_task_tool_in_its_four_shapes(self):
        plan = steps.plan_after([], {"items": [{"content": "Read the issue", "status": "in_progress"},
                                               {"content": "Write the code", "status": "pending"},
                                               {"content": "Run the suite", "status": "pending"}],
                                     "scope": "first_task"})
        self.assertEqual(steps.change([], plan), ("Read the issue", False))
        after = steps.plan_after(plan, {"advance": True})
        self.assertEqual([item[1] for item in after], ["completed", "in_progress", "pending"])
        self.assertEqual(steps.change(plan, after), ("Write the code", True))
        jumped = steps.plan_after(after, {"done": [2], "start": 3})
        self.assertEqual([item[1] for item in jumped], ["completed", "completed", "in_progress"])
        self.assertEqual(steps.change(after, jumped), ("Run the suite", True))
        last = steps.plan_after(jumped, {"done": [3]})
        self.assertEqual(steps.change(jumped, last), (None, True))
        self.assertEqual(line(steps.task_step(*steps.change(plan, after))), "Writing the code.")
        self.assertEqual(line(steps.task_step(*steps.change(jumped, last))), "Finished.")

    def test_a_desktop_list_that_is_not_known_yet(self):
        # Advanced before any list was seen (the rung was changed in the middle): nothing to say.
        self.assertEqual(steps.plan_after([], {"advance": True}), [])
        self.assertEqual(steps.plan_after([], {"done": [5], "start": 0}), [])
        self.assertEqual(steps.plan_after([["Read", "pending", "Read"]], {"done": True, "start": True}),
                         [["Read", "pending", "Read"]])


if __name__ == "__main__":
    unittest.main()
