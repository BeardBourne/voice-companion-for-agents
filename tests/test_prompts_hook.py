#!/usr/bin/env python3
"""The prompt line through the real hooks: what each thing that waits for the user says, from the hook to the voice.

Split from test_prompts.py, which keeps the words, the dialogs and the lead-ins, so that the two run side by side.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the hook launcher, and the
# engine's words it reads.
REACHES = ["bin", "vendor/voice_companion/themes"]
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]
import recorder  # noqa: E402
import test_hook as base  # noqa: E402
import test_reliability as helpers  # noqa: E402
from test_prompts import (BASH, LAUNCHER, PROMPT_HOOK, SESSION_HOOK, STEP_HOOK, STUB_TOOL,  # noqa: E402
                          TERMINAL_PEER_MESSAGE, TERMINAL_PERMISSION, TERMINAL_PLAN, TERMINAL_SANDBOX, plain)
from vc_agents import kinds  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
