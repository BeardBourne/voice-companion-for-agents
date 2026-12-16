#!/usr/bin/env python3
"""Pings and the session rule (): the words of a ping, the session's name,
the record of where a session stands, and what the hooks hand to the voice of the session that
owns it.

A stand-in plays the controller of the session that owns the voice and writes down what it is
handed (recorder.py): nothing here is heard.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing but the hooks it
# starts by their file names.
REACHES = []
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]
import recorder  # noqa: E402
import test_hook as base  # noqa: E402
import test_reliability as helpers  # noqa: E402
from vc_agents import kinds  # noqa: E402
from vc_agents import pings  # noqa: E402
from vc_agents.claude_code import sessions  # noqa: E402

REPLY_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "reply_hook.py")
START_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "start_hook.py")
SESSION_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "session_hook.py")
PROMPT_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "prompt_hook.py")
STEP_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "step_hook.py")


class WordsTest(unittest.TestCase):
    def test_the_first_paragraph_of_prose(self):
        self.assertEqual(pings.first_paragraph("The stream bug is fixed. The tests pass.\n\nThe rest."),
                         "The stream bug is fixed. The tests pass.")
        reply = "## Summary\n\n```\nmake test\n```\n\n| a | b |\n|---|---|\n\nAll green now. Push?"
        self.assertEqual(pings.first_paragraph(reply), "All green now.")
        # A stop inside code, in a number or before a small letter ends no sentence.
        self.assertEqual(pings.sentences("Run `make test.all` first, e.g. now. Then wait."),
                         ["Run `make test.all` first, e.g. now.", "Then wait."])
        self.assertEqual(pings.sentences("Version 1.2 is out! Try it."), ["Version 1.2 is out!", "Try it."])
        # A sentence wrapped over two lines is one sentence; an item of a list stands alone.
        self.assertEqual(pings.first_paragraph("The fix touches the\ncontroller only.\n\nDone."),
                         "The fix touches the controller only.")
        # A sentence left open, as an item of a list is, is closed: what follows it in a ping is heard apart.
        self.assertEqual(pings.first_paragraph("- First item\n- Second item"), "First item and Second item.")
        self.assertEqual(pings.first_paragraph("- First item"), "First item.")
        self.assertEqual(pings.first_paragraph("```\ncode only\n```"), "")

    def test_the_first_paragraph_stops_at_whole_sentences(self):
        # The first sentence is always said, cut at SENTENCE_WORDS; the rest only whole, within PARAGRAPH_WORDS.
        self.assertEqual(len(pings.first_paragraph("word " * 80).split()), pings.SENTENCE_WORDS)
        self.assertEqual(pings.first_paragraph("word " * 80 + ". Next."), " ".join(["word"] * 40) + ".")
        twenty = " ".join(["Word"] + ["word"] * 18) + " end."
        self.assertEqual(pings.first_paragraph(" ".join([twenty] * 3)), twenty + " " + twenty)
        self.assertLessEqual(len(pings.first_paragraph(" ".join([twenty] * 3)).split()), pings.PARAGRAPH_WORDS)
        # A sentence that would pass the bound ends it, even when a short one comes after.
        eleven = "Then eleven words go well past the bound of fifty here."
        self.assertEqual(pings.first_paragraph(" ".join([twenty, twenty, eleven, "Short."])), twenty + " " + twenty)
        # A lead-in at the end says nothing alone: the paragraph ends before it.
        self.assertEqual(pings.first_paragraph("I pulled main. Here is what changed:\n\n- The cache"), "I pulled main.")

    def test_the_question_comes_with_the_sentences_of_its_paragraph(self):
        # "Want it?" alone says nothing: the sentences before it in its paragraph say what it offers.
        reply = ("The guide is done.\n\nI can also write a short Japanese guide for the trial. Want it?")
        self.assertEqual(pings.ping_line("app", reply),
                         "App replied: The guide is done. I can also write a short Japanese guide for the trial. "
                         "Question: Want it?")
        # Only whole sentences from the start of the paragraph, while they and the question stay within the bound.
        twenty = " ".join(["Word"] + ["word"] * 18) + " end."
        self.assertEqual(pings.ping_line("app", "Done.\n\n" + " ".join([twenty, twenty, twenty]) + " Should I?"),
                         "App replied: Done. %s %s Question: Should I?" % (twenty, twenty))
        # A question that is a paragraph of its own is said alone, as is one the agent asked apart from its text.
        self.assertEqual(pings.ping_line("app", "Two options.\n\n- Ship\n- Wait\n\nWhich one?"),
                         "App replied: Two options. Question: Which one?")
        self.assertEqual(pings.ping_line("app", "Done.\n\nI can write a guide. Want it?", question="Ship it?"),
                         "App replied: Done. Question: Ship it?")

    def test_a_reply_of_one_paragraph_says_its_question_once(self):
        # The first paragraph stops before the question the reply ends on, which is said after "Question:".
        self.assertEqual(pings.ping_line("app", "It is fixed. The tests pass. Push it now?"),
                         "App replied: It is fixed. The tests pass. Question: Push it now?")
        # A lead-in that pulls in the paragraph of the question does not say its sentences twice.
        self.assertEqual(pings.ping_line("app", "Here is what I found:\n\nThe cache is stale. Should I clear it?"),
                         "App replied: Here is what I found: The cache is stale. Question: Should I clear it?")

    def test_a_reply_that_opens_with_a_list_or_a_lead_in(self):
        # The review's three shapes: an item ran into "Question", and a lead-in said nothing of the result. The
        # items of a list are said together, and a lead-in with what it leads to: "Ship now" alone sounded chosen.
        self.assertEqual(pings.ping_line("web app", "## What changed\n\n- Fixed the stream\n- Added a test\n\n"
                                                    "Push it now?"),
                         "Web app replied: Fixed the stream and Added a test. Question: Push it now?")
        self.assertEqual(pings.ping_line("web app", "Here is what I found:\n\n1. The cache is stale.\n"
                                                    "2. The key is wrong.\n\nWhich one first?"),
                         "Web app replied: Here is what I found: The cache is stale and The key is wrong. "
                         "Question: Which one first?")
        self.assertEqual(pings.ping_line("web app", "Two options:\n\n- Ship now\n- Wait"),
                         "Web app replied: Two options: Ship now and Wait.")
        self.assertEqual(pings.first_paragraph("Three ways:\n\n- Red\n- Green\n- Blue\n- Gray"),
                         "Three ways: Red, Green and Blue.")
        self.assertEqual(pings.first_paragraph("Run these:\n\n- npm test\n- make"), "Run these: npm test and make.")
        self.assertEqual(pings.first_paragraph("Here is what I found:\n\nThe cache is stale. The key is too.\n\nOK?"),
                         "Here is what I found: The cache is stale.")
        self.assertEqual(pings.first_paragraph("Done:"), "Done.")
        self.assertEqual(pings.first_paragraph("I looked at three things: the cache, the key and the queue.\n\n"
                                              "- One"), "I looked at three things: the cache, the key and the queue.")
        self.assertLessEqual(len(pings.first_paragraph("Lead in:\n\n" + "word " * 80).split()), pings.SENTENCE_WORDS)
        long_items = "".join("- %s\n" % ("item%d " % number * 15).strip() for number in range(3))
        self.assertEqual(pings.first_paragraph("Lead in:\n\n" + long_items), "Lead in: " + ("item0 " * 15).strip()
                         + " and " + ("item1 " * 15).strip() + ".")

    def test_a_lead_in_before_the_question_the_reply_ends_on_says_it_once(self):
        # The skeptic's shape: the closing question was joined to the lead-in and said again after "Question:".
        self.assertEqual(pings.ping_line("web app", "I need one decision:\n\nShould I delete the old worktrees?"),
                         "Web app replied: I need one decision. Question: Should I delete the old worktrees?")
        self.assertEqual(pings.ping_line("web app", "One question before I go on:\n\nShould I push to main?"),
                         "Web app replied: One question before I go on. Question: Should I push to main?")
        # A first sentence that ends with the question the agent asked apart says it already.
        self.assertEqual(pings.ping_line("web app", "I need one decision: should I delete the old worktrees?",
                                         question="Should I delete the old worktrees?"),
                         "Web app replied: I need one decision: should I delete the old worktrees?")
        # ...but one that only ends with the same word is no question said.
        self.assertEqual(pings.ping_line("web app", "Nobody knows why.", question="Why?"),
                         "Web app replied: Nobody knows why. Question: Why?")

    def test_bold_that_stands_as_a_heading_or_a_lead_in(self):
        # The skeptic's shapes: a bold lead-in was said as "What changed:." and a bold heading as the sentence.
        self.assertEqual(pings.ping_line("web app", "**What changed:**\n\n- Fixed the stream\n- Added a test\n\n"
                                                    "Push it now?"),
                         "Web app replied: Fixed the stream and Added a test. Question: Push it now?")
        self.assertEqual(pings.ping_line("web app", "**Summary**\n\n- Fixed the stream\n- Added a test"),
                         "Web app replied: Fixed the stream and Added a test.")
        self.assertEqual(pings.first_paragraph("__Next steps__:\n\nPush the branch."), "Push the branch.")
        # A sentence in bold is a sentence, and a lead-in with some of it in bold still leads in.
        self.assertEqual(pings.first_paragraph("**Done.**\n\nThe rest is below."), "**Done.**")
        self.assertEqual(pings.first_paragraph("Here is **what I found**:\n\n- The cache is stale"),
                         "Here is **what I found**: The cache is stale.")
        self.assertEqual(pings.first_paragraph("- **Fixed:**"), "**Fixed**.")
        self.assertEqual(pings.first_paragraph("- **Fixed the stream.**\n- **Added a test.**"),
                         "**Fixed the stream** and **Added a test**.")
        # A question in bold that ends the reply is still the question it ends on.
        self.assertEqual(pings.ending_question("Done.\n\n**Push it now?**"), "**Push it now?**")
        self.assertEqual(pings.ending_question("Push it now?\n\n**Next steps**\n\n- Tag the release"), "Push it now?")

    def test_the_question_a_reply_ends_on(self):
        self.assertEqual(pings.ending_question("It is fixed. Push it now?"), "Push it now?")
        self.assertEqual(pings.ending_question("It is fixed. **Push it now?**"), "**Push it now?**")
        self.assertEqual(pings.ending_question("Which one?\n\n1. This one\n2. That one"), "Which one?")
        self.assertEqual(pings.ending_question("Is it fixed? Yes, it is."), "")
        self.assertEqual(pings.ending_question("Push it?\n\nI will wait."), "")
        self.assertEqual(pings.ending_question(""), "")

    def test_the_line_of_a_ping(self):
        self.assertEqual(pings.ping_line("voice companion engine", "The stream bug is fixed. Push it now?"),
                         "Voice companion engine replied: The stream bug is fixed. Question: Push it now?")
        # What waits for the user apart from the text comes first; a one-sentence question is said once.
        self.assertEqual(pings.ping_line("app", "Done. Anything else?", question="Ship it today?"),
                         "App replied: Done. Question: Ship it today?")
        self.assertEqual(pings.ping_line("app", "Push it now?"), "App replied: Push it now?")
        self.assertEqual(pings.ping_line("app", "```\ndiff\n```"), "App finished.")
        self.assertEqual(pings.ping_line("iOS tools", "Done."), "iOS tools replied: Done.")

    def test_names(self):
        self.assertEqual(pings.folder_words("/Users/me/dev/voice-companion-engine/"), "voice companion engine")
        self.assertEqual(pings.folder_words("/work/myApp_v2.web"), "my App v2 web")
        self.assertEqual(pings.folder_words(None), "")
        self.assertEqual(pings.short_name("  Ping   mode\n"), "Ping mode")
        long_title = "Build ping mode, the session rule and the status on next for the voice companion"
        self.assertEqual(pings.short_name(long_title), "Build ping mode, the session rule and the status on next for")
        self.assertLessEqual(len(pings.short_name("x" * 100)), pings.NAME_CHARS)

    def test_the_lines_of_what_waits_are_the_prompt_lines_after_the_name(self):
        # The line itself is the prompt line's (prompts.py); another session's line has its name first.
        from vc_agents import prompts
        ask = {"questions": [{"question": "Which name?"}, {"question": "Which color?"}]}
        self.assertEqual(prompts.dialog_line("AskUserQuestion", ask), "Question: Which name?\n\nQuestion: Which color?")
        self.assertEqual(prompts.dialog_line("ExitPlanMode", {"plan": "..."}), "A plan waits for approval.")
        self.assertIsNone(prompts.dialog_line("Bash", {"command": "ls"}))
        self.assertEqual(prompts.approval_for_notification("Claude needs your permission to use Bash"),
                         "Approval needed: run a command.")
        self.assertEqual(prompts.form_line("form"), "A tool asks you to fill in a form.")
        self.assertEqual(pings.elsewhere("app", "Approval needed: run the tests."),
                         "App waits for you. Approval needed: run the tests.")
        # A question in a ping is one line, however the reply wrapped it.
        self.assertEqual(pings.ping_line("app", "Done.", question="Ship it\ntoday?"),
                         "App replied: Done. Question: Ship it today?")


class TitleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(base.clean_tmp, self.tmp)
        self.path = os.path.join(self.tmp.name, "t.jsonl")

    def write(self, *records, filler=0):
        with open(self.path, "a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record) + "\n")
            for number in range(filler):
                handle.write(json.dumps({"type": "assistant", "uuid": "a%d" % number, "text": "x" * 200}) + "\n")

    def test_the_last_title_wins_whatever_its_kind(self):
        self.write({"type": "custom-title", "customTitle": "First name"}, filler=10)
        self.assertEqual(sessions.transcript_title(self.path), "First name")
        self.write({"type": "agent-name", "agentName": "Second name"}, filler=3)
        self.assertEqual(sessions.transcript_title(self.path), "Second name")
        self.write({"type": "custom-title", "customTitle": "  Third name "})
        self.assertEqual(sessions.transcript_title(self.path), "Third name")

    def test_the_title_claude_code_made_when_nobody_named_the_session(self):
        # Terminal and VS Code sessions have only Claude Code's own titles; a name somebody gave wins over them.
        self.write({"type": "ai-title", "aiTitle": "Old title"}, {"type": "ai-title", "aiTitle": "Fix the stream bug"},
                   filler=10)
        self.assertEqual(sessions.transcript_title(self.path), "Fix the stream bug")
        self.write({"type": "custom-title", "customTitle": "Stream"}, filler=3)
        self.write({"type": "ai-title", "aiTitle": "A later made-up title"}, filler=3)
        self.assertEqual(sessions.transcript_title(self.path), "Stream")

    def test_both_titles_are_found(self):
        self.write({"type": "ai-title", "aiTitle": "Fix the stream bug"}, filler=3)
        self.assertEqual(sessions.transcript_titles(self.path), ("", "Fix the stream bug"))
        self.write({"type": "custom-title", "customTitle": "Stream"}, filler=3)
        self.assertEqual(sessions.transcript_titles(self.path), ("Stream", ""))  # the search stops at the name
        self.write({"type": "ai-title", "aiTitle": "Stream fixes"}, filler=3)
        self.assertEqual(sessions.transcript_titles(self.path), ("Stream", "Stream fixes"))
        self.assertEqual(sessions.transcript_titles(os.path.join(self.tmp.name, "missing.jsonl")), ("", ""))

    def test_a_title_across_the_edge_of_a_chunk_is_found(self):
        self.write({"type": "custom-title", "customTitle": "Edge"}, filler=3000)  # some 700 kB after it
        self.assertEqual(sessions.transcript_title(self.path), "Edge")

    def test_only_the_end_is_searched_and_no_file_is_no_title(self):
        self.write({"type": "custom-title", "customTitle": "Far back"}, filler=3000)
        self.assertEqual(sessions.transcript_title(self.path, limit=64 * 1024), "")
        self.assertEqual(sessions.transcript_title(os.path.join(self.tmp.name, "missing.jsonl")), "")
        self.assertEqual(sessions.transcript_title(None), "")


class StepTest(unittest.TestCase):
    def test_the_words_of_a_step(self):
        # The step lines of the rung of steps (steps.starts), as the record keeps them for Next.
        self.assertEqual(sessions.step_words("Bash", {"command": "make", "description": "Run the unit tests"}),
                         "Running the unit tests.")
        self.assertEqual(sessions.step_words("Read", {"file_path": "/a/b.py"}), "Reading.")
        self.assertEqual(sessions.step_words("Write", {"file_path": "/a/b.py"}), "Writing.")
        self.assertEqual(sessions.step_words("Edit", {"file_path": "/a/b.py"}), "Editing.")
        self.assertEqual(sessions.step_words("WebSearch", {"query": "python timeout"}),
                         "Searching the web for python timeout.")
        self.assertEqual(sessions.step_words("mcp__server__thing", {}), "Using a tool.")
        # A call that says nothing new of the work leaves the last step as it was. A step of a task list needs
        # the list before the call: step_hook.py writes it (sessions.note_step).
        for name in ("TodoWrite", "mcp__ccd_turn__update_plan", "mcp__ccd_turn__wrap_up", "AskUserQuestion"):
            self.assertEqual(sessions.step_words(name, {}), "", name)
        self.assertEqual(sessions.step_words("TodoWrite", {"todos": [
            {"content": "Fix it", "activeForm": "Fixing the cookie check", "status": "in_progress"}]}), "")


class PromptOriginTest(unittest.TestCase):
    """Which prompts the user typed: only those move the voice ()."""

    def test_a_prompt_nobody_typed(self):
        for prompt in ("<task-notification>\n<task-id>a1</task-id>\n</task-notification>",
                       "[SYSTEM NOTIFICATION - NOT USER INPUT] A task finished.",
                       '  <teammate-message teammate_id="lead">Done.</teammate-message>',
                       "[Timer set by Claude at 10:00] Check the build.",
                       'Another Claude session sent a message:\n<agent-message from="a1">[Subagent hand-back] Done.'
                       '</agent-message>',
                       'Another Claude session sent a message:\n<cross-session-message from="local_1" '
                       'from-name="Docs">Ready.</cross-session-message>',
                       "Wake-up after the five-hour usage limit: go on with the plan.",
                       "<system-reminder>A reminder and nothing else.</system-reminder>",
                       "", "   "):
            self.assertTrue(sessions.automated(prompt), prompt)

    def test_the_users_own_words_past_what_comes_before_them(self):
        for prompt in ("fix the bug",
                       '<pasted_content id="a1">\nTraceback: boom\n</pasted_content id="a1">\nwhy?',
                       "<system-reminder>The date is today.</system-reminder>\nWhat about commas?",
                       "<ide_selection>x = 1</ide_selection>\nexplain this",
                       "<< and >> together, can we?", "<= is the wrong sign", "[1] and [2] are the same?"):
            self.assertFalse(sessions.automated(prompt), prompt)
        self.assertEqual(sessions.typed("<ide_opened_file>a.py</ide_opened_file>\n push it "), "push it")

    def test_what_the_desktop_app_a_timer_or_a_loop_sends(self):
        # Decision 21: scheduled prompts and sessions the desktop app spawns or hands off never move the voice.
        for prompt in ("Background (from the session that started this one):\nThe user wants X.\n\nTask:\nFix it.",
                       "Task (from the session that started this one):\nFix the stream.",
                       "Continue the task you were in the middle of in this conversation - it was handed to you so "
                       "the user could keep talking in the original session. Remaining plan:\n\n- Fix the stream",
                       "<scheduled-task name=\"check-inbox\">\nSummarize the inbox.\n</scheduled-task>",
                       "This is an automated run of a scheduled task. The user is not present to answer questions.",
                       "[Hourly timer set by Claude for the night, not a message from the owner.] Check the runs.",
                       "[Timer set by Claude at 00:20, to look at the build] Look again.",
                       "# Autonomous loop check\n\nYou're being invoked on a timer while the user is away.",
                       "# Autonomous loop tick (dynamic pacing)\n\nRun the autonomous check.",
                       "# /loop tick — loop.md tasks\n\nWork the tasks.", "<<autonomous-loop-dynamic>>",
                       "<side-sessions-event>Two sessions finished.</side-sessions-event>",
                       "<ci-monitor-event>CI failed on main.</ci-monitor-event>",
                       "<local-command-stdout>Done</local-command-stdout>", "<command-name>/loop</command-name>",
                       "<webhook-payload>\n{}\n</webhook-payload>"):
            self.assertTrue(sessions.automated(prompt), prompt)

    def test_what_claude_code_sends_in_its_own_tags_now_and_later(self):
        # The skeptic's shapes, as Claude Code 2.1.331 writes them, and a tag it may add later: never the user's.
        for prompt in ("<tick>2026-11-29T10:00:00</tick>",
                       '<mcp-resource-update uri="file:///x">The resource changed.</mcp-resource-update>',
                       '<mcp-polling-update server="ci">Build 42 passed.</mcp-polling-update>',
                       "<remote-review>Review finished: 3 findings.</remote-review>",
                       "<remote-review-progress>Half done.</remote-review-progress>",
                       '<slack-ping channel="C1">New message</slack-ping>', "<slack-tag-message>hi</slack-tag-message>",
                       "<coordinator-relay>Do X</coordinator-relay>", '<relay from="coordinator" ts="1">Do Y</relay>',
                       "<fork-boilerplate>You are a fork</fork-boilerplate>", "<fork-source>x</fork-source>",
                       '<artifact-room-event artifact="abc">{"moved":1}</artifact-room-event>',
                       "<untrusted-widget-state>{}</untrusted-widget-state>",
                       '<event kind="deploy" at="2026-11-29T10:00:00Z">done</event>',
                       '<wake reason="external-event"><message from="x">hi</message></wake>',
                       "<user-memory-input>remember X</user-memory-input>",
                       "<github-webhook-activity>A push.</github-webhook-activity>",
                       "<subagent_hand_back>Done.</subagent_hand_back>",
                       "<a-tag-claude-code-adds-next-year>Something happened.</a-tag-claude-code-adds-next-year>",
                       # The opening of a message from a channel or a plugin, at once or while the agent worked.
                       'A message arrived from web-app:\n<channel source="web-app">Deploy done.</channel>\n\nIMPORTANT',
                       'A message arrived from ci while you were working:\n<channel source="ci">Red.</channel>',
                       # Another session, a peer and the coordinator while the agent worked; a bound conversation.
                       'Another Claude session sent a message while you were working:\n<agent-message from="a1">'
                       'Done.</agent-message>',
                       "A peer session sent a message while you were working:\nThe docs are ready.",
                       "The coordinator sent a message while you were working:\nStop after this step.",
                       "Activity was observed in the bound conversation:\nA message was edited.",
                       "Activity in the bound conversation, not a new message from a person and never approval for a "
                       "pending prompt:\n<thread>...</thread>",
                       "[TALK FROM A VOICE CALL - NOT USER INPUT]\nThe block below was said on a call."):
            self.assertTrue(sessions.automated(prompt), prompt)

    def test_a_message_that_starts_with_a_tag_of_its_own_is_the_users(self):
        # A tag of one word is the user's unless Claude Code uses it; so are pasted text and a typed shell command.
        for prompt in ("<div> is misaligned, fix it", "<Button> does not render on Safari, can you look?",
                       "<template> breaks the build", "<stdin>:1: SyntaxError: invalid syntax",
                       "<br/> tags are doubled", "<input> field loses focus", "<goal>ship it</goal> and test it",
                       '<pasted_content id="a1">\nboom\n</pasted_content id="a1">', "<bash-input>ls</bash-input>",
                       "A message arrived from the past, he said."):
            self.assertFalse(sessions.automated(prompt), prompt)

    def test_what_the_desktop_app_or_an_editor_puts_before_the_users_words(self):
        # A terminal's selection, an element picked in a preview, an attached issue: passed over; alone, no message.
        for context in ('<terminal name="zsh">$ make\nerror 2</terminal>',
                        "<terminal-selection>error 2</terminal-selection>",
                        "<launch-selected-element>button#ok</launch-selected-element>",
                        "<preview-annotation-context>The image is a screenshot.</preview-annotation-context>",
                        "<github_issue>\nIssue: #4\n</github_issue>",
                        "<uploaded_files><file>a.png</file></uploaded_files>",
                        "<ide_selection>x = 1</ide_selection>"):
            self.assertFalse(sessions.automated(context + "\nmake this blue"), context)
            self.assertEqual(sessions.typed(context + "\n make this blue "), "make this blue")
            self.assertTrue(sessions.automated(context), context)
        # A tag that only begins like one of them is not passed over.
        self.assertTrue(sessions.automated("<terminal-output>x</terminal-output>\nmake this blue"))


def env_for(tmp, **extra):
    env = dict(os.environ)
    for name in ("CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT", "VC_OFF", "CLAUDE_CODE_SESSION_ID"):
        env.pop(name, None)
    env.update(VC_HOME=os.path.join(tmp, "home"), VC_MEDIA="0", VC_SAY=os.path.join(tmp, "no-say"))
    env.update(extra)
    return env


class HookCase(unittest.TestCase):
    """The session "one" owns the voice; its controller is a stand-in that writes down what it is handed."""

    MODE = "read"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(base.clean_tmp, self.tmp)
        self.dir = self.tmp.name
        # Cleanups run last in, first out: what a hook starts in this home is stopped while its folder still exists.
        self.addCleanup(helpers.stop_controllers, self.dir)
        self.home = os.path.join(self.dir, "home")
        os.makedirs(self.home)
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as handle:
            json.dump({"mode": self.MODE, "ladder": "updates", "voice": "Samantha (English (US))"}, handle)
        open(os.path.join(self.home, "first-run"), "a").close()
        self.owner = recorder.Recorder(self.dir, "one")
        self.addCleanup(self.owner.stop)
        self.hook(START_HOOK, {"hook_event_name": "SessionStart", "session_id": "one", "source": "startup",
                               "cwd": "/work/alpha"})

    def hook(self, path, payload):
        done = subprocess.run([sys.executable, path], input=json.dumps(payload), text=True, capture_output=True,
                              env=env_for(self.dir), timeout=20)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done

    def stop(self, session, message, cwd="/work/voice-companion-engine", **extra):
        payload = {"hook_event_name": "Stop", "session_id": session, "cwd": cwd, "prompt_id": "p-" + message[:8],
                   "last_assistant_message": message}
        payload.update(extra)
        return self.hook(REPLY_HOOK, payload)

    def tool(self, session, name, tool_input, cwd="/work/voice-companion-engine", **extra):
        payload = {"hook_event_name": "PreToolUse", "session_id": session, "cwd": cwd, "tool_name": name,
                   "tool_input": tool_input, "prompt_id": "p1"}
        payload.update(extra)
        return self.hook(REPLY_HOOK, payload)

    def record(self, session):
        try:
            with open(os.path.join(self.home, "status", session + ".json"), encoding="utf-8") as handle:
                return json.load(handle)
        except OSError:
            return {}

    def call(self, code):
        """Run some Python against this test's home, and return what it printed."""
        script = "import sys; sys.path[:0] = [%r, %r]\n" % (ROOT, ENGINE) + code
        done = subprocess.run([sys.executable, "-c", script], env=env_for(self.dir), capture_output=True, text=True,
                              timeout=20)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def free(self, current=None):
        """Nobody has the voice, as after its session ended; the media keys follow `current`."""
        with open(os.path.join(self.home, "owner.json"), "w", encoding="utf-8") as handle:
            json.dump({"session": None, "released": time.time()}, handle)
        if current:
            with open(os.path.join(self.home, "current"), "w", encoding="utf-8") as handle:
                handle.write(current)

    def owner_now(self):
        with open(os.path.join(self.home, "owner.json"), encoding="utf-8") as handle:
            return json.load(handle).get("session")


class ElsewhereTest(HookCase):
    def test_a_session_without_the_voice_pings_at_its_stop_and_hands_its_reply_over(self):
        self.stop("two", "The stream bug is fixed. All tests pass.\n\nThe log is below.\n\nPush it now?")
        sent = self.owner.readings()[0]
        self.assertEqual(sent["kind"], kinds.PING)
        self.assertIn("Voice companion engine replied", sent["text"])
        self.assertIn("The stream bug is fixed.", sent["text"])
        self.assertIn("All tests pass.", sent["text"])  # the first paragraph
        self.assertIn("Push it now?", sent["text"])
        self.assertNotIn("The log is below", sent["text"])
        self.assertEqual(sent["reply"]["reading_id"], "reply-" + sent["reading_id"][len("ping-"):])
        self.assertIn("The log is below.", sent["reply"]["text"])
        # It did not take the voice, and no controller of its own was started.
        with open(os.path.join(self.home, "owner.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["session"], "one")
        self.assertFalse(os.path.exists(os.path.join(self.home, "control", "two.sock")))
        # A second Stop of the very same turn says nothing more.
        self.stop("two", "The stream bug is fixed. All tests pass.\n\nThe log is below.\n\nPush it now?")
        self.assertTrue(self.owner.no_more_readings(1, wait=1.0))

    def test_the_name_is_the_title_in_the_transcript_first(self):
        transcript = os.path.join(self.dir, "two.jsonl")
        with open(transcript, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "custom-title", "customTitle": "Ping mode build"}) + "\n")
        self.stop("two", "Done.", transcript_path=transcript)
        self.assertTrue(self.owner.readings()[0]["text"].startswith("Ping mode build replied"))
        self.assertEqual(self.record("two")["name"], "Ping mode build")

    def test_the_record_and_the_ping_use_claude_codes_title_and_the_hooks_title_comes_first(self):
        transcript = os.path.join(self.dir, "two.jsonl")
        with open(transcript, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "ai-title", "aiTitle": "Fix the stream bug"}) + "\n")
        # A prompt that starts a turn (here a task notice, so the voice stays) names the session as its ping will.
        notice = "<task-notification><status>completed</status></task-notification>"
        self.hook(START_HOOK, {"hook_event_name": "UserPromptSubmit", "session_id": "two", "prompt": notice,
                               "cwd": "/work/beta", "transcript_path": transcript})
        self.assertEqual(self.record("two")["name"], "Fix the stream bug")
        self.stop("two", "Done.", cwd="/work/beta", transcript_path=transcript)
        self.assertTrue(self.owner.readings()[0]["text"].startswith("Fix the stream bug replied"))
        self.assertEqual(self.record("two")["name"], "Fix the stream bug")
        # The title Claude Code hands the hook names the session before the title Claude Code made itself.
        self.assertEqual(self.call("from vc_agents.claude_code import sessions\n"
                                   "print(sessions.name('two', '/work/beta', %r, title='Stream work'))" % transcript),
                         "Stream work")

    def test_a_rename_in_the_transcript_wins_over_the_hooks_title_from_before(self):
        # A /rename shows in the transcript at once; the session_title a hook hands over can be the old name.
        transcript = os.path.join(self.dir, "two.jsonl")
        with open(transcript, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "custom-title", "customTitle": "Old name"}) + "\n")
            handle.write(json.dumps({"type": "custom-title", "customTitle": "Ping polish"}) + "\n")
            handle.write(json.dumps({"type": "ai-title", "aiTitle": "Fix the stream bug"}) + "\n")
        notice = "<task-notification><status>completed</status></task-notification>"
        self.hook(START_HOOK, {"hook_event_name": "UserPromptSubmit", "session_id": "two", "prompt": notice,
                               "cwd": "/work/beta", "transcript_path": transcript, "session_title": "Old name"})
        self.assertEqual(self.record("two")["name"], "Ping polish")
        self.stop("two", "Done.", cwd="/work/beta", transcript_path=transcript)
        self.assertTrue(self.owner.readings()[0]["text"].startswith("Ping polish replied"))
        self.assertEqual(self.record("two")["name"], "Ping polish")

    def test_a_session_in_the_home_folder_is_not_named_after_the_login(self):
        self.assertEqual(self.call("import os\nfrom vc_agents.claude_code import sessions\n"
                                   "print(sessions.name('two', os.path.expanduser('~')))"), "home folder")
        self.assertEqual(self.call("import os\nfrom vc_agents.claude_code import sessions\n"
                                   "print(sessions.name('two', os.path.expanduser('~') + '/'))"), "home folder")

    def test_a_question_kept_for_the_end_of_the_turn_follows_the_ping(self):
        self.tool("two", "mcp__ccd_turn__wrap_up", {"ask": "Ship it today?", "recap": "Done."},
                  mcp_server={"name": "ccd_turn", "source": "sdk"})
        self.assertTrue(self.owner.no_more_readings(0, wait=0.5))  # kept for the end of the turn
        self.stop("two", "The release is ready.", prompt_id="p1")  # that turn's end: its question belongs to it
        text = self.owner.readings()[0]["text"]
        self.assertIn("The release is ready.", text)
        self.assertIn("Question", text)
        self.assertIn("Ship it today?", text)
        self.assertEqual(self.record("two")["state"], "waiting")

    def test_a_question_in_another_session_is_said_at_once_after_its_name(self):
        self.tool("two", "AskUserQuestion", {"questions": [{"question": "Which name should it get?"}]})
        sent = self.owner.readings()[0]
        self.assertEqual(sent["kind"], kinds.PROMPT)
        self.assertIn("Voice companion engine waits for you.", sent["text"])
        self.assertIn("Which name should it get?", sent["text"])
        self.assertEqual((self.record("two")["state"], self.record("two")["waits"]),
                         ("waiting", "Question: Which name should it get?"))

    def test_an_update_of_another_session_is_never_read(self):
        transcript = os.path.join(self.dir, "two.jsonl")
        with open(transcript, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "user", "uuid": "u1", "message": {"content": "go"}}) + "\n")
            handle.write(json.dumps({"type": "assistant", "uuid": "a1",
                                     "message": {"content": [{"type": "text", "text": "Looking at it now."}]}}) + "\n")
        self.tool("two", "Bash", {"command": "make", "description": "Run the tests"}, transcript_path=transcript)
        self.assertTrue(self.owner.no_more_readings(0, wait=1.0))
        self.assertEqual((self.record("two")["state"], self.record("two")["step"]), ("working", "Running the tests."))

    def test_a_permission_in_another_session_is_said_through_the_owners_voice(self):
        self.hook(SESSION_HOOK, {"hook_event_name": "Notification", "session_id": "two", "cwd": "/work/beta",
                                 "notification_type": "permission_prompt",
                                 "message": "Claude needs your permission to use Bash"})
        sent = self.owner.readings()[0]
        self.assertEqual(sent["kind"], kinds.PROMPT)
        self.assertIn("Beta waits for you.", sent["text"])
        self.assertIn("Approval needed", sent["text"])
        self.assertEqual(self.record("two")["waits"], "Approval needed: run a command.")

    def test_a_permission_request_in_another_session_is_said_through_the_owners_voice_once(self):
        # The prompt line of the request (prompts.py), after the session's name; its notification adds nothing.
        self.hook(PROMPT_HOOK, {"hook_event_name": "PermissionRequest", "session_id": "two", "cwd": "/work/beta",
                                "tool_name": "Bash", "tool_input": {"command": "make test",
                                                                    "description": "Run the tests"}})
        sent = self.owner.readings()[0]
        self.assertEqual(sent["kind"], kinds.PROMPT)
        self.assertIn("Beta waits for you.", sent["text"])
        self.assertIn("run the tests", sent["text"])
        self.assertEqual((self.record("two")["state"], self.record("two")["waits"]),
                         ("waiting", "Approval needed: run the tests."))
        self.hook(SESSION_HOOK, {"hook_event_name": "Notification", "session_id": "two", "cwd": "/work/beta",
                                 "notification_type": "permission_prompt",
                                 "message": "Claude needs your permission to use Bash"})
        self.assertTrue(self.owner.no_more_readings(1, wait=1.0))
        self.assertFalse(os.path.exists(os.path.join(self.home, "control", "two.sock")))  # nothing of its own started

    def test_a_ping_names_the_session_it_speaks_for(self):
        # A newer ping of the same session takes the place of the one that waits (see the engine's controller).
        self.stop("two", "Done.")
        self.assertEqual(self.owner.readings()[0]["sender"], "two")

    def test_the_line_of_what_waits_in_another_session_names_it_too(self):
        # The owner's controller reads a line of another session in the voice of other sessions (`vc voice others`).
        self.hook(PROMPT_HOOK, {"hook_event_name": "PermissionRequest", "session_id": "two", "cwd": "/work/beta",
                                "tool_name": "Bash", "tool_input": {"command": "make test",
                                                                    "description": "Run the tests"}})
        sent = self.owner.readings()[0]
        self.assertEqual((sent["kind"], sent["sender"]), (kinds.PROMPT, "two"))

    def test_a_line_handed_over_keeps_the_session_it_speaks_for(self):
        # The voice moved here: a line the controller it left hands over is said here, still as the other session's.
        self.call("from vc_agents.claude_code import sessions\n"
                  "sessions._take_over('one', {'reading_id': 'p1', 'text': 'Beta waits for you.', 'kind': 'prompt',"
                  " 'language': 'en', 'voice': 'Samantha (English (US))', 'rate': 200, 'sender': 'two'}, {})\n"
                  "sessions._take_over('one', {'reading_id': 'p2', 'text': 'Gamma waits for you.', 'kind': 'prompt',"
                  " 'language': 'en', 'voice': 'Samantha (English (US))', 'rate': 200}, {})\n")
        first, second = self.owner.readings(2)
        self.assertEqual((first["reading_id"], first["kind"], first["sender"]), ("p1", "prompt", "two"))
        self.assertNotIn("sender", second)  # a line that named no session names none here either

    def test_nothing_is_handed_over_while_the_voice_is_off_and_the_record_is_still_written(self):
        open(os.path.join(self.home, "disabled"), "w").close()
        self.stop("two", "Done.")
        self.assertTrue(self.owner.no_more_readings(0, wait=1.0))
        self.assertEqual(self.record("two")["state"], "done")


class RelistTest(HookCase):
    def test_the_voice_moving_here_makes_the_list_this_session_s_latest_replies(self):
        other = recorder.Recorder(self.dir, "two", log="two.log")
        self.addCleanup(other.stop)
        path = os.path.join(self.dir, "two.jsonl")
        events = [{"type": "user", "message": {"content": "First question?"}},
                  {"type": "assistant", "message": {"id": "m1", "content": [{"type": "text", "text": "Working."}]}},
                  {"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": "First answer."}]}},
                  {"type": "user", "message": {"content": "Second question?"}},
                  {"type": "assistant", "isSidechain": True,
                   "message": {"id": "h1", "content": [{"type": "text", "text": "A helper's words."}]}},
                  {"type": "assistant", "message": {"id": "m3", "content": [{"type": "text", "text": "Second answer."}]}}]
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(event) for event in events) + "\n")
        self.hook(START_HOOK, {"hook_event_name": "UserPromptSubmit", "session_id": "two", "prompt": "Next one.",
                               "cwd": "/work/beta", "transcript_path": path})
        sent = other.commands("list")[0]
        self.assertEqual([reading["text"] for reading in sent["readings"]], ["First answer.", "Second answer."])


class ComeHereTest(HookCase):
    """The voice goes where the user acts: an answer to what waited in a session, and `/vc stay`."""

    def test_an_answered_permission_brings_the_voice_to_that_session(self):
        self.hook(PROMPT_HOOK, {"hook_event_name": "PermissionRequest", "session_id": "two", "cwd": "/work/beta",
                                "tool_name": "Bash", "tool_input": {"command": "make test"}})
        self.assertEqual(self.owner_now(), "one")
        self.hook(STEP_HOOK, {"hook_event_name": "PostToolUse", "session_id": "two", "cwd": "/work/beta",
                              "tool_name": "Bash", "tool_input": {"command": "make test"}})
        self.assertEqual(self.owner_now(), "two")

    def test_a_tool_that_waited_for_nobody_leaves_the_voice_where_it_is(self):
        self.hook(STEP_HOOK, {"hook_event_name": "PostToolUse", "session_id": "two", "cwd": "/work/beta",
                              "tool_name": "Read", "tool_input": {"file_path": "a.py"}})
        self.assertEqual(self.owner_now(), "one")

    def typed(self, session, line, cwd="/work/beta"):
        done = self.hook(START_HOOK, {"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": line,
                                      "cwd": cwd})
        return json.loads(done.stdout)["reason"]

    def message(self, session, cwd="/work/gamma"):
        self.hook(START_HOOK, {"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": "Go on.",
                               "cwd": cwd})

    def test_vc_stay_holds_the_voice_until_vc_follow(self):
        self.assertIn("stays in this session", self.typed("two", "/vc stay"))
        self.assertEqual(self.owner_now(), "two")
        # Neither a message nor an answer elsewhere takes it now.
        self.message("three")
        self.hook(PROMPT_HOOK, {"hook_event_name": "PermissionRequest", "session_id": "three", "cwd": "/work/gamma",
                                "tool_name": "Bash", "tool_input": {"command": "make test"}})
        self.hook(STEP_HOOK, {"hook_event_name": "PostToolUse", "session_id": "three", "cwd": "/work/gamma",
                              "tool_name": "Bash", "tool_input": {"command": "make test"}})
        self.assertEqual(self.owner_now(), "two")
        # `stay` in another session moves the hold there; `follow` ends it, in any session.
        self.typed("one", "/vc stay", cwd="/work/alpha")
        self.assertEqual(self.owner_now(), "one")
        self.assertIn("follows you again", self.typed("three", "/vc follow", cwd="/work/gamma"))
        self.message("three")
        self.assertEqual(self.owner_now(), "three")

    def test_the_old_names_here_and_free_still_work(self):
        self.assertIn("stays in this session", self.typed("two", "/vc here"))
        self.assertEqual(self.owner_now(), "two")
        self.assertIn("Type /vc follow to let it follow you again", self.typed("two", "/vc here"))
        self.assertIn("follows you again", self.typed("three", "/vc free", cwd="/work/gamma"))
        self.message("three")
        self.assertEqual(self.owner_now(), "three")

    def test_a_hold_whose_session_lost_the_voice_holds_nothing(self):
        self.typed("two", "/vc here")
        with open(os.path.join(self.home, "pinned.json"), "w", encoding="utf-8") as handle:
            json.dump({"session": "gone"}, handle)  # as after the session ended, or /clear made a new one
        self.message("three")
        self.assertEqual(self.owner_now(), "three")


class NobodyHasTheVoiceTest(HookCase):
    """A session never takes the voice by speaking: only the user's message moves it (the fact sheet's trap)."""

    def voice_for(self, session):
        return self.call("from vc_agents.claude_code import sessions\nprint(sessions.voice_for(%r))" % session)

    def test_the_voice_a_session_speaks_through(self):
        self.assertEqual(self.voice_for("two"), "one")  # the owner's
        self.free(current="one")
        self.assertEqual(self.voice_for("two"), "one")  # nobody's: the one the keys follow, which answers
        self.free(current="gone")
        self.assertEqual(self.voice_for("two"), "two")  # else its own
        self.free(current="two")
        self.assertEqual(self.voice_for("two"), "two")

    def test_a_stop_while_nobody_has_the_voice_pings_and_takes_nothing(self):
        self.free(current="one")
        self.stop("two", "The stream bug is fixed. All tests pass.")
        sent = self.owner.readings()[0]
        self.assertEqual(sent["kind"], kinds.PING)
        self.assertIn("Voice companion engine replied", sent["text"])
        self.assertIn("All tests pass.", sent["reply"]["text"])
        self.assertIsNone(self.owner_now())
        # A question that waits there is said the same way, and takes nothing either.
        self.tool("two", "AskUserQuestion", {"questions": [{"question": "Which name should it get?"}]})
        self.assertIn("Voice companion engine waits for you.", self.owner.readings(2)[1]["text"])
        self.assertIsNone(self.owner_now())

    def test_the_owners_own_stop_still_reads_its_reply(self):
        self.stop("one", "Mine is done. Every word of it.", cwd="/work/alpha")
        sent = self.owner.readings()[0]
        self.assertEqual((sent["kind"], self.owner_now()), (kinds.FINAL, "one"))
        self.assertIn("Every word of it.", sent["text"])


class PingModeTest(HookCase):
    MODE = "ping"

    def test_the_owners_own_turn_ends_with_a_ping_and_no_update_is_read(self):
        transcript = os.path.join(self.dir, "one.jsonl")
        with open(transcript, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "user", "uuid": "u1", "message": {"content": "go"}}) + "\n")
            handle.write(json.dumps({"type": "assistant", "uuid": "a1",
                                     "message": {"content": [{"type": "text", "text": "Looking at it now."}]}}) + "\n")
        self.tool("one", "Bash", {"command": "make", "description": "Run the tests"}, cwd="/work/alpha",
                  transcript_path=transcript)
        self.assertTrue(self.owner.no_more_readings(0, wait=1.0))
        self.stop("one", "It works now.\n\nThe details are below.", cwd="/work/alpha")
        sent = self.owner.readings()[0]
        self.assertEqual(sent["kind"], kinds.PING)
        self.assertIn("Alpha replied", sent["text"])
        self.assertNotIn("The details are below", sent["text"])
        self.assertIn("The details are below.", sent["reply"]["text"])

    def test_the_ping_stays_short_and_the_reply_it_carries_has_the_choices(self):
        # A ping is short, between other readings, for a listener away from the screen: who is done and what they
        # ask. The choices of the question's reply buttons come with the reply that Play reads, after its question.
        self.tool("one", "mcp__ccd_turn__wrap_up", {"recap": "Planned.", "ask": "Read the choices aloud?",
                                                    "actions": [{"label": "Yes, read them"}, {"label": "Not now"}]},
                  cwd="/work/alpha")
        self.stop("one", "The spoken choices are planned.", cwd="/work/alpha", prompt_id="p1")
        sent = self.owner.readings()[0]
        self.assertEqual(sent["kind"], kinds.PING)
        self.assertIn("Alpha replied", sent["text"])
        self.assertTrue(sent["text"].endswith("Read the choices aloud?"), sent["text"])
        self.assertNotIn("Choices", sent["text"])
        reply = " ".join(re.sub(r"\[\[[^\]]*\]\]", " ", sent["reply"]["text"]).split())
        self.assertTrue(reply.endswith("Question, Read the choices aloud? Choices, yes read them, or not now."), reply)

    def test_a_question_is_still_said_at_once(self):
        self.tool("one", "AskUserQuestion", {"questions": [{"question": "Which name should it get?"}]},
                  cwd="/work/alpha")
        sent = self.owner.readings()[0]
        self.assertEqual(sent["kind"], kinds.PROMPT)
        self.assertIn("Which name should it get?", sent["text"])


class RecordTest(HookCase):
    def test_the_record_follows_the_turn_and_goes_with_the_session(self):
        before = time.time()
        self.hook(START_HOOK, {"hook_event_name": "UserPromptSubmit", "session_id": "two", "prompt": "go",
                               "cwd": "/work/beta"})
        record = self.record("two")
        self.assertEqual((record["state"], record["name"]), ("working", "beta"))
        self.assertGreaterEqual(record["since"], before - 1)
        self.tool("two", "Read", {"file_path": "/work/beta/a.py"}, cwd="/work/beta")
        self.assertEqual(self.record("two")["step"], "Reading.")
        self.tool("two", "TodoWrite", {"todos": []}, cwd="/work/beta")
        self.assertEqual(self.record("two")["step"], "Reading.")  # nothing new of the work
        self.stop("two", "Done. Shall I push?", cwd="/work/beta")
        record = self.record("two")
        self.assertEqual((record["state"], record["waits"]), ("waiting", "Question: Shall I push?"))
        self.assertNotIn("step", record)
        self.stop("two", "All done.", cwd="/work/beta", prompt_id="p2")
        self.assertEqual(self.record("two")["state"], "done")
        self.assertNotIn("waits", self.record("two"))
        self.hook(SESSION_HOOK, {"hook_event_name": "SessionEnd", "session_id": "two", "reason": "other"})
        self.assertEqual(self.record("two"), {})

    def test_a_call_that_ends_after_a_wait_works_again(self):
        # What step_hook.py calls at PostToolUse once the build items meet: a wait that was answered is over.
        self.tool("two", "AskUserQuestion", {"questions": [{"question": "Which one?"}]})
        self.assertEqual(self.record("two")["state"], "waiting")
        self.call("from vc_agents.claude_code import sessions\nsessions.note_tool_done('two')")
        self.assertEqual(self.record("two")["state"], "working")
        self.assertNotIn("waits", self.record("two"))
        self.stop("two", "All done.")
        self.call("from vc_agents.claude_code import sessions\nsessions.note_tool_done('two')")
        self.assertEqual(self.record("two")["state"], "done")

    def test_a_record_holds_no_reply(self):
        self.stop("two", "The secret plan is ready. It has many words in it.")
        with open(os.path.join(self.home, "status", "two.json"), encoding="utf-8") as handle:
            self.assertNotIn("secret plan", handle.read())


class ScheduledTest(HookCase):
    """A prompt a scheduling tool set fires as plain text, with no `source`: it never moves the voice (decision 21).

    It counts where it fires: a timer and a wake-up in the session that set them, a timer saved with
    the project in that folder. The user who types the same words anywhere else is heard.
    """

    def prompt(self, session, text, cwd="/work/beta"):
        self.hook(START_HOOK, {"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": text,
                               "cwd": cwd})

    def kept(self):
        try:
            with open(os.path.join(self.home, "scheduled.json"), encoding="utf-8") as handle:
                return json.load(handle)["kept"]
        except OSError:
            return []

    def change_kept(self, code):
        """Run `code` on each kept prompt (`entry`, with `now`), as time passing would change them."""
        self.call("import json, os, time\npath = os.path.join(os.environ['VC_HOME'], 'scheduled.json')\n"
                  "kept = json.load(open(path)); now = time.time()\nfor entry in kept['kept']:\n    "
                  + code + "\njson.dump(kept, open(path, 'w'))")

    def test_a_loop_or_a_timer_that_fires_never_moves_the_voice(self):
        self.tool("two", "CronCreate", {"cron": "*/5 * * * *", "prompt": "check CI", "recurring": True})
        self.tool("two", "ScheduleWakeup", {"delaySeconds": 60, "reason": "CI is slow",
                                            "prompt": "/loop babysit the PRs"})
        for text in ("check CI", "  check   CI\n", "/loop babysit the PRs"):
            self.prompt("two", text)
            self.assertEqual(self.owner_now(), "one", text)
        # A task of the desktop app runs in a session of its own, in its tag and with its notice.
        self.prompt("three", '<scheduled-task name="inbox" file="/u/.claude/scheduled-tasks/inbox/SKILL.md">\n'
                             "This is an automated run of a scheduled task. The user is not present.\n\n"
                             "Summarize the inbox\n</scheduled-task>")
        self.assertEqual(self.owner_now(), "one")
        # The user's own message still moves it, and nothing of the prompts is kept in words.
        self.prompt("two", "check CI and the docs")
        self.assertEqual(self.owner_now(), "two")
        with open(os.path.join(self.home, "scheduled.json"), encoding="utf-8") as handle:
            self.assertNotIn("check", handle.read())

    def test_the_users_words_in_another_session_neither_count_nor_keep_a_timer(self):
        # The skeptic's trap: a /loop in session two runs "continue"; the user types "continue" in session three.
        self.tool("two", "CronCreate", {"cron": "*/30 * * * *", "prompt": "continue"})
        before = self.kept()
        self.prompt("three", "continue", cwd="/work/gamma")
        self.assertEqual(self.owner_now(), "three")
        self.assertEqual(self.kept(), before)  # nothing renewed, nothing written
        self.prompt("two", "continue")
        self.assertEqual(self.owner_now(), "three")  # in its own session it is the loop that fires

    def test_a_loop_that_stopped_or_a_session_that_ended_gives_its_words_back(self):
        self.tool("two", "CronCreate", {"cron": "7 * * * *", "prompt": "check the queue"})
        self.tool("two", "CronCreate", {"cron": "7 9 * * 1", "prompt": "write the weekly report"})
        # The end of a turn lists what will wake the session: the weekly one was stopped meanwhile.
        self.stop("two", "Done.", session_crons=[
            {"id": "a1", "schedule": "7 * * * *", "recurring": True, "prompt": "check the queue"}])
        self.prompt("two", "check the queue")
        self.assertEqual(self.owner_now(), "one")
        self.prompt("two", "write the weekly report")
        self.assertEqual(self.owner_now(), "two")
        self.prompt("one", "back here", cwd="/work/alpha")
        # A timer counts for as long as Claude Code keeps a recurring job, and no longer.
        self.change_kept("entry['until'] = now - 1")
        self.prompt("two", "check the queue")
        self.assertEqual(self.owner_now(), "two")
        # The session ends: what it set ends with it.
        self.prompt("one", "back here again", cwd="/work/alpha")
        self.tool("two", "CronCreate", {"cron": "7 * * * *", "prompt": "check the queue"})
        self.hook(SESSION_HOOK, {"hook_event_name": "SessionEnd", "session_id": "two", "reason": "other"})
        self.assertEqual(self.kept(), [])

    def test_the_list_at_the_end_of_a_turn(self):
        # One a helper set, which no call of the main agent showed, is known from the list.
        self.stop("two", "Done.", session_crons=[
            {"id": "h1", "schedule": "*/10 * * * *", "recurring": True, "prompt": "poll the build"}])
        self.prompt("two", "poll the build")
        self.assertEqual(self.owner_now(), "one")
        # A list with a prompt cut short cannot tell what is gone: nothing is forgotten. Nor without a list.
        self.stop("two", "Done again.", session_crons=[
            {"id": "x", "schedule": "* * * * *", "recurring": True, "prompt": "y" * 1000 + "\u2026 [+20 chars]"}])
        self.stop("two", "Done once more.")
        self.prompt("two", "poll the build")
        self.assertEqual(self.owner_now(), "one")
        # An empty list: the loop stopped, and its words are the user's.
        self.stop("two", "It stopped.", session_crons=[])
        self.prompt("two", "poll the build")
        self.assertEqual(self.owner_now(), "two")

    def test_a_timer_saved_with_the_project_counts_in_a_later_session_of_that_folder(self):
        self.tool("two", "CronCreate", {"cron": "7 9 * * *", "prompt": "the morning report", "durable": True},
                  cwd="/work/beta")
        self.stop("two", "Set.", cwd="/work/beta", session_crons=[])  # not the session's own: the list keeps it
        self.hook(SESSION_HOOK, {"hook_event_name": "SessionEnd", "session_id": "two", "reason": "other"})
        self.prompt("three", "the morning report", cwd="/work/beta")  # after a restart, in the same project
        self.assertEqual(self.owner_now(), "one")
        self.prompt("four", "the morning report", cwd="/work/gamma")
        self.assertEqual(self.owner_now(), "four")

    def test_a_session_started_on_the_agents_brief_never_moves_the_voice(self):
        # A fork opens with the brief alone, at once or when the user starts it from its card (decision 21).
        brief = "Fix the flaky stream test in `tests/test_stream.py`; done when it passes ten runs in a row."
        self.tool("two", "mcp__ccd_session__start_session",
                  {"title": "Flaky stream test", "initiation": "own_initiative", "context": "fork", "prompt": brief})
        self.prompt("three", brief)
        self.assertEqual(self.owner_now(), "one")
        # It opens one session: the same words typed later, anywhere, are the user's.
        self.change_kept("entry['fired'] = now - %d" % (sessions.FIRED_FOR + 1))
        self.prompt("four", brief)
        self.assertEqual(self.owner_now(), "four")

    def test_a_wake_up_counts_only_when_it_is_due_and_in_its_session(self):
        # A wake-up fires once, when its delay is over: the user who types the same /loop before then is heard.
        self.tool("two", "ScheduleWakeup", {"delaySeconds": 1800, "reason": "a slow deploy",
                                            "prompt": "/loop watch the deploy"})
        self.prompt("two", "/loop watch the deploy")
        self.assertEqual(self.owner_now(), "two")
        self.prompt("one", "back here", cwd="/work/alpha")
        self.change_kept("entry['from'] = now - 1")  # it is due
        self.prompt("three", "/loop watch the deploy", cwd="/work/gamma")
        self.assertEqual(self.owner_now(), "three")
        self.prompt("two", "/loop watch the deploy")
        self.assertEqual(self.owner_now(), "three")
        # A delay that comes as text is the same delay.
        self.tool("four", "ScheduleWakeup", {"delaySeconds": "1800", "reason": "a slow build",
                                             "prompt": "/loop watch the build"})
        self.prompt("four", "/loop watch the build")
        self.assertEqual(self.owner_now(), "four")


class FailedTurnTest(HookCase):
    """A turn that ends on an API error fires StopFailure instead of Stop: the user hears that it stopped."""

    def failure(self, session, cwd="/work/voice-companion-engine"):
        return self.hook(STEP_HOOK, {"hook_event_name": "StopFailure", "session_id": session, "cwd": cwd,
                                     "prompt_id": "p9", "error": "rate_limit",
                                     "last_assistant_message": "API Error: Rate limit reached"})

    def test_another_session_pings_that_it_stopped_and_is_done(self):
        self.tool("two", "Bash", {"command": "make", "description": "Run the tests"})
        self.assertEqual(self.record("two")["state"], "working")
        self.failure("two")
        sent = self.owner.readings()[0]
        self.assertEqual(sent["kind"], kinds.PING)
        self.assertIn("Voice companion engine stopped on an error.", sent["text"])
        self.assertEqual(sent["sender"], "two")
        self.assertNotIn("Rate limit", sent["text"])
        self.assertEqual(self.record("two")["state"], "done")
        self.assertEqual(self.owner_now(), "one")

    def test_the_session_that_has_the_voice_says_it_at_once(self):
        self.failure("one", cwd="/work/alpha")
        sent = self.owner.readings()[0]
        self.assertEqual(sent["kind"], kinds.PROMPT)
        self.assertIn("Alpha stopped on an error.", sent["text"])
        self.assertEqual(self.record("one")["state"], "done")

    def test_nothing_is_said_while_the_voice_is_off(self):
        open(os.path.join(self.home, "disabled"), "w").close()
        self.failure("two")
        self.assertTrue(self.owner.no_more_readings(0, wait=1.0))
        self.assertEqual(self.record("two")["state"], "done")


class HelperWaitTest(HookCase):
    """A helper's permission waits for the user until that helper's call ends or it goes on (the review's finding)."""

    REQUEST = {"hook_event_name": "PermissionRequest", "session_id": "two", "cwd": "/work/beta", "agent_id": "h1",
               "tool_name": "Bash", "tool_input": {"command": "make app", "description": "Build the app"}}

    def after(self, agent_id, event="PostToolUse"):
        self.hook(STEP_HOOK, {"hook_event_name": event, "session_id": "two", "cwd": "/work/beta",
                              "agent_id": agent_id, "agent_type": "general-purpose", "tool_name": "Bash",
                              "tool_input": {"command": "make app"}})

    def test_an_approved_call_of_the_helper_ends_the_wait(self):
        self.hook(PROMPT_HOOK, self.REQUEST)
        self.assertEqual((self.record("two")["state"], self.record("two")["waits"]),
                         ("waiting", "Approval needed: build the app."))
        self.after("h2")  # another helper's call that ends answers nothing of it
        self.assertEqual(self.record("two")["state"], "waiting")
        self.after("h1")
        self.assertEqual(self.record("two")["state"], "working")
        self.assertNotIn("waits", self.record("two"))

    def test_a_denied_call_ends_the_wait_when_the_helper_goes_on_or_stops(self):
        self.hook(PROMPT_HOOK, self.REQUEST)
        self.tool("two", "Read", {"file_path": "/work/beta/a.py"}, cwd="/work/beta", agent_id="h1")
        self.assertEqual(self.record("two")["state"], "working")
        self.hook(PROMPT_HOOK, self.REQUEST)
        self.after("h1", event="SubagentStop")
        self.assertEqual(self.record("two")["state"], "working")

    def test_a_helper_at_work_or_a_long_call_that_ends_is_news(self):
        # Next says "No news for ..." of a session quiet for ten minutes (standing.QUIET), which a helper never is.
        self.tool("two", "Agent", {"description": "explore the auth module", "prompt": "Look at it."},
                  cwd="/work/beta")
        age = ("import json, os, time\npath = os.path.join(os.environ['VC_HOME'], 'status', 'two.json')\n"
               "record = json.load(open(path)); record['at'] = time.time() - 700\njson.dump(record, open(path, 'w'))")
        # The record is 11.7 minutes old; a fresh CI machine booted less than that ago would take it for
        # one from before its start and drop it, so the machine is made to look a week old first.
        line = ("import time\n"
                "from voice_companion import ownership, standing\n"
                "ownership.boot_time = lambda: time.time() - 7 * 24 * 3600\n"
                "print(standing.line('two'))")
        self.call(age)
        self.assertTrue(self.call(line).startswith("No news for"))
        self.tool("two", "Read", {"file_path": "/work/beta/a.py"}, cwd="/work/beta", agent_id="h1")
        self.assertTrue(self.call(line).startswith("Working for"), self.call(line))
        self.call(age)
        self.after(None)  # the main agent's own long call ends
        self.assertTrue(self.call(line).startswith("Working for"), self.call(line))
        # Written again at most once a minute, not at every call.
        at = self.record("two")["at"]
        self.after("h1")
        self.assertEqual(self.record("two")["at"], at)

    def test_the_notification_after_a_helpers_request_leaves_the_wait_to_that_helper(self):
        # The skeptic's path: with the voice off the request's line is not said, so the notification about six
        # seconds later is not taken for it. It names no helper, and the wait stayed stuck after the helper went on.
        open(os.path.join(self.home, "disabled"), "w").close()
        self.hook(PROMPT_HOOK, self.REQUEST)
        self.hook(SESSION_HOOK, {"hook_event_name": "Notification", "session_id": "two", "cwd": "/work/beta",
                                 "notification_type": "permission_prompt",
                                 "message": "Claude needs your permission to use Bash"})
        self.assertEqual((self.record("two")["state"], self.record("two").get("helper")), ("waiting", "h1"))
        self.after("h1")
        self.assertEqual(self.record("two")["state"], "working")
        # A notification that comes while nothing waits names nobody: any call of the main agent ends it.
        self.hook(SESSION_HOOK, {"hook_event_name": "Notification", "session_id": "two", "cwd": "/work/beta",
                                 "notification_type": "permission_prompt",
                                 "message": "Claude needs your permission to use Bash"})
        self.assertEqual((self.record("two")["state"], self.record("two").get("helper")), ("waiting", None))
        self.after(None)
        self.assertEqual(self.record("two")["state"], "working")

    def test_a_question_of_the_main_agent_outlasts_a_helpers_calls(self):
        self.tool("two", "AskUserQuestion", {"questions": [{"question": "Which one?"}]}, cwd="/work/beta")
        self.after("h1")
        self.tool("two", "Read", {"file_path": "/work/beta/a.py"}, cwd="/work/beta", agent_id="h1")
        self.assertEqual(self.record("two")["state"], "waiting")
        self.after(None)  # the main agent's call ends: the question was answered
        self.assertEqual(self.record("two")["state"], "working")


class MergeThroughTheControllerTest(unittest.TestCase):
    """Pings past three merge into one line, end to end: the hooks, and the controller of the vendored engine.

    The voice is a stand-in that writes down what it is asked to say, so nothing is heard.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        base.write_executable(os.path.join(self.dir, "say-stub"), base.STUB_SAY)
        self.log = os.path.join(self.dir, "say.log")
        base.write_config(self.dir)
        base.own(self.dir)

    def tearDown(self):
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def test_five_sessions_that_finish_are_three_pings_and_one_line(self):
        helpers.run(self.dir, "Stop", last_assistant_message="Mine is done. It has a second sentence.",
                    prompt_id="p0", sleep="0.6")
        base.wait_for(self.log, "Mine is done.")
        # Paused in its first sentence, the reply holds the voice: the pings wait, as they do for any pause.
        self.assertTrue(helpers.request(self.dir, base.SESSION, {"cmd": "pause"})["paused"])
        for number in range(1, 6):
            helpers.run(self.dir, "Stop", session="s%d" % number, cwd="/work/app-%d" % number,
                        last_assistant_message="Job %d is done.\n\nThe rest is on screen." % number,
                        prompt_id="q%d" % number)
        deadline = time.time() + 20
        while time.time() < deadline and helpers.request(self.dir, base.SESSION, {"cmd": "status"})["queue"] < 4:
            time.sleep(0.1)
        self.assertEqual(helpers.request(self.dir, base.SESSION, {"cmd": "status"})["queue"], 4)
        helpers.request(self.dir, base.SESSION, {"cmd": "resume"})
        base.wait_for(self.log, "Two more sessions finished.")
        said = " ".join(helpers.spoken(self.dir))
        self.assertEqual(said.count("replied"), 3, said)
        self.assertNotIn("The rest is on screen.", said)  # a ping is the first paragraph; Play reads the rest
        self.assertLess(said.index("It has a second sentence."), said.index("replied"))


if __name__ == "__main__":
    unittest.main()
