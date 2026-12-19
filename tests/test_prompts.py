#!/usr/bin/env python3
"""The prompt line: one spoken line for each thing that waits for the user, in every mode."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the hook launcher, and the
# engine's words it reads.
REACHES = ["bin", "vendor/voice_companion/themes"]
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]
import recorder  # noqa: E402
import test_hook as base  # noqa: E402
import transcript_events as notes  # noqa: E402
import test_reliability as helpers  # noqa: E402
from voice_companion import words  # noqa: E402
from vc_agents import kinds  # noqa: E402
from vc_agents import prompts  # noqa: E402

PROMPT_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "prompt_hook.py")
SESSION_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "session_hook.py")
STEP_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "step_hook.py")
# What the terminal's notifications say (Claude Code 2.1.331): they name no tool. The desktop app and VS Code say
# "Claude needs your permission to use <the tool>".
TERMINAL_PERMISSION = "Claude needs your permission"
TERMINAL_PLAN = "Claude Code needs your approval for the plan"
TERMINAL_SANDBOX = "A sandboxed command needs network access"
TERMINAL_PLAN_MODE = "Claude Code wants to enter plan mode"
# A dialog of the terminal that no hook announces, and that names no tool: it may open while a session rests.
TERMINAL_PEER_MESSAGE = "A message from another session needs your approval"
LAUNCHER = os.path.join(ROOT, "bin", "vc-hook")
CONFIRM_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "confirm_hook.py")
STUB_TOOL = "mcp__plugin_voice-companion_voice-companion__speak"
BASH = {"command": "pkill -f controller.py", "description": "Stop the old controller"}


def plain(text):
    """What a voice says, with its pauses left out."""
    return re.sub(r"\s+", " ", re.sub(r"\[\[slnc \d+\]\]", " ", text)).strip()


class AnotherLanguageTest(unittest.TestCase):
    """The plugin's own lines follow the session's language (sessions.use_language sets words.LANGUAGE)."""

    def setUp(self):
        from voice_companion import words
        self.addCleanup(setattr, words, "LANGUAGE", words.LANGUAGE)

    def test_the_approval_line_is_in_the_sessions_language(self):
        from voice_companion import words
        from vc_agents import prompts
        words.LANGUAGE = "ja"
        self.assertTrue(prompts.prompt_line("Bash", {"description": "run the tests"})
                        .startswith("許可が必要です："))
        words.LANGUAGE = "es"
        self.assertTrue(prompts.prompt_line("Bash", {"description": "run the tests"})
                        .startswith("Aprobación necesaria: "))
        words.LANGUAGE = "ru"  # no list of its own: English, as before
        self.assertTrue(prompts.prompt_line("Bash", {"description": "run the tests"})
                        .startswith("Approval needed: "))


class ActionTest(unittest.TestCase):
    """What a call does, in words: the agent's own description of a command, else the kind of work."""

    def test_a_description_is_the_agents_own_words_with_a_small_first_letter(self):
        self.assertEqual(prompts.described("Run the unit tests"), "run the unit tests")
        self.assertEqual(prompts.described("  Stop the old\n controller.  "), "stop the old controller.")
        self.assertEqual(prompts.described("run it already small"), "run it already small")

    def test_a_name_or_a_pronoun_keeps_its_capital(self):
        for text in ("SSH into the staging box", "GitHub login check", "iOS build", "I'll check the logs", "I am here"):
            self.assertEqual(prompts.described(text), text, text)
        self.assertEqual(prompts.described("Install React"), "install React")

    def test_no_description_is_none(self):
        for text in (None, "", "   \n ", 7, ["Run it"], {"a": 1}):
            self.assertEqual(prompts.described(text), "", repr(text))

    def test_a_shell_command_is_described_or_is_run_a_command(self):
        self.assertEqual(prompts.action_words("Bash", BASH), "stop the old controller")
        self.assertEqual(prompts.action_words("Bash", {"command": "ls"}), words.say("prompt.action_command"))
        self.assertEqual(prompts.action_words("Bash", {"command": "ls", "description": "  "}), "run a command")
        self.assertEqual(prompts.action_words("Bash", None), "run a command")

    def test_every_other_tool_is_the_kind_of_work_it_does(self):
        said = {name: prompts.action_words(name, {}) for name in
                ("Edit", "MultiEdit", "NotebookEdit", "Write", "WebFetch", "SandboxNetworkAccess", "Agent", "", None)}
        self.assertEqual({name: said[name] for name in ("Edit", "MultiEdit", "NotebookEdit")},
                         {name: "edit a file" for name in ("Edit", "MultiEdit", "NotebookEdit")})
        self.assertEqual((said["Write"], said["WebFetch"], said["SandboxNetworkAccess"]),
                         ("write a file", "open a web page", "connect to the network"))
        for name in ("Agent", "", None):
            self.assertEqual(said[name], "use a tool", repr(name))

    def test_the_tools_a_listener_meets_most_say_what_they_do(self):
        # "use a tool" told a listener who is not looking nothing of what to approve (the review of the night build).
        for name, action in (("Read", "read a file"), ("Grep", "search the files"), ("Glob", "search the files"),
                             ("WebSearch", "search the web"), ("EnterPlanMode", "start planning"),
                             ("Skill", "use a skill")):
            self.assertEqual(prompts.action_words(name, {"file_path": "/etc/hosts", "pattern": "x"}), action, name)

    def test_a_tool_of_a_tool_server_is_named_as_claude_code_shows_it(self):
        # Claude Code shows the last part of the name, with spaces for its underscores: "Create Issue".
        for name, action in (("mcp__github__create_issue", "use create issue"),
                             ("mcp__claude-in-chrome__tabs_context_mcp", "use tabs context mcp"),
                             ("mcp__1a59c906-04da-521d-bda7-7f71b9f9e01c__batch", "use batch"),
                             ("mcp__db__run__query", "use query")):
            self.assertEqual(prompts.action_words(name, {"sql": "select 1"}), action, name)
        # A name that cannot be said, or one that is not a tool server's, is the kind of work.
        for name in ("mcp__github__", "mcp__github__1234", "mcp__github", "mcp_github__create_issue", "github__x"):
            self.assertEqual(prompts.action_words(name, {}), "use a tool", name)

    def test_no_path_no_address_and_no_command_goes_into_a_line(self):
        calls = (("Bash", {"command": "rm -rf /tmp/build-cache"}),
                 ("Edit", {"file_path": "/Users/me/app/secret.py", "old_string": "OLDTEXT", "new_string": "NEWTEXT"}),
                 ("Write", {"file_path": "/Users/me/app/new.py", "content": "print('hi')"}),
                 ("WebFetch", {"url": "https://example.com/private", "prompt": "summarize"}),
                 ("mcp__db__run_query", {"sql": "select * from users"}))
        for name, data in calls:
            line = prompts.prompt_line(name, data)
            for value in data.values():
                self.assertNotIn(value, line, name)
            self.assertNotRegex(line, r"[/\\]|https?:|\.py|\.com", name)

    def test_every_word_comes_from_the_word_list_and_none_from_this_module(self):
        with open(os.path.join(ROOT, "vc_agents", "prompts.py"), encoding="utf-8") as handle:
            source = handle.read()
        code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
        code = re.sub(r'"""(?:.|\n)*?"""', "", code)
        for sentence in ("Approval needed", "Question:", "waits for approval", "run a command", "edit a file",
                         "write a file", "open a web page", "use a tool", "fill in a form", "connect to the network",
                         "read a file", "search the files", "search the web", "start planning", "use a skill"):
            self.assertNotIn(sentence, code, sentence)

    def test_a_theme_that_changes_the_lines_changes_what_is_said(self):
        # Every line is looked up when it is said, so the lines of a theme are the ones that come out.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        themes = os.path.join(tmp.name, "themes")
        for name in ("default", "movie"):
            os.makedirs(os.path.join(themes, name))
        shutil.copy(os.path.join(ENGINE, "voice_companion", "themes", "default", "en.json"),
                    os.path.join(themes, "default", "en.json"))
        with open(os.path.join(themes, "movie", "en.json"), "w", encoding="utf-8") as handle:
            json.dump({"prompt.plan": "Houston, we have a plan.", "prompt.action_tool": "do something"}, handle)
        for patch in (mock.patch.object(words, "THEMES", themes), mock.patch.object(words, "THEME", "movie")):
            patch.start()
            self.addCleanup(patch.stop)
        words.reload()
        self.addCleanup(words.reload)
        self.assertEqual(prompts.prompt_line("ExitPlanMode", {}), "Houston, we have a plan.")
        self.assertEqual(prompts.prompt_line("Agent", {}), "Approval needed: do something.")
        self.assertEqual(prompts.prompt_line("Write", {}), "Approval needed: write a file.")


class LineTest(unittest.TestCase):
    """The line for a tool call: the function a ping uses to say what you need to do."""

    def test_a_permission_is_the_approval_line(self):
        self.assertEqual(prompts.prompt_line("Bash", BASH), "Approval needed: stop the old controller.")
        # A description that ends a sentence of its own takes the place of the full stop after it.
        self.assertEqual(prompts.prompt_line("Bash", {"description": "Stop it now?"}), "Approval needed: stop it now?")
        self.assertEqual(prompts.prompt_line("Bash", {"description": "Stop it."}), "Approval needed: stop it.")
        self.assertEqual(prompts.prompt_line("Bash", {"command": "ls"}), "Approval needed: run a command.")
        self.assertEqual(prompts.prompt_line("Write", {"file_path": "/a.txt"}), "Approval needed: write a file.")
        self.assertEqual(prompts.prompt_line("mcp__x__y", {}), "Approval needed: use y.")
        self.assertEqual(prompts.prompt_line("mcp__github__create_issue", {}), "Approval needed: use create issue.")
        self.assertEqual(prompts.prompt_line(None, None), "Approval needed: use a tool.")

    def test_a_question_is_a_line_for_each_question_in_order_and_the_options_stay_on_the_screen(self):
        asked = {"questions": [
            {"question": "Which name should the project use?", "header": "Name",
             "options": [{"label": "Alpha", "description": "first"}, {"label": "Beta", "description": "second"}]},
            {"question": "  Which license?  ", "options": [{"label": "MIT"}], "multiSelect": False}]}
        line = prompts.prompt_line("AskUserQuestion", asked)
        self.assertEqual(line, "Question: Which name should the project use?\n\nQuestion: Which license?")
        for option in ("Alpha", "Beta", "MIT", "first", "Name"):
            self.assertNotIn(option, line)

    def test_a_question_with_nothing_to_ask_says_nothing(self):
        for data in ({"questions": []}, {"questions": [{"question": "  "}, {"header": "x"}, "text", None]},
                     {"questions": "Which name?"}, {}, None, "Which name?"):
            self.assertIsNone(prompts.prompt_line("AskUserQuestion", data), repr(data))

    def test_a_plan_is_one_line_whatever_the_plan_says(self):
        for data in ({"plan": "## Step one\n\nDo it.", "planFilePath": "/p/plan.md"}, {}, None):
            self.assertEqual(prompts.prompt_line("ExitPlanMode", data), "A plan waits for approval.")

    def test_a_form_and_an_address(self):
        self.assertEqual(prompts.form_line(), "A tool asks you to fill in a form.")
        self.assertEqual(prompts.form_line("form"), "A tool asks you to fill in a form.")
        self.assertEqual(prompts.form_line("url"), "A tool asks you to open a web page.")

    def test_only_a_dialog_has_a_line_of_its_own(self):
        self.assertIsNone(prompts.dialog_line("Bash", BASH))
        self.assertEqual(prompts.dialog_line("ExitPlanMode", {}), "A plan waits for approval.")

    def test_the_question_that_ends_a_turn(self):
        self.assertEqual(prompts.end_question("mcp__ccd_turn__wrap_up", {"ask": " Which fix first? "}), "Which fix first?")
        for name, data in (("mcp__ccd_turn__wrap_up", {"recap": "x"}), ("mcp__ccd_turn__wrap_up", {"ask": "  "}),
                           ("mcp__ccd_turn__wrap_up", {"ask": 5}), ("Bash", {"ask": "Which?"}), (None, None),
                           (["wrap_up"], {"ask": "Which?"})):
            self.assertIsNone(prompts.end_question(name, data), (name, data))
        self.assertEqual(prompts.question_line("Which fix first?"), "Question: Which fix first?")
        # The box itself, with a question or without: one without drops a question the box had earlier in the turn.
        self.assertTrue(prompts.next_step_box("mcp__ccd_turn__wrap_up"))
        for name in ("Bash", "mcp__ccd_turn__update_plan", None, ["wrap_up"]):
            self.assertFalse(prompts.next_step_box(name), name)

    def test_the_reply_buttons_under_that_question(self):
        # A click on a reply button sends its label as the user's message; an app action, such as commit, sends none.
        box = {"ask": "Skip the flaky test?", "actions": [
            {"label": " Yes, skip it "}, {"action": "commit", "label": "Commit"}, {"label": "Not now"},
            {"label": "Not now"}, {"label": "  "}, {"label": 5}, {"action": "merge"}, "Fix it", None]}
        self.assertEqual(prompts.end_replies("mcp__ccd_turn__wrap_up", box), ["Yes, skip it", "Not now"])
        # No question, no buttons: a box without one, one whose buttons are no list, or another tool.
        for name, data in (("mcp__ccd_turn__wrap_up", dict(box, ask=" ")), ("mcp__ccd_turn__wrap_up", {"ask": "Skip?"}),
                           ("mcp__ccd_turn__wrap_up", dict(box, actions={"label": "Yes"})), ("Bash", box),
                           (None, None)):
            self.assertEqual(prompts.end_replies(name, data), [], (name, data))

    def test_the_choices_of_those_buttons_in_one_line(self):
        # The owner's request of 2026-11-29: a listener hears what a click would answer without looking. The labels
        # are the agent's words, the last after "or", and an app action is never said, since it sends no label.
        box = {"ask": "Should the voice read the button choices aloud?",
               "actions": [{"label": "Yes, read them"}, {"action": "commit", "label": "Commit"}, {"label": "Not now"}]}
        replies = prompts.end_replies("mcp__ccd_turn__wrap_up", box)
        self.assertEqual(prompts.choices_line(replies), "Choices: yes read them, or not now.")
        self.assertEqual(prompts.choices_line(["Push it", "Wait for CI", "Not now"]),
                         "Choices: push it, wait for CI, or not now.")
        # Only the commas between the choices pause: a mark inside a label that the voice says as a pause would
        # make two choices of one, and the mark a label ends with is the line's own to put.
        self.assertEqual(prompts.choices_line(["Yes; push it.", "No — keep it!", "Later: maybe?", "Re-run it"]),
                         "Choices: yes push it, no keep it, later maybe, or re-run it.")
        self.assertEqual(prompts.choice_words("  Yes,\n read them.  "), "yes read them")
        self.assertEqual(prompts.choice_words("Pages 1,2 - 3"), "pages 1,2 3")  # a comma inside a number stays
        # A small first letter, as in a description, but a word with a capital inside, "I", or a first word of one
        # letter, which names an option more often than it is "a", keep their form.
        self.assertEqual(prompts.choices_line(["CI first", "I'll wait", "OK"]), "Choices: CI first, I'll wait, or OK.")
        self.assertEqual(prompts.choices_line(["A first", "B first"]), "Choices: A first, or B first.")
        # Marks the rulebook reads stay: "+1" and "-1" are two choices.
        self.assertEqual(prompts.choices_line(["+1", "-1"]), "Choices: +1, or -1.")
        # The words in brackets stay, without the brackets, which the rulebook says nothing of: they are often what
        # tells two choices apart. A sentence mark inside a label, said as a longer pause, goes as a comma does.
        self.assertEqual(prompts.choices_line(["Merge (squash)", "Merge [rebase]"]),
                         "Choices: merge squash, or merge rebase.")
        self.assertEqual(prompts.choices_line(["Yes! Do it", "Fix it. Then push", "Really? No"]),
                         "Choices: yes Do it, fix it Then push, or really No.")
        self.assertEqual(prompts.choice_words("Use e.g. this"), "use e.g. this")  # a full stop after one letter stays
        # One button alone is no choice: it would sound like the only answer, while the user may answer anything and
        # an app action may stand beside it. Nor are labels of nothing but marks, or labels that are one choice.
        for replies in ([], ["Not now"], ["Not now", "  ", "?!"], ["Yes, push", "Yes push"], None, "Not now",
                        ["👍", "👎"], ["Not now", "👍"]):
            self.assertEqual(prompts.choices_line(replies), "", replies)
        # A label with nothing a voice says is left out; and two that sound the same cannot be told apart by ear, so
        # then no line is said at all, as the voice would say them: here the rulebook leaves out an emoji.
        self.assertEqual(prompts.choices_line(["Push it", "👍", "Wait"]), "Choices: push it, or wait.")
        heard = lambda text: re.sub(r"[^\w\s,.:+-]", "", text)  # noqa: E731 -- a stand-in that drops what is no word
        self.assertEqual(prompts.choices_line(["Yes ✅", "Yes ❌", "No"], heard=heard), "")
        self.assertEqual(prompts.choices_line(["Yes ✅", "No ❌"], heard=heard), "Choices: yes ✅, or no ❌.")

    def test_choices_that_were_said_already_are_not_said_again(self):
        # What the listener heard before the line names every label, in its words and in a row: nothing to add.
        replies = ["Push it", "Wait for CI"]
        for said in ("Shall I push it, or wait for CI?", "Push it now? Or wait for ci."):
            self.assertEqual(prompts.choices_line(replies, said), "", said)
        # One label named is not all of them; words apart or in another order do not name a label.
        for said in ("Shall I push it?", "Shall I wait, or push it once CI is done?"):
            self.assertEqual(prompts.choices_line(replies, said), "Choices: push it, or wait for CI.", said)
        self.assertEqual(prompts.choices_line(["Yes, read them", "Not now"], "Should the voice read them aloud now?"),
                         "Choices: yes read them, or not now.")
        # Judged on what the voice says: a table the rulebook leaves out names nothing, here with a stand-in for it.
        table = "Two ways on:\n\n| Option | What |\n|---|---|\n| Push it | now |\n| Wait for CI | later |"
        no_table = lambda text: text.split("\n\n|")[0]  # noqa: E731
        self.assertEqual(prompts.choices_line(replies, table), "")
        self.assertEqual(prompts.choices_line(replies, table, heard=no_table), "Choices: push it, or wait for CI.")

    def test_the_tool_of_voice_companion_itself_is_known(self):
        self.assertTrue(prompts.is_own_tool(STUB_TOOL))
        self.assertTrue(prompts.is_own_tool("mcp__voice-companion__speak"))
        for name in ("mcp__github__create_issue", "Bash", "", None, "mcp__voice-companion", ["mcp"], 7):
            self.assertFalse(prompts.is_own_tool(name), repr(name))


class NotificationWordsTest(unittest.TestCase):
    """What a notification says: "Claude needs your permission to use <the tool, as its last part>"."""

    def test_the_tool_a_notification_names(self):
        for message, tool in (("Claude needs your permission to use Bash", "Bash"),
                              ("Claude needs your permission to use SandboxNetworkAccess", "SandboxNetworkAccess"),
                              ("Claude needs your permission to use Create Issue", "Create Issue"),
                              ("Claude needs your permission to use Bash.", "Bash"),
                              ("claude needs your PERMISSION to use  Write ", "Write"),
                              # The terminal names no tool; its words for the sandbox, plan mode and the plan say
                              # which it is.
                              ("A sandboxed command needs network access", "SandboxNetworkAccess"),
                              ("Claude Code wants to enter plan mode", "EnterPlanMode"),
                              ("Claude Code needs your approval for the plan", "ExitPlanMode"),
                              ("Claude needs your permission", ""), ("Session paused", ""),
                              ("A message from another session needs your approval", ""), ("", ""), (None, "")):
            self.assertEqual(prompts.notified_tool(message), tool, repr(message))

    def test_a_question_or_a_plan_is_known_by_the_name_a_notification_gives_it(self):
        for tool in ("AskUserQuestion", "ExitPlanMode", "Ask User Question", "exit_plan_mode",
                     prompts.notified_tool(TERMINAL_PLAN)):
            self.assertTrue(prompts.names_a_dialog(tool), tool)
        for tool in ("Bash", "Question", "", None, "Create Issue"):
            self.assertFalse(prompts.names_a_dialog(tool), repr(tool))

    def test_the_line_of_a_notification_is_the_kind_of_work_of_its_tool(self):
        for tool, action in (("Bash", "run a command"), ("Edit", "edit a file"), ("Write", "write a file"),
                             ("WebFetch", "open a web page"), ("SandboxNetworkAccess", "connect to the network"),
                             ("Read", "read a file"), ("EnterPlanMode", "start planning"),
                             # A tool server's tool, as Claude Code shows it, is named as its request names it.
                             ("Create Issue", "use create issue"), ("Navigate", "use navigate"),
                             # One of Claude Code's own tools that no line names, or a name that cannot be said.
                             ("TaskCreate", "use a tool"), ("Get API Key", "use a tool"), ("42", "use a tool")):
            self.assertEqual(prompts.approval_for_notification("Claude needs your permission to use " + tool),
                             "Approval needed: %s." % action, tool)
        self.assertEqual(prompts.approval_for_notification(TERMINAL_PLAN_MODE), "Approval needed: start planning.")
        # A notification that names no tool, as the terminal's do, is the plain line, never "use a tool".
        for message in ("Something else needs you", "Claude needs your permission", "Session paused", ""):
            self.assertEqual(prompts.approval_for_notification(message), "Approval needed.", message)
        self.assertEqual(prompts.approval_for_notification("A sandboxed command needs network access"),
                         "Approval needed: connect to the network.")


class HookTest(unittest.TestCase):
    """The prompt hook: what it hands to a controller, written down by a stand-in that plays nothing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        base.write_config(self.dir)
        self.recorder = recorder.Recorder(self.dir, base.SESSION)
        self.claim()

    def tearDown(self):
        self.recorder.stop()
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def claim(self, session=base.SESSION, cwd="/work/alpha"):
        """Let a session take the voice, as its first event does."""
        code = "import sys; sys.path.insert(0, %r); from voice_companion import ownership; ownership.is_owner(%r, %r)" % (
            ENGINE, session, cwd)
        subprocess.run([sys.executable, "-c", code], env=helpers.env_for(self.dir), check=True, timeout=10)

    def fire(self, event, session=base.SESSION, env=None, hook=PROMPT_HOOK, **fields):
        payload = {"hook_event_name": event, "session_id": session, "cwd": "/work/alpha"}
        payload.update(fields)
        return subprocess.run([sys.executable, hook], input=json.dumps(payload), text=True,
                              capture_output=True, env=env or helpers.env_for(self.dir), timeout=10)

    def permission(self, tool="Bash", data=None, **fields):
        return self.fire("PermissionRequest", tool_name=tool, tool_input=BASH if data is None else data,
                         prompt_id="p1", **fields)

    def notify(self, tool="Bash", kind="permission_prompt", message=None):
        """A notification, as Claude Code sends it: to the session hook, which hands it to the prompt hook."""
        return self.fire("Notification", hook=SESSION_HOOK, notification_type=kind,
                         message="Claude needs your permission to use " + tool if message is None else message)

    def answered(self, tool="Bash"):
        """The call ended (PostToolUse, to the step hook): what waited for the user in it was answered."""
        return self.fire("PostToolUse", hook=STEP_HOOK, tool_name=tool, tool_input={}, tool_use_id="t1")

    def dialog(self, tool, data):
        """A question or a plan starts (PreToolUse, to the reply hook), which says its line."""
        return self.fire("PreToolUse", hook=base.HOOK, tool_name=tool, tool_input=data, tool_use_id="toolu_" + tool)

    def said(self, count=1):
        return [(sent["kind"], plain(sent["text"])) for sent in self.recorder.readings(count)]

    def silent(self, count=0):
        """Nothing beyond `count` readings arrives: the silence is checked for longer than a reading takes."""
        if not self.recorder.no_more_readings(count, wait=1.5):
            self.fail("more than %d readings arrived: %r" % (
                count, [plain(item["text"]) for item in self.recorder.every() if item.get("cmd") == "enqueue"]))

    def test_a_permission_is_one_line_of_the_kind_prompt(self):
        done = self.permission()
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        sent = self.recorder.readings()[0]
        self.assertEqual((sent["cmd"], sent["kind"]), ("enqueue", kinds.PROMPT))
        self.assertEqual(plain(sent["text"]), "Approval needed, stop the old controller.")
        self.assertNotIn("pkill", sent["text"])
        self.silent(1)

    def test_a_permission_says_the_kind_of_work_where_the_agent_gave_no_words(self):
        calls = (("Bash", {"command": "ls"}, "run a command"),
                 ("Edit", {"file_path": "/a.py", "old_string": "a", "new_string": "b"}, "edit a file"),
                 ("NotebookEdit", {"notebook_path": "/a.ipynb"}, "edit a file"),
                 ("Write", {"file_path": "/a.txt", "content": "x"}, "write a file"),
                 ("WebFetch", {"url": "https://example.com", "prompt": "x"}, "open a web page"),
                 ("mcp__github__create_issue", {"title": "x"}, "use create issue"),
                 ("Read", {"file_path": "/etc/hosts"}, "read a file"),
                 ("Agent", {"prompt": "x"}, "use a tool"))
        for number, (tool, data, action) in enumerate(calls, 1):
            self.permission(tool, data)
            self.assertEqual(self.said(number)[-1], (kinds.PROMPT, "Approval needed, %s." % action), tool)

    def test_a_question_and_a_plan_are_left_to_the_reply_hook(self):
        self.permission("AskUserQuestion", {"questions": [{"question": "Which name?"}]})
        self.permission("ExitPlanMode", {"plan": "Do it."})
        self.silent()

    def test_the_tool_of_voice_companion_itself_waits_for_nobody(self):
        self.permission(STUB_TOOL, {"text": "Hello."})
        self.silent()

    def test_a_form_and_an_address_that_a_tool_server_asks_for(self):
        self.fire("Elicitation", mode="form", mcp_server_name="stub", message="Your name?", requested_schema={})
        self.fire("Elicitation", mode="url", mcp_server_name="stub", message="Sign in", url="https://x.example/auth",
                  elicitation_id="e1")
        self.fire("Elicitation", mcp_server_name="stub", message="No mode given")
        self.assertEqual(self.said(3), [(kinds.PROMPT, "A tool asks you to fill in a form."),
                                        (kinds.PROMPT, "A tool asks you to open a web page."),
                                        (kinds.PROMPT, "A tool asks you to fill in a form.")])

    def test_the_notification_of_a_permission_that_was_said_is_not_a_second_line(self):
        self.permission()
        self.assertEqual(len(self.said()), 1)
        done = self.notify("Bash")
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        self.silent(1)

    def test_no_notification_is_a_second_line_while_the_session_waits(self):
        # The session's record says that it waits, and for what (sessions.py): every notification meanwhile is the
        # same wait, in whatever words it comes, however many come.
        self.permission()
        self.permission("Write", {"file_path": "/a.txt", "content": "x"})
        self.said(2)
        for message in (None, TERMINAL_PERMISSION, TERMINAL_PLAN, "Session paused"):
            self.notify("Bash", message=message)
        self.notify("Write")
        self.silent(2)

    def test_a_wait_that_was_answered_takes_no_notification_that_comes_after_it(self):
        # A request answered at once gets no notification; one that comes later belongs to a wait of its own.
        self.permission()
        self.said(1)
        self.answered()
        self.notify("Write")
        self.assertEqual(self.said(2)[-1], (kinds.PROMPT, "Approval needed, write a file."))

    def test_a_notification_with_no_request_before_it_is_said_once(self):
        self.notify("Write")
        self.assertEqual(self.said(), [(kinds.PROMPT, "Approval needed, write a file.")])
        self.notify("Write")  # the same wait, still not answered
        self.silent(1)

    def test_a_terminal_notification_that_no_line_announced_is_the_plain_line(self):
        # The terminal's notification names no tool. Said for a wait nothing announced, it is "Approval needed.",
        # never "use a tool".
        self.notify(message=TERMINAL_PERMISSION)
        self.assertEqual(self.said(), [(kinds.PROMPT, "Approval needed.")])
        self.silent(1)

    def stop_on_a_question(self, session=base.SESSION, cwd="/work/alpha"):
        """A turn ends on a question (Stop, to the reply hook): the record says that the session waits, for it."""
        return self.fire("Stop", session=session, hook=base.HOOK, cwd=cwd, prompt_id="p6", stop_hook_active=False,
                         last_assistant_message="The tests pass. Shall I push the branch now?")

    def test_a_dialog_that_opens_while_the_session_rests_on_a_question_is_said(self):
        # The question a turn ended on blocks nothing: a dialog that no hook announces, such as a message of another
        # session that needs approval, is a wait of its own, and its notification says one plain line.
        self.stop_on_a_question()
        self.assertEqual(self.said(), [(kinds.FINAL, "The tests pass. Shall I push the branch now?")])
        self.notify(message=TERMINAL_PEER_MESSAGE)
        self.assertEqual(self.said(2)[-1], (kinds.PROMPT, "Approval needed."))
        self.notify(message=TERMINAL_PEER_MESSAGE)  # the same wait, still not answered
        self.silent(2)

    def test_a_session_without_the_voice_that_rests_on_a_question_says_a_dialog_that_opens(self):
        # The case the plan names: a wait in a background session must not go unnoticed.
        self.recorder.stop()
        owner = recorder.Recorder(self.dir, "s-other")
        self.addCleanup(owner.stop)
        code = "import sys; sys.path.insert(0, %r); from voice_companion import ownership; ownership.move('s-other')" % ENGINE
        subprocess.run([sys.executable, "-c", code], env=helpers.env_for(self.dir), check=True, timeout=10)
        self.stop_on_a_question()
        self.assertEqual(self.said_by(owner), [(kinds.PING, "Alpha replied, The tests pass. Question, Shall I push "
                                                            "the branch now?")])
        self.notify(message=TERMINAL_PEER_MESSAGE)
        self.assertEqual(self.said_by(owner, 2)[-1], (kinds.PROMPT, "Alpha waits for you. Approval needed."))
        self.assertTrue(owner.no_more_readings(2, wait=1.0))

    def said_by(self, owner, count=1):
        return [(sent["kind"], plain(sent["text"])) for sent in owner.readings(count)]

    def test_in_the_terminal_a_question_and_a_plan_are_said_once(self):
        # Their line is said when the call starts. About six seconds later the terminal's dialog sends a
        # notification that names no tool; it is the same wait, and says nothing.
        self.dialog("AskUserQuestion", {"questions": [{"question": "Which name should the project use?"}]})
        self.assertEqual(self.said(), [(kinds.PROMPT, "Question, Which name should the project use?")])
        self.notify(message=TERMINAL_PERMISSION)
        self.silent(1)
        self.answered("AskUserQuestion")
        self.dialog("ExitPlanMode", {"plan": "Step one."})
        self.assertEqual(self.said(2)[-1], (kinds.PROMPT, "A plan waits for approval."))
        self.notify(message=TERMINAL_PLAN)
        self.silent(2)

    def test_the_terminal_sandbox_is_the_network_and_is_said_after_a_permission_answered_at_once(self):
        # A command approved within six seconds got no notification. The sandbox's ask for the network that its
        # run brings is a wait of its own: always said, as what it is.
        self.permission("Bash", {"command": "npm install", "description": "Install the packages"})
        self.said(1)
        self.answered()
        self.notify(message=TERMINAL_SANDBOX)
        self.assertEqual(self.said(2)[-1], (kinds.PROMPT, "Approval needed, connect to the network."))

    def test_the_sandbox_asking_for_the_network_is_always_said(self):
        self.permission()
        self.said(1)
        self.notify("SandboxNetworkAccess")
        self.assertEqual(self.said(2)[-1], (kinds.PROMPT, "Approval needed, connect to the network."))
        # It took no request's place: the notification of the request is still not a second line.
        self.notify("Bash")
        self.silent(2)

    def test_a_question_or_a_plan_is_never_said_by_its_notification(self):
        self.notify("AskUserQuestion")
        self.notify("ExitPlanMode")
        self.silent()

    def test_no_other_notification_is_said(self):
        for kind in ("idle_prompt", "auth_success", "elicitation_complete", "agent_completed", None):
            self.notify("Bash", kind=kind)
        self.silent()

    def test_a_session_open_before_the_update_is_told_of_a_form_and_an_address_by_their_notifications(self):
        # Its registration, which it keeps, matches them; a session that starts now has the Elicitation hook.
        self.notify("Bash", kind="elicitation_dialog")
        self.notify("Bash", kind="elicitation_url_dialog")
        self.assertEqual(self.said(2), [(kinds.PROMPT, "A tool asks you to fill in a form."),
                                        (kinds.PROMPT, "A tool asks you to open a web page.")])
        self.silent(2)

    def test_nothing_is_said_when_the_voice_is_off(self):
        with open(os.path.join(self.dir, "home", "disabled"), "w", encoding="utf-8") as handle:
            handle.write("1")
        self.permission()
        self.fire("Elicitation", mode="form")
        self.notify("Write")
        self.silent()

    def test_a_scripted_run_is_never_read(self):
        env = dict(helpers.env_for(self.dir), CLAUDE_CODE_SESSION_ATTENDED="0")
        self.fire("PermissionRequest", env=env, tool_name="Bash", tool_input=BASH)
        self.fire("Elicitation", env=env, mode="form")
        self.fire("Notification", env=env, hook=SESSION_HOOK, notification_type="permission_prompt",
                  message="Claude needs your permission to use Write")
        self.silent()

    def test_a_session_that_does_not_have_the_voice_says_its_lines_through_the_owners(self):
        # The voice follows the user (build item 4): a wait in another session is said by the owner's voice,
        # after the session's name, and never in a voice of its own.
        self.recorder.stop()  # this session's own controller is gone: what is said reaches the owner's
        owner = recorder.Recorder(self.dir, "s-other")
        self.addCleanup(owner.stop)
        code = "import sys; sys.path.insert(0, %r); from voice_companion import ownership; ownership.move('s-other')" % ENGINE
        subprocess.run([sys.executable, "-c", code], env=helpers.env_for(self.dir), check=True, timeout=10)
        self.permission()
        self.fire("Elicitation", mode="form")
        self.notify("Write")  # the request was said: its notification is no second line
        said = sorted(plain(sent["text"]) for sent in owner.readings(2))
        self.assertEqual(said, ["Alpha waits for you. A tool asks you to fill in a form.",
                                "Alpha waits for you. Approval needed, stop the old controller."])
        self.assertTrue(owner.no_more_readings(2, wait=1.0))
        self.assertEqual({sent["kind"] for sent in owner.readings(2)}, {kinds.PROMPT})

    def test_a_helper_agents_request_waits_for_the_user_too(self):
        self.permission(agent_id="a-helper", agent_type="Explore")
        self.assertEqual(self.said(), [(kinds.PROMPT, "Approval needed, stop the old controller.")])

    def test_the_same_request_twice_is_said_twice(self):
        self.permission()
        self.permission()
        first, second = self.recorder.readings(2)
        self.assertEqual(plain(first["text"]), plain(second["text"]))
        self.assertNotEqual(first["reading_id"], second["reading_id"])

    def test_the_hook_decides_nothing_and_never_fails(self):
        env = helpers.env_for(self.dir)
        for raw in (b"", b"not json", b"[1, 2]", b'{"hook_event_name": "PermissionRequest"}',
                    b'{"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": "x", "session_id": 5}',
                    b'{"hook_event_name": "Elicitation", "mode": 7}', b'{"hook_event_name": "Nothing"}',
                    b'{"hook_event_name": "Notification", "message": 3, "notification_type": "permission_prompt"}',
                    b'\xff\xfe{"hook_event_name": "Stop"}'):
            for hook in (PROMPT_HOOK, SESSION_HOOK):
                done = subprocess.run([sys.executable, hook], input=raw, capture_output=True, env=env, timeout=10)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""), (hook, raw))
        # A state folder that cannot be written means silence, not an error.
        done = subprocess.run([sys.executable, PROMPT_HOOK], capture_output=True, timeout=10,
                              env=dict(env, VC_HOME="/dev/null/nowhere"),
                              input=json.dumps({"hook_event_name": "PermissionRequest", "tool_name": "Bash",
                                                "session_id": "s", "tool_input": BASH}).encode())
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))

    @unittest.skipIf(os.name == "nt", "starts the POSIX bin/vc-hook with sh; Windows uses bin/vc-hook.cmd")
    def test_the_launcher_reaches_the_hook(self):
        payload = {"hook_event_name": "PermissionRequest", "session_id": base.SESSION, "cwd": "/work/alpha",
                   "tool_name": "Write", "tool_input": {"file_path": "/a.txt"}}
        done = subprocess.run(["sh", LAUNCHER, "prompt"], input=json.dumps(payload), text=True, capture_output=True,
                              env=helpers.env_for(self.dir), timeout=10)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        self.assertEqual(self.said(), [(kinds.PROMPT, "Approval needed, write a file.")])


class DialogTest(unittest.TestCase):
    """A question and a plan: said when their call starts, by the reply hook, as prompt lines."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.recorder = recorder.Recorder(self.dir, base.SESSION)
        self.transcript = os.path.join(self.dir, "transcript.jsonl")
        base.own(self.dir)  # the session has the voice: a session without it pings (build item 4)

    def tearDown(self):
        self.recorder.stop()
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def start(self, ladder="final", said="Let me check with you.", tool="AskUserQuestion"):
        base.write_config(self.dir, ladder=ladder)
        notes.write(self.transcript, [notes.USER, notes.event("a-1", "m1", notes.text(said)), notes.event(
            "a-2", "m1", notes.tool(tool))])

    def ask(self, questions, **fields):
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="AskUserQuestion",
                    tool_input={"questions": questions}, **fields)

    def wait_spoken(self, uuid, timeout=10.0):
        """Wait for the detached hook worker to record that it has passed over a lead-in update.

        The prompt line is handed to the voice before the worker marks the transcript text as read.
        Another hook sent while that worker is still finishing would race it on a busy runner.
        """
        path = os.path.join(self.dir, "home", "hook-state.json")
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with open(path, encoding="utf-8") as handle:
                    if uuid in (json.load(handle).get("spoken") or []):
                        return
            except (OSError, ValueError):
                pass
            time.sleep(0.02)
        self.fail("the question's hook worker did not mark %s as read" % uuid)

    def test_a_line_for_each_question_in_order_and_no_option(self):
        self.start()
        self.ask([{"question": "Which name should the project use?",
                   "options": [{"label": "Alpha", "description": "the first"}, {"label": "Beta"}]},
                  {"question": "Which license?", "options": [{"label": "MIT"}]}], tool_use_id="toolu_1")
        sent = self.recorder.readings()[0]
        self.assertEqual(sent["kind"], kinds.PROMPT)
        said = plain(sent["text"])
        self.assertEqual(said.count("Question"), 2)
        self.assertLess(said.index("Which name should the project use?"), said.index("Which license?"))
        for option in ("Alpha", "Beta", "MIT", "the first"):
            self.assertNotIn(option, said)
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.0))

    def test_nothing_announces_a_question_before_its_words(self):
        self.start()
        self.ask([{"question": "Which cookie name should we use?"}])
        said = plain(self.recorder.readings()[0]["text"])
        self.assertRegex(said, r"^Question[,:] Which cookie name should we use\?$")
        for announcement in ("waits for your answer", "A question waits"):
            self.assertNotIn(announcement, said)

    def test_a_plan_is_one_line_at_every_rung(self):
        for number, ladder in enumerate(("final", "updates", "steps"), 1):
            self.start(ladder=ladder, tool="ExitPlanMode")
            helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="ExitPlanMode",
                        tool_input={"plan": "## Plan\n\nStep one. Step two.", "planFilePath": "/p/plan.md"},
                        tool_use_id="toolu_plan_%d" % number)
            sent = self.recorder.readings(number)[-1]
            self.assertEqual((sent["kind"], plain(sent["text"])), (kinds.PROMPT, "A plan waits for approval."), ladder)
            self.assertNotIn("Step one", sent["text"])

    def test_the_update_that_leads_up_to_a_question_is_not_read_and_not_read_later(self):
        # The line cuts a playing update after one sentence, which is often only the label "Update.", and an
        # update that still waits would be said after the question. So only the line is handed over.
        self.start(ladder="updates", said="I need one answer from you before I go on.")
        self.ask([{"question": "Which name should the project use?"}], tool_use_id="toolu_1")
        sent = self.recorder.readings()[0]
        self.assertEqual(sent["kind"], kinds.PROMPT)
        self.assertIn("Which name should the project use?", sent["text"])
        self.assertNotIn("I need one answer", sent["text"])
        self.assertNotIn("segments", sent)
        # The lead-in counts as read: the hook that runs before the next tool call does not read it then.
        # Wait for the detached worker to finish that bookkeeping before the next hook starts.
        self.wait_spoken("a-1")
        notes.write(self.transcript, [notes.event("a-3", "m2", notes.tool("Read"))])
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="Read", tool_input={})
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.5))

    def test_the_line_of_a_plan_comes_without_the_update_before_it_too(self):
        self.start(ladder="steps", said="Here is what I will do.", tool="ExitPlanMode")
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="ExitPlanMode",
                    tool_input={"plan": "Step one."}, tool_use_id="toolu_plan")
        self.assertEqual(plain(self.recorder.readings()[0]["text"]), "A plan waits for approval.")
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.0))

    def test_the_same_call_seen_twice_is_one_asking_and_a_new_call_is_another(self):
        # The controller refuses a reading whose id it has seen, so the same call must carry the same id.
        self.start()
        question = [{"question": "Shall I go on?"}]
        self.ask(question, tool_use_id="toolu_first")
        self.ask(question, tool_use_id="toolu_first")
        self.ask(question, tool_use_id="toolu_second")
        first, again, second = self.recorder.readings(3)
        self.assertEqual(first["reading_id"], again["reading_id"])
        self.assertNotEqual(first["reading_id"], second["reading_id"])
        self.assertEqual(plain(first["text"]), plain(second["text"]))

    def test_a_question_with_nothing_in_it_says_nothing(self):
        self.start()
        self.ask([])
        self.ask([{"question": "   "}])
        self.assertTrue(self.recorder.no_more_readings(0, wait=1.0))

    def test_the_question_at_the_end_of_a_turn_follows_the_reply_as_a_question_line(self):
        self.start(said="All done here.", tool="mcp__ccd_turn__wrap_up")
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up",
                    tool_input={"recap": "Finished.", "ask": "Which batch should I build first?"})
        self.assertTrue(self.recorder.no_more_readings(0, wait=1.5))  # blocks nothing: it waits for the reply
        helpers.run(self.dir, "Stop", self.transcript, last_assistant_message="All done here.", prompt_id="p1")
        sent = self.recorder.readings()[0]
        self.assertEqual(sent["kind"], kinds.FINAL)
        said = plain(sent["text"])
        self.assertRegex(said, r"^All done here\. Question[,:] Which batch should I build first\?$")
        self.assertNotIn("waits for your answer", said)

    def test_a_reply_that_asks_the_question_itself_is_not_followed_by_it(self):
        self.start(said="Done.", tool="mcp__ccd_turn__wrap_up")
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up",
                    tool_input={"recap": "Finished.", "ask": "Which batch should I build first?"})
        helpers.run(self.dir, "Stop", self.transcript,
                    last_assistant_message="Done.\n\nWhich batch should I build first?", prompt_id="p1")
        self.assertEqual(plain(self.recorder.readings()[0]["text"]), "Done. Which batch should I build first?")

    def test_the_choices_of_its_reply_buttons_follow_the_question(self):
        # A listener who does not look hears what a click would answer. An app action is no reply button: not said.
        self.start(said="The spoken choices are planned.", tool="mcp__ccd_turn__wrap_up")
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up", prompt_id="p1",
                    tool_input={"recap": "Planned.", "ask": "Should the voice read the button choices aloud?",
                                "actions": [{"label": "Yes, read them"}, {"label": "Not now"},
                                            {"action": "commit", "label": "Commit"}]})
        helpers.run(self.dir, "Stop", self.transcript, last_assistant_message="The spoken choices are planned.",
                    prompt_id="p1")
        sent = self.recorder.readings()[0]
        self.assertEqual(sent["kind"], kinds.FINAL)
        self.assertRegex(plain(sent["text"]), r"^The spoken choices are planned\. Question[,:] Should the voice read "
                                              r"the button choices aloud\? Choices[,:] yes read them, or not now\.$")
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.0))

    def test_choices_that_only_a_table_a_code_block_or_a_path_holds_are_said(self):
        # A reply that lays the options out for the eye is where a listener most needs the line: the voice leaves out
        # a table and a code block and says a path as "this", so the labels written there were never heard.
        replies = {"recap": "Ready.", "ask": "Which one?", "actions": [{"label": "Push it"}, {"label": "Wait for CI"}]}
        for number, reply in enumerate((
                "Two ways on from here:\n\n| Option | What happens |\n|---|---|\n| Push it | the branch goes up now |\n"
                "| Wait for CI | it goes up once the checks pass |",
                "Run one of these:\n\n```\n# Push it\ngit push\n# Wait for CI\ngh pr checks --watch\n```",
                "The scripts are scripts/push_it.sh and scripts/wait_for_ci.sh.")):
            prompt = "p%d" % number
            self.start(said=reply, tool="mcp__ccd_turn__wrap_up")
            helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up", prompt_id=prompt,
                        tool_input=replies)
            helpers.run(self.dir, "Stop", self.transcript, last_assistant_message=reply, prompt_id=prompt)
            said = plain(self.recorder.readings(number + 1)[number]["text"])
            self.assertTrue(said.endswith("Question, Which one? Choices, push it, or wait for C I."), said)

    def test_choices_the_reply_names_are_not_said_again(self):
        self.start(said="Done.", tool="mcp__ccd_turn__wrap_up")
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up", prompt_id="p1",
                    tool_input={"recap": "Finished.", "ask": "Push it?",
                                "actions": [{"label": "Push it"}, {"label": "Wait for CI"}]})
        helpers.run(self.dir, "Stop", self.transcript, prompt_id="p1",
                    last_assistant_message="Done. Shall I push it, or wait for CI?")
        self.assertEqual(plain(self.recorder.readings()[0]["text"]),
                         "Done. Shall I push it, or wait for C I? Question, Push it?")


class LeadInTest(unittest.TestCase):
    """The agent's words before a call that waits for permission are not read after its line (the review, finding 2).

    As before a question or a plan: the line is said at once, and the update that led up to it would follow it,
    saying the same thing again, or be cut by it after a sentence. So the wait is the last thing heard.
    """

    LEAD_IN = "The fix is in. Let me run the unit tests to check it."
    RUN = {"command": "python3 -m unittest", "description": "Run the unit tests"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.recorder = recorder.Recorder(self.dir, base.SESSION)
        self.transcript = os.path.join(self.dir, "transcript.jsonl")
        base.own(self.dir)

    def tearDown(self):
        self.recorder.stop()
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def start(self, ladder, said=None):
        base.write_config(self.dir, ladder=ladder)
        events = [notes.USER] + ([notes.event("a-1", "m1", notes.text(said))] if said else [])
        notes.write(self.transcript, events + [notes.event("a-2", "m1", notes.tool("Bash"))])

    def wait_spoken(self, uuid, timeout=10.0):
        """Wait for the detached hook worker to finish recording the text it passed over."""
        path = os.path.join(self.dir, "home", "hook-state.json")
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with open(path, encoding="utf-8") as handle:
                    if uuid in (json.load(handle).get("spoken") or []):
                        return
            except (OSError, ValueError):
                pass
            time.sleep(0.02)
        self.fail("the permission line's hook worker did not mark %s as read" % uuid)

    def call_that_waits(self):
        """PreToolUse, then the request for permission, as Claude Code sends them.

        The reply hook reads the agent's text once the transcript has been still for a quarter of a second. A
        request comes well within that; here the transcript is kept moving until the request's hook has run, so
        that the order never depends on how busy the machine is.
        """
        moving = threading.Event()
        moving.set()

        def keep_moving():
            while moving.is_set():
                with open(self.transcript, "a", encoding="utf-8") as handle:
                    handle.write("\n")  # a blank line, which a reader of the transcript passes over
                time.sleep(0.05)

        thread = threading.Thread(target=keep_moving)
        thread.start()
        try:
            helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="Bash", tool_input=self.RUN,
                        tool_use_id="toolu_1", cwd="/work/alpha")
            payload = {"hook_event_name": "PermissionRequest", "session_id": base.SESSION, "cwd": "/work/alpha",
                       "transcript_path": self.transcript, "tool_name": "Bash", "tool_input": self.RUN}
            subprocess.run([sys.executable, PROMPT_HOOK], input=json.dumps(payload), text=True, capture_output=True,
                           env=helpers.env_for(self.dir), timeout=10)
        finally:
            moving.clear()
            thread.join()

    def test_the_update_before_a_permission_is_not_read_after_its_line(self):
        self.start("updates", self.LEAD_IN)
        self.call_that_waits()
        self.assertEqual([(sent["kind"], plain(sent["text"])) for sent in self.recorder.readings()],
                         [(kinds.PROMPT, "Approval needed, run the unit tests.")])
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.5))
        # It counts as read: the hook of the next call does not read it then.
        self.wait_spoken("a-1")
        notes.write(self.transcript, [notes.event("a-3", "m2", notes.tool("Read"))])
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="Read", tool_input={})
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.5))

    def test_no_step_follows_the_line_of_a_call_that_waits(self):
        self.start("steps")
        self.call_that_waits()
        self.assertEqual([(sent["kind"], plain(sent["text"])) for sent in self.recorder.readings()],
                         [(kinds.PROMPT, "Approval needed, run the unit tests.")])
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.5))

    def test_the_update_before_a_call_that_needs_nobody_is_read_as_before(self):
        self.start("updates", self.LEAD_IN)
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="Bash", tool_input=self.RUN,
                    tool_use_id="toolu_1", cwd="/work/alpha")
        sent = self.recorder.readings()[0]
        self.assertEqual(sent["kind"], kinds.UPDATE)
        self.assertIn("Let me run the unit tests", sent["text"])


class ConfirmHoldTest(unittest.TestCase):
    """A call that Confirm refuses never runs: it puts no question, takes no step and waits for nobody.

    Confirm's hook refuses every call of the main agent while a restatement waits, and the reply hook runs
    beside it, at the same moment (the review, finding 6).
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.recorder = recorder.Recorder(self.dir, base.SESSION)
        self.transcript = os.path.join(self.dir, "transcript.jsonl")
        base.own(self.dir)
        base.write_config(self.dir, ladder="steps", confirm=True)
        notes.write(self.transcript, [notes.USER, notes.event("a-1", "m1", notes.tool("AskUserQuestion"))])
        self.confirm("Update the readme with the new modes.")

    def tearDown(self):
        self.recorder.stop()
        helpers.stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def confirm(self, prompt):
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": base.SESSION, "prompt": prompt}
        subprocess.run([sys.executable, CONFIRM_HOOK], input=json.dumps(payload), text=True, capture_output=True,
                       env=helpers.env_for(self.dir), timeout=10)

    def ask(self):
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="AskUserQuestion", tool_use_id="toolu_q",
                    tool_input={"questions": [{"question": "Shall I go ahead and update the readme?"}]})

    def run_command(self):
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="Bash", tool_use_id="toolu_b",
                    tool_input={"command": "ls docs", "description": "List the docs folder"})

    def wrap_up(self):
        helpers.run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up", tool_use_id="toolu_w",
                    tool_input={"recap": "Done.", "ask": "Which section first?"})

    def record(self):
        try:
            with open(os.path.join(self.dir, "home", "status", base.SESSION + ".json"), encoding="utf-8") as handle:
                return json.load(handle)
        except OSError:
            return {}

    def kept_question(self):
        try:
            with open(os.path.join(self.dir, "home", "hook-state.json"), encoding="utf-8") as handle:
                return (json.load(handle).get("questions") or {}).get(base.SESSION)
        except OSError:
            return None

    def test_a_refused_call_says_nothing_keeps_no_question_and_waits_for_nobody(self):
        self.run_command()
        self.wrap_up()
        self.ask()
        self.assertTrue(self.recorder.no_more_readings(0, wait=1.5))
        record = self.record()
        self.assertNotEqual(record.get("state"), "waiting")
        self.assertNotIn("step", record)  # the words of a step that never ran
        self.assertIsNone(self.kept_question())

    def test_once_the_request_is_confirmed_the_same_calls_are_said_as_ever(self):
        self.confirm("go ahead")
        self.ask()
        self.assertEqual([(sent["kind"], plain(sent["text"])) for sent in self.recorder.readings()],
                         [(kinds.PROMPT, "Question, Shall I go ahead and update the read me?")])
        self.assertEqual(self.record().get("state"), "waiting")
        self.run_command()
        said = [plain(sent["text"]) for sent in self.recorder.readings(2)]
        self.assertEqual(said[1], "Listing the docs folder.")
        self.wrap_up()
        self.assertEqual(self.kept_question(), {"text": "Which section first?", "at": mock.ANY})

if __name__ == "__main__":
    unittest.main()
