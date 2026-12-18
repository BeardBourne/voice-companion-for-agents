#!/usr/bin/env python3
"""Voice Companion in DeepSeek Harness: the plug-in that runs inside the harness, the hook it runs, and `vc dsh`.

Every id, path and text here is made up; the shapes of the harness's events are those DeepSeek Harness 0.2.1 sent
on a test bench. A stand-in controller (recorder.py) writes down what the hook hands the voice, so nothing is
heard. The plug-in is JavaScript and is driven by Node (dsh_plugin_driver.mjs) with a made-up hook; where no Node
is installed those tests are skipped.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

_WINDOWS_SKIP = "legacy DSH fixtures assume a POSIX shell and Node on PATH; tests.test_windows covers Windows DSH"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the launchers, the hook
# entry they run, the plug-in and its driver.
REACHES = ["bin", "vc_agents/claude_code/dsh_hook.py", "vc_agents/dsh/plugin", "tests/dsh_plugin_driver.mjs"]
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]

import recorder  # noqa: E402
import test_hook as base  # noqa: E402
import test_reliability as helpers  # noqa: E402
from vc_agents.codex import sessions as codex_sessions  # noqa: E402
from vc_agents.dsh import hooks  # noqa: E402
from vc_agents.dsh import install  # noqa: E402

HOOK = os.path.join(ROOT, "bin", "vc-hook")
PLUGIN = os.path.join(ROOT, "vc_agents", "dsh", "plugin", "index.js")
DRIVER = os.path.join(ROOT, "tests", "dsh_plugin_driver.mjs")
NODE = shutil.which("node")
CWD = "/work/demo-app"
LONG_REPLY = ("I fixed the login check in `auth/session.py`. The cookie expiry is compared now.\n\n"
              "- **Cause:** the check ignored `expires_at`.\n- **Tests:** 212 passed.")
QUESTION = {"questions": [{"id": "q1", "header": "Pick", "question": "Which one should I keep?",
                           "options": [{"label": "A", "description": "first"}]}]}


def said(text):
    """A reading as words: without the voice's commands, such as its pauses, and with single spaces."""
    return " ".join(re.sub(r"\[\[[^\]]*\]\]", " ", text or "").split())


def env_for(tmp, **extra):
    env = {key: value for key, value in os.environ.items() if not key.startswith(("CLAUDE_", "VC_", "CODEX_", "DSH_"))}
    env.update(VC_HOME=os.path.join(tmp, "home"), VC_MEDIA="0", VC_SAY=os.path.join(tmp, "no-say"),
               DSH_HOME=os.path.join(tmp, "dsh"), VC_IDLE_EXIT="60")
    env.update(extra)
    return env


class AgentTest(unittest.TestCase):
    def test_the_launcher_says_which_agent_a_session_is_of_and_its_entry_keeps_it(self):
        self.assertEqual(codex_sessions.agent_of(None, {}), "Codex")
        self.assertEqual(codex_sessions.agent_of({}, {"VC_AGENT": "codex"}), "Codex")
        self.assertEqual(codex_sessions.agent_of({}, {"VC_AGENT": " DSH "}), "DeepSeek Harness")
        self.assertEqual(codex_sessions.agent_of({"agent": "DeepSeek Harness"}, {}), "DeepSeek Harness")
        self.assertEqual(hooks.AGENT, "DeepSeek Harness")

    def test_a_scripted_run_is_not_attended_unless_the_user_says_so(self):
        self.assertTrue(hooks.attended({}, {}))
        self.assertFalse(hooks.attended({"scripted": True}, {}))
        self.assertTrue(hooks.attended({"scripted": True}, {"VC_ATTENDED": "1"}))
        self.assertFalse(hooks.attended({}, {"VC_ATTENDED": "off"}))
        self.assertFalse(hooks.attended({}, {"VC_OFF": "1", "VC_ATTENDED": "1"}))


class PatchTest(unittest.TestCase):
    """The harness's patch file as text: the entry goes in, and comes out, and nothing else changes."""

    def test_a_file_that_is_missing_or_empty_gets_the_entry(self):
        for before in ("", "# my notes\n", "\n\n"):
            after = install.with_row(before)
            self.assertTrue(after.endswith(install.row()))
            self.assertTrue(after.startswith(before))
            self.assertTrue(install.has_row(after))
        self.assertEqual(install.without_row(install.with_row("# my notes\n")), "# my notes\n[]\n")

    def test_an_empty_list_is_replaced_and_comes_back(self):
        before = "# Your patch layer for this dsh profile.\n[]\n"
        after = install.with_row(before)
        self.assertEqual(after, "# Your patch layer for this dsh profile.\n" + install.row())
        self.assertEqual(install.without_row(after), before)

    def test_the_users_entries_and_comments_stay_and_the_file_comes_back_as_it_was(self):
        before = ("# mine\n- id: agent-default-model\n  config:\n    model: deepseek-flash  # fast\n\n"
                  "- insert:\n    - id: my-plugin\n      name: \"./plugins/mine/index.js\"\n")
        after = install.with_row(before)
        self.assertTrue(after.startswith(before))
        self.assertEqual(after[len(before):], "\n" + install.row())
        self.assertEqual(install.with_row(after), after)  # a second time changes nothing
        self.assertEqual(install.without_row(after), before)

    def test_an_indented_list_gets_the_entry_at_its_own_depth(self):
        before = "  - id: one\n    disabled: true\n"
        after = install.with_row(before)
        self.assertIn("\n  - insert:\n      - id: voice-companion\n", after)
        self.assertEqual(install.without_row(after), before)

    def test_a_file_that_is_no_plain_list_is_left_alone(self):
        for before in ("id: one\nname: two\n", "[{id: one}]\n", "[\n  {id: one}\n]\n"):
            self.assertIsNone(install.with_row(before))

    def test_an_entry_of_an_older_install_is_replaced_in_its_place(self):
        old = ("- id: one\n" + install._BEGINS + " (an older wording) >>>\n- insert:\n    - id: voice-companion\n"
               "      name: \"/old/place/index.js\"\n" + install._ENDS + " <<<\n- id: two\n")
        after = install.with_row(old)
        self.assertEqual(after, "- id: one\n" + install.row() + "- id: two\n")
        self.assertNotIn("/old/place", after)

    def test_an_entry_without_its_marker_lines_is_seen_and_not_taken_out(self):
        bare = "- insert:\n    - id: voice-companion\n      name: \"/h/.voice-companion/dsh/plugin/index.js\"\n"
        self.assertTrue(install.has_row(bare))
        self.assertIsNone(install.without_row(bare))
        self.assertFalse(install.has_row("- id: one\n"))


class InstallTest(unittest.TestCase):
    """`vc dsh install` and `remove` in a made-up folder of the harness."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dsh = os.path.join(self.tmp.name, "dsh")
        os.makedirs(self.dsh)
        self.home = os.path.join(self.tmp.name, "home")
        self.patch = os.path.join(self.dsh, "cordis.patch.yml")
        self.env = env_for(self.tmp.name)

    def vc(self, *args):
        done = subprocess.run(["sh", os.path.join(ROOT, "bin", "vc"), "dsh"] + list(args), capture_output=True,
                              text=True, env=self.env, timeout=30)
        return done.returncode, done.stdout

    def read(self):
        with open(self.patch, encoding="utf-8") as handle:
            return handle.read()

    def test_the_entry_the_launcher_and_the_plug_in_are_written_and_taken_out_again(self):
        self.assertIn("not set up there", self.vc()[1])
        code, told = self.vc("install")
        self.assertEqual(code, 0)
        self.assertIn("is named in %s" % self.patch, told)
        self.assertIn("has not run it since it was written", told)
        text = self.read()
        plug_in, launcher = os.path.join(self.home, "dsh", "plugin", "index.js"), os.path.join(self.home, "dsh", "vc-hook")
        self.assertIn("      name: %s\n" % json.dumps(plug_in), text)
        self.assertIn("        hook: %s\n" % json.dumps(launcher), text)
        with open(plug_in, encoding="utf-8") as copy, open(PLUGIN, encoding="utf-8") as source:
            self.assertEqual(copy.read(), source.read())
        self.assertTrue(os.path.isfile(os.path.join(self.home, "dsh", "plugin", "package.json")))
        self.assertTrue(os.access(launcher, os.X_OK))
        with open(os.path.join(self.home, "dsh", "add-on"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), ROOT)
        # A second time changes nothing, and the checks say what is known.
        code, told = self.vc("install")
        self.assertEqual((code, self.read()), (0, text))
        self.assertIn("was named in %s already" % self.patch, told)
        status = self.vc()[1]
        self.assertIn("plug-in named in %s" % self.patch, status)
        self.assertIn("has not run it since it was written", status)
        self.assertIn("the plug-in in %s is this add-on's" % os.path.join(self.home, "dsh", "plugin"), status)
        # Out again: a file that was ours alone goes, and so do the files in the voice's folder.
        code, told = self.vc("remove")
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(self.patch))
        self.assertEqual(os.listdir(os.path.join(self.home, "dsh")), [])
        self.assertIn("names no plug-in", self.vc("remove")[1])

    def test_the_users_own_file_is_merged_with_and_comes_back_as_it_was(self):
        mine = "# mine\n- id: ui-theme\n  config:\n    fontSize: 18\n"
        with open(self.patch, "w", encoding="utf-8") as handle:
            handle.write(mine)
        self.assertEqual(self.vc("install")[0], 0)
        self.assertTrue(self.read().startswith(mine))
        self.assertEqual(self.vc("remove")[0], 0)
        self.assertEqual(self.read(), mine)

    def test_a_new_file_is_for_the_user_alone_and_the_users_own_keeps_its_mode(self):
        self.assertEqual(self.vc("install")[0], 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.patch).st_mode), 0o600)
        self.assertEqual(self.vc("remove")[0], 0)
        with open(self.patch, "w", encoding="utf-8") as handle:
            handle.write("- id: ui-theme\n")
        os.chmod(self.patch, 0o640)
        self.assertEqual(self.vc("install")[0], 0)
        self.assertIn("id: voice-companion", self.read())
        self.assertEqual(stat.S_IMODE(os.stat(self.patch).st_mode), 0o640)
        self.assertEqual(self.vc("remove")[0], 0)
        self.assertEqual((self.read(), stat.S_IMODE(os.stat(self.patch).st_mode)), ("- id: ui-theme\n", 0o640))

    def test_a_file_that_is_a_link_is_written_where_it_points_and_stays_a_link(self):
        kept = os.path.join(self.tmp.name, "settings", "cordis.patch.yml")
        os.makedirs(os.path.dirname(kept))
        with open(kept, "w", encoding="utf-8") as handle:
            handle.write("- id: ui-theme\n")
        os.symlink(kept, self.patch)
        self.assertEqual(self.vc("install")[0], 0)
        self.assertTrue(os.path.islink(self.patch))
        with open(kept, encoding="utf-8") as handle:
            self.assertIn("id: voice-companion", handle.read())
        self.assertEqual(self.vc("remove")[0], 0)
        self.assertTrue(os.path.islink(self.patch))
        with open(kept, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "- id: ui-theme\n")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "the superuser writes where nobody may")
    def test_a_file_that_cannot_be_written_is_said_and_left_as_it_is(self):
        with open(self.patch, "w", encoding="utf-8") as handle:
            handle.write("- id: ui-theme\n")
        os.chmod(self.dsh, 0o500)
        self.addCleanup(os.chmod, self.dsh, 0o700)
        code, told = self.vc("install")
        self.assertEqual(code, 1)
        self.assertIn("%s cannot be written" % self.patch, told)
        self.assertEqual(self.read(), "- id: ui-theme\n")
        self.assertNotIn("plug-in named in", self.vc()[1])

    def test_a_file_that_is_no_list_is_left_alone_and_the_user_is_shown_the_entry(self):
        with open(self.patch, "w", encoding="utf-8") as handle:
            handle.write("id: one\n")
        code, told = self.vc("install")
        self.assertEqual((code, self.read()), (1, "id: one\n"))
        self.assertIn("- insert:", told)
        self.assertFalse(os.path.exists(os.path.join(self.home, "dsh", "vc-hook")))

    def test_no_folder_of_the_harness_says_so(self):
        code, told = self.vc("install", "--dsh-home", os.path.join(self.tmp.name, "nowhere"))
        self.assertEqual(code, 1)
        self.assertIn("was not found", told)

    def test_a_plug_in_that_this_add_on_changed_is_said_and_written_again(self):
        self.vc("install")
        copy = os.path.join(self.home, "dsh", "plugin", "index.js")
        with open(copy, "a", encoding="utf-8") as handle:
            handle.write("// an older one\n")
        self.assertIn("PROBLEM", self.doctor())
        told = self.vc("install")[1]
        self.assertIn("quit DeepSeek Harness and open it again", told)
        with open(copy, encoding="utf-8") as handle, open(PLUGIN, encoding="utf-8") as source:
            self.assertEqual(handle.read(), source.read())

    def doctor(self):
        status = self.vc()[1]
        return "PROBLEM" if "\n  Type vc dsh install again, then quit" in status else "ok"

    def test_a_run_counts_only_after_the_entry_was_written_and_names_its_place(self):
        os.makedirs(os.path.join(self.home, "dsh"))
        with open(os.path.join(self.home, "dsh", "runs.json"), "w", encoding="utf-8") as handle:
            json.dump({"the browser": time.time() - 30}, handle)
        self.assertIn("has not run it since it was written", self.vc("install")[1])
        with open(os.path.join(self.home, "dsh", "runs.json"), "w", encoding="utf-8") as handle:
            json.dump({"the browser": time.time() + 5}, handle)
        status = self.vc()[1]
        self.assertIn("DeepSeek Harness ran it in the browser (today ", status)
        self.assertIn("Not seen yet: the DeepSeek Harness app", status)


class DshHookCase(unittest.TestCase):
    """Session "one" is a session in the harness's desktop app, and has the voice; its controller is a stand-in."""

    CONFIG = {"ladder": "updates", "voice": "Samantha (English (US))"}
    PROFILE = "desktop"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(base.clean_tmp, self.tmp)
        self.dir = self.tmp.name
        self.addCleanup(helpers.stop_controllers, self.dir)
        self.home = os.path.join(self.dir, "home")
        os.makedirs(self.home)
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as handle:
            json.dump(self.CONFIG, handle)
        open(os.path.join(self.home, "first-run"), "a").close()
        self.owner = recorder.Recorder(self.dir, "one")
        self.addCleanup(self.owner.stop)
        self.event("SessionStart", source="startup", turn=None)
        self.event("UserPromptSubmit", prompt="Fix the login check", turn=None)

    def event(self, name, session="one", turn="1", env=None, profile=None, **fields):
        payload = {"hook_event_name": name, "session_id": session, "cwd": CWD, "profile": profile or self.PROFILE}
        if turn:
            payload["turn_id"] = turn
        payload.update(fields)
        done = subprocess.run(["sh", HOOK, "dsh"], input=json.dumps(payload), text=True, capture_output=True,
                              env=env or env_for(self.dir), timeout=30)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def record(self, session="one"):
        try:
            with open(os.path.join(self.home, "status", session + ".json"), encoding="utf-8") as handle:
                return json.load(handle)
        except OSError:
            return {}

    def texts(self, count):
        return [reading["text"] for reading in self.owner.readings(count)]


class ReadTest(DshHookCase):
    def test_the_final_reply_is_read_and_the_session_is_named_by_its_folder_and_the_app(self):
        self.assertEqual(self.event("Stop", stop_hook_active=False,
                                    last_assistant_message="I fixed the login check. All tests pass."), "")
        reading = self.owner.readings(1)[0]
        self.assertEqual(reading["kind"], "final")
        self.assertIn("I fixed the login check. All tests pass.", said(reading["text"]))
        record = self.record()
        self.assertEqual((record["agent"], record["name"], record["state"], record["place"]),
                         ("DeepSeek Harness", "Demo app in the DeepSeek Harness app", "done",
                          "the DeepSeek Harness app"))
        # The same end of the turn again reads nothing more.
        self.event("Stop", stop_hook_active=False, last_assistant_message="I fixed the login check. All tests pass.")
        self.assertTrue(self.owner.no_more_readings(1))
        with open(os.path.join(self.home, "dsh", "runs.json"), encoding="utf-8") as handle:
            self.assertEqual(list(json.load(handle)), ["the DeepSeek Harness app"])

    def test_the_update_before_a_call_is_read_once_and_the_final_reply_is_announced_after_it(self):
        call = {"tool_name": "bash", "tool_input": {"description": "List the folder", "command": "ls"}}
        self.event("PreToolUse", tool_use_id="call_1", update="I will list the folder first.", update_id="1.1", **call)
        reading = self.owner.readings(1)[0]
        self.assertEqual(reading["kind"], "update")
        self.assertIn("I will list the folder first.", reading["text"])
        self.assertEqual(self.record()["state"], "working")
        # The same update again, as a second call of the step would bring it, is not read twice.
        self.event("PreToolUse", tool_use_id="call_2", update="I will list the folder first.", update_id="1.1", **call)
        self.assertTrue(self.owner.no_more_readings(1))
        self.event("Stop", stop_hook_active=False, last_assistant_message="The folder has two files.")
        final = self.owner.readings(2)[1]
        self.assertEqual(final["kind"], "final")
        self.assertIn("Final reply", json.dumps(final.get("segments")))

    def test_at_the_level_of_replies_an_update_is_not_read(self):
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as handle:
            json.dump(dict(self.CONFIG, ladder="final"), handle)  # the level `vc hear replies` sets
        self.event("PreToolUse", tool_name="bash", tool_input={"command": "ls"}, tool_use_id="call_1",
                   update="I will list the folder first.", update_id="1.1")
        self.event("Stop", stop_hook_active=False, last_assistant_message="The folder has two files.")
        self.assertEqual([reading["kind"] for reading in self.owner.readings(1)], ["final"])
        self.assertTrue(self.owner.no_more_readings(1))

    def test_a_question_and_a_permission_are_said_and_their_answer_sets_the_session_to_work(self):
        self.event("PreToolUse", tool_name="ask_user_question", tool_use_id="call_2", tool_input=QUESTION,
                   update="I need one answer first.", update_id="1.1")
        self.assertIn("Question, Which one should I keep?", said(self.owner.readings(1)[0]["text"]))
        self.assertEqual((self.record()["state"], self.record()["waits"]),
                         ("waiting", "Question: Which one should I keep?"))
        # The update that led up to the question is not read: the question is the last thing heard.
        self.assertTrue(self.owner.no_more_readings(1))
        self.event("PostToolUse", tool_name="ask_user_question", tool_use_id="call_2")
        self.assertEqual(self.record()["state"], "working")
        self.event("PermissionRequest", tool_name="bash", tool_use_id="call_3",
                   reason="escalate sandbox to danger-full-access: it writes outside the folder",
                   tool_input={"command": "touch /srv/notes.txt", "description": "Create the notes file"})
        line = said(self.owner.readings(2)[1]["text"])
        self.assertIn("Approval needed", line)
        self.assertEqual(self.record()["state"], "waiting")
        self.event("PostToolUse", answered="allowed")
        self.assertEqual(self.record()["state"], "working")

    def test_a_stopped_turn_is_done_and_stopped_and_a_failed_one_is_done(self):
        self.event("Interrupt", reason="aborted")
        record = self.record()
        self.assertEqual((record["state"], record.get("stopped")), ("done", True))
        self.event("UserPromptSubmit", prompt="Try again", turn=None)
        self.event("Interrupt", turn="2", reason="error")
        record = self.record()
        self.assertEqual((record["state"], record.get("stopped")), ("done", None))
        self.assertTrue(self.owner.no_more_readings(0))

    def test_a_scripted_run_of_the_harness_is_not_read_unless_the_user_says_so(self):
        self.event("Stop", session="two", profile="headless", scripted=True, stop_hook_active=False,
                   last_assistant_message="A scripted answer.")
        self.assertTrue(self.owner.no_more_readings(0))
        self.assertEqual(self.record("two"), {})
        self.event("Stop", session="two", profile="headless", scripted=True, stop_hook_active=False,
                   last_assistant_message="A scripted answer.", env=env_for(self.dir, VC_ATTENDED="1", VC_PLACE=""))
        self.assertIn("A scripted answer.", said(self.owner.readings(1)[0]["text"]))
        self.assertEqual(self.record("two")["name"], "Demo app, DeepSeek Harness")

    def test_a_session_that_ends_leaves_the_list(self):
        self.event("Stop", stop_hook_active=False, last_assistant_message="Done, nothing changed.")
        self.owner.readings(1)
        self.event("SessionEnd", turn=None, reason="other")
        self.assertEqual(self.record(), {})


class ElsewhereTest(DshHookCase):
    def test_another_session_pings_by_its_name_and_place_and_the_web_screen_is_the_browser(self):
        self.event("SessionStart", session="two", profile="web", source="startup", turn=None)
        self.event("Stop", session="two", profile="web", stop_hook_active=False,
                   last_assistant_message="The report is ready. It has four sections.")
        ping = said(self.owner.readings(1)[0]["text"])
        self.assertIn("Demo app, DeepSeek Harness in the browser", ping)
        self.assertIn("The report is ready.", ping)
        self.assertEqual(self.record("two")["place"], "the browser")
        # A question there is said after the session's name, through the voice of the session that has it.
        self.event("PreToolUse", session="two", profile="web", tool_name="ask_user_question", tool_use_id="call_9",
                   tool_input=QUESTION)
        asked = said(self.owner.readings(2)[1]["text"])
        self.assertIn("Demo app, DeepSeek Harness in the browser", asked)
        self.assertIn("Which one should I keep?", asked)


class BriefTest(DshHookCase):
    CONFIG = dict(DshHookCase.CONFIG, brief=True)

    def test_the_end_of_a_turn_asks_once_and_the_spoken_version_is_read_in_place_of_the_reply(self):
        answer = json.loads(self.event("Stop", stop_hook_active=False, last_assistant_message=LONG_REPLY))
        self.assertEqual(answer["decision"], "block")
        self.assertIn("spoken version", answer["reason"])
        # While the request runs, a call the agent makes all the same is no work of the session's.
        self.event("PreToolUse", tool_name="bash", tool_input={"command": "ls"}, tool_use_id="call_7",
                   update="Let me look once more.", update_id="1.3")
        self.assertEqual(self.event("Stop", stop_hook_active=True,
                                    last_assistant_message="I fixed the login check. All 212 tests pass."), "")
        reading = self.owner.readings(1)[0]
        self.assertEqual(reading["kind"], "final")
        self.assertIn("All 212 tests pass.", reading["text"])
        self.assertNotIn("expires", reading["text"])
        self.assertTrue(self.owner.no_more_readings(1))

    def test_a_turn_with_no_spoken_version_reads_the_reply_in_full_and_a_plain_reply_is_not_asked_about(self):
        self.event("Stop", stop_hook_active=False, last_assistant_message=LONG_REPLY)
        self.event("Stop", stop_hook_active=True, last_assistant_message="")
        self.assertIn("The cookie expiry is compared now.", self.owner.readings(1)[0]["text"])
        self.assertEqual(self.event("Stop", turn="2", stop_hook_active=False, last_assistant_message="Done. It works."),
                         "")
        self.assertIn("Done. It works.", said(self.owner.readings(2)[1]["text"]))


def session_event(kind, data=None, session="one", header=None, seq=0):
    return {"on": "session/event", "session": {"id": session, "seq": seq, "header": header or {"cwd": CWD}},
            "event": {"type": kind, "data": data or {}}}


def message(text, calls=()):
    blocks = [{"type": "text", "text": text}] if text else []
    blocks += [{"type": "tool-call", "name": name} for name in calls]
    return session_event("assistant/message", {"turn": 1, "step": 1, "message": {"role": "assistant", "content": blocks}})


def prompt(text, agent="one", kind="user"):
    return {"on": "agent/inbox/inserted", "agent": agent,
            "message": {"role": "user", "content": [{"type": "text", "text": text}], "source": {"kind": kind}}}


def call(name, arguments, call_id="call_1", step=1):
    return session_event("tool/call", {"turn": 1, "step": step, "callId": call_id, "name": name,
                                       "arguments": json.dumps(arguments)})


@unittest.skipUnless(NODE, "the plug-in is JavaScript: these tests need Node")
class PluginTest(unittest.TestCase):
    """The plug-in with made-up events of the harness, and a made-up hook that writes down what it is handed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = os.path.join(self.tmp.name, "hook.log")
        self.block = os.path.join(self.tmp.name, "block")
        self.hook = os.path.join(self.tmp.name, "hook.sh")
        with open(self.hook, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\n"
                         "# A made-up hook: it writes the event down, and asks for a spoken version at a turn's first end\n"
                         "# while the file `block` is there.\n"
                         "payload=$(cat)\n"
                         "printf '%%s\\n' \"$payload\" >> %s\n"
                         "case \"$payload\" in *'\"hook_event_name\":\"Stop\"'*'\"stop_hook_active\":false'*)\n"
                         "    if [ -f %s ]; then printf '{\"decision\": \"block\", \"reason\": \"Say it short.\"}'; fi ;;\n"
                         "esac\n" % (self.log, self.block))

    def drive(self, steps, env=None, **script):
        path = os.path.join(self.tmp.name, "script.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(dict(script, steps=steps), handle)
        base_env = {key: value for key, value in os.environ.items() if not key.startswith("VC_")}
        base_env.update(env or {})
        done = subprocess.run([NODE, DRIVER, PLUGIN, self.hook, path], capture_output=True, text=True, timeout=60,
                              env=base_env)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return json.loads(done.stdout)

    def handed(self):
        try:
            with open(self.log, encoding="utf-8") as handle:
                return [json.loads(line) for line in handle if line.strip()]
        except OSError:
            return []

    def names(self):
        return [event["hook_event_name"] for event in self.handed()]

    def test_how_the_harness_was_started_says_its_profile(self):
        app = "/Applications/DeepSeek Harness.app/Contents"
        found = self.drive([], profiles=[
            [app + "/MacOS/DeepSeek Harness", "--expose-internals", app + "/Resources/app.asar/dsh/node_modules/"
             "@deepseek-ai/dsh-desktop-host/lib/index.js", app + "/Resources/app.asar/dsh", "/h/.dsh/profiles/desktop"],
            [app + "/MacOS/DeepSeek Harness", app + "/Resources/app.asar/dsh/node_modules/@deepseek-ai/"
             "dsh-desktop-host/lib/cli.js", "--profile", "headless", "--patch", "/tmp/x.yml", "--json", "run the tests"],
            ["/usr/bin/node", "/h/.npm/_npx/1/node_modules/@deepseek-ai/dsh/lib/bin.js", "web", "--no-open"],
            ["/usr/bin/node", "/h/node_modules/@deepseek-ai/dsh/lib/bin.js", "--patch", "/tmp/x.yml", "rescue"],
            ["/usr/bin/node", "/h/node_modules/@deepseek-ai/dsh/lib/bin.js", "plugin", "--profile", "web", "add", "x"],
            ["/usr/bin/node", "/h/somewhere/else.js"],
        ])["profiles"]
        self.assertEqual(found, ["desktop", "headless", "web", "rescue", "web", ""])

    def test_a_turn_is_told_in_order_with_its_updates_and_its_reply(self):
        out = self.drive([
            session_event("permission/preset", {"preset": "workspace-write"}),
            prompt("Fix the login check"),
            session_event("turn/start", {"turn": 1}),
            # The harness's own notes to the agent are no prompts of the user's.
            prompt("Current runtime context.", kind="runtime-context"),
            message("I will list the folder first.", calls=("bash",)),
            call("bash", {"description": "List the folder", "command": "ls"}),
            call("bash", {"description": "List it again", "command": "ls -l"}, call_id="call_2"),
            message("", calls=("bash",)),
            call("bash", {"description": "Nothing said before this one", "command": "date"}, call_id="call_3", step=2),
            message("The folder has two files."),
            {"on": "agent/turn-stopping", "agent": "one", "turn": 1},
            session_event("turn/end", {"turn": 1, "reason": {"kind": "completed"}}),
            {"on": "agent/disposed", "agent": "one"},
        ], config={"profile": "web"})
        self.assertEqual(out["steers"], [])
        handed = self.handed()
        self.assertEqual([event["hook_event_name"] for event in handed],
                         ["SessionStart", "UserPromptSubmit", "PreToolUse", "Stop", "SessionEnd"])
        start, asked, tool, stop, _end = handed
        self.assertEqual((start["source"], start["session_id"], start["cwd"], start["profile"]),
                         ("startup", "one", CWD, "web"))
        self.assertEqual(asked["prompt"], "Fix the login check")
        self.assertEqual((tool["tool_name"], tool["tool_input"]["command"], tool["update"], tool["update_id"],
                          tool["turn_id"], tool["tool_use_id"]),
                         ("bash", "ls", "I will list the folder first.", "1.1", "1", "call_1"))
        self.assertEqual((stop["last_assistant_message"], stop["stop_hook_active"], stop["turn_id"]),
                         ("The folder has two files.", False, "1"))
        self.assertNotIn("scripted", stop)

    def test_the_hooks_answer_keeps_the_turn_open_and_the_next_end_brings_the_spoken_version(self):
        open(self.block, "w").close()
        out = self.drive([
            session_event("turn/start", {"turn": 3}),
            message(LONG_REPLY),
            {"on": "agent/turn-stopping", "agent": "one", "turn": 3},
            message("I fixed the login check. All 212 tests pass."),
            {"on": "agent/turn-stopping", "agent": "one", "turn": 3},
            session_event("turn/end", {"turn": 3, "reason": {"kind": "completed"}}),
        ])
        self.assertEqual(out["steers"], [{"agent": "one", "message": {
            "role": "user", "content": [{"type": "text", "text": "Say it short."}],
            "source": {"kind": "voice-companion"}}}])
        stops = [event for event in self.handed() if event["hook_event_name"] == "Stop"]
        self.assertEqual([(stop["stop_hook_active"], stop["last_assistant_message"], stop["turn_id"]) for stop in stops],
                         [(False, LONG_REPLY, "3"), (True, "I fixed the login check. All 212 tests pass.", "3")])

    def test_what_waits_for_the_user_is_told_when_it_is_shown_and_when_it_is_answered(self):
        self.drive([
            session_event("turn/start", {"turn": 1}),
            call("bash", {"description": "Write outside", "command": "touch /srv/x", "sandbox_permissions":
                          "danger-full-access", "justification": "It writes outside the folder."}),
            # Decided at once, as a rule decides: the user was never asked.
            session_event("approval/asked", {"id": "a0", "toolName": "bash", "callId": "call_1", "reason": "r"}),
            session_event("approval/decided", {"id": "a0", "outcome": "allowed"}),
            {"wait": 150},
            # Shown to the user, and answered a while later.
            session_event("approval/asked", {"id": "a1", "toolName": "bash", "callId": "call_1",
                                             "reason": "escalate sandbox to danger-full-access"}),
            {"wait": 200},
            session_event("approval/decided", {"id": "a1", "outcome": "rejected"}),
            message("I need one answer first.", calls=("ask_user_question",)),
            call("ask_user_question", QUESTION, call_id="call_2", step=2),
            session_event("tool/result", {"turn": 1, "step": 2, "message": {"role": "tool", "toolCallId": "call_2"}}),
            session_event("turn/end", {"turn": 1, "reason": {"kind": "aborted", "reason": {"kind": "user"}}}),
        ])
        handed = self.handed()
        self.assertEqual([event["hook_event_name"] for event in handed],
                         ["SessionStart", "PermissionRequest", "PostToolUse", "PreToolUse", "PostToolUse", "Interrupt"])
        _start, permission, answered, question, replied, stopped = handed
        self.assertEqual((permission["tool_name"], permission["tool_input"]["description"], permission["reason"]),
                         ("bash", "Write outside", "escalate sandbox to danger-full-access"))
        self.assertEqual(answered["answered"], "rejected")
        self.assertEqual((question["tool_name"], question["tool_input"], question["update"]),
                         ("ask_user_question", QUESTION, "I need one answer first."))
        self.assertEqual((replied["tool_name"], replied["tool_use_id"]), ("ask_user_question", "call_2"))
        self.assertEqual(stopped["reason"], "aborted")

    def test_a_reply_that_more_work_followed_is_not_the_turns_reply(self):
        self.drive([
            session_event("turn/start", {"turn": 1}),
            message("Here is the answer."),
            message("One more look.", calls=("bash",)),
            call("bash", {"description": "Look again", "command": "ls"}),
            {"on": "agent/turn-stopping", "agent": "one", "turn": 1},
        ])
        stop = self.handed()[-1]
        self.assertEqual((stop["hook_event_name"], stop["last_assistant_message"]), ("Stop", ""))

    def test_a_helper_agents_session_says_nothing(self):
        helper = {"cwd": CWD, "parentSession": "one", "origin": "subagent", "delegationDepth": 1}
        self.drive([
            session_event("permission/preset", {}, session="child", header=helper),
            prompt("Look at the tests", agent="child"),
            session_event("turn/start", {"turn": 1}, session="child", header=helper),
            session_event("assistant/message", {"turn": 1, "step": 1, "message": {"content": [
                {"type": "text", "text": "The tests pass."}]}}, session="child", header=helper),
            {"on": "agent/turn-stopping", "agent": "child", "turn": 1},
            {"on": "agent/disposed", "agent": "child"},
        ])
        self.assertEqual(self.handed(), [])

    def test_a_scripted_profile_starts_no_hook_unless_somebody_listens(self):
        steps = [prompt("Run the tests"), session_event("turn/start", {"turn": 1}), message("All tests pass."),
                 {"on": "agent/turn-stopping", "agent": "one", "turn": 1}]
        out = self.drive(steps, config={"profile": "headless"})
        self.assertEqual((self.handed(), out["listens"]), ([], []))
        self.drive(steps, config={"profile": "web"}, env={"VC_OFF": "1"})
        self.assertEqual(self.handed(), [])
        self.drive(steps, config={"profile": "headless"}, env={"VC_ATTENDED": "1"})
        self.assertEqual(self.names(), ["SessionStart", "UserPromptSubmit", "Stop"])
        self.assertTrue(all(event["scripted"] is True for event in self.handed()))

    def test_a_hook_that_does_not_answer_does_not_hold_the_turn(self):
        with open(self.hook, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\ncat > /dev/null\nsleep 30\n")
        started = time.time()
        out = self.drive([session_event("turn/start", {"turn": 1}), message("All tests pass."),
                          {"on": "agent/turn-stopping", "agent": "one", "turn": 1}], config={"quick": 300}, settle=50)
        self.assertEqual(out["steers"], [])
        self.assertLess(time.time() - started, 10)


if __name__ == "__main__":
    unittest.main()


# The legacy fixtures above are POSIX-only; on Windows every test in this module is reported as
# skipped with its reason, rather than failing at import. Windows-specific coverage lives in
# test_windows.py and the engine's Windows suites.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
