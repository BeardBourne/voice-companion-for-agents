#!/usr/bin/env python3
"""Voice Companion in Codex: the hooks as Codex runs them, with inputs of the shapes Codex 0.178.0 sends.

Every id, path and text here is made up; the shapes are those Codex sent on a test bench. A stand-in controller
(recorder.py) writes down what the hooks hand the voice, so nothing is heard.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

_WINDOWS_SKIP = "legacy Codex hook fixtures assume POSIX shell and executable scripts; tests.test_windows covers Windows"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the launchers, and the hooks
# file it reads.
REACHES = ["bin", "hooks"]
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]

import recorder  # noqa: E402
import test_hook as base  # noqa: E402
import test_reliability as helpers  # noqa: E402
from vc_agents import harness  # noqa: E402
from vc_agents.codex import install  # noqa: E402
from vc_agents.codex import rollout  # noqa: E402

HOOK = os.path.join(ROOT, "bin", "vc-hook")
CWD = "/work/demo-app"
TURN = "019f0000-0000-7000-8000-0000000000a1"
LONG_REPLY = ("I fixed the login check in `auth/session.py`. The cookie expiry is compared now.\n\n"
              "- **Cause:** the check ignored `expires_at`.\n- **Tests:** 212 passed.")


def said(text):
    """A reading as words: without the voice's commands, such as its pauses, and with single spaces."""
    return " ".join(re.sub(r"\[\[[^\]]*\]\]", " ", text or "").split())


def rollout_lines(originator="codex-tui", turn=TURN, commentary=(), final=None):
    """A made-up Codex record of a session: its first line, a turn, the agent's notes before tool calls, a reply."""
    lines = [{"timestamp": "2026-12-17T10:00:00.000Z", "type": "session_meta",
              "payload": {"id": "019f0000-0000-7000-8000-000000000001", "originator": originator, "cwd": CWD,
                          "base_instructions": {"text": "x" * 3000}}},
             {"type": "turn_context", "payload": {"turn_id": turn, "cwd": CWD}},
             {"type": "response_item", "payload": {"type": "message", "role": "user",
                                                   "content": [{"type": "input_text", "text": "Fix the login check"}]}}]
    for number, text in enumerate(commentary, 1):
        lines.append({"type": "response_item", "payload": {
            "type": "message", "id": "msg_c%d" % number, "role": "assistant", "phase": "commentary",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
            "internal_chat_message_metadata_passthrough": {"turn_id": turn}}})
        lines.append({"type": "response_item", "payload": {"type": "function_call", "name": "exec_command",
                                                           "arguments": "{\"cmd\": \"ls\"}", "call_id": "call_%d" % number}})
    if final:
        lines.append({"type": "response_item", "payload": {
            "type": "message", "id": "msg_f", "role": "assistant", "phase": "final_answer",
            "content": [{"type": "output_text", "text": final, "annotations": []}],
            "internal_chat_message_metadata_passthrough": {"turn_id": turn}}})
    return lines


def write_rollout(folder, name="rollout-2026-12-17T10-00-00-019f0000-0000-7000-8000-000000000001.jsonl", **kind):
    path = os.path.join(folder, "sessions", "2026", "12", "17", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for line in rollout_lines(**kind):
            handle.write(json.dumps(line) + "\n")
        handle.write("{not json at all\n")
    return path


class HarnessTest(unittest.TestCase):
    def test_codex_is_told_by_its_record_its_turn_or_the_launcher(self):
        self.assertTrue(harness.codex({"transcript_path": "/h/sessions/2026/12/17/rollout-2026-12-17T10-x.jsonl"}, {}))
        self.assertTrue(harness.codex({"turn_id": TURN, "hook_event_name": "Stop"}, {}))
        self.assertTrue(harness.codex({}, {"VC_AGENT": "codex"}))
        self.assertFalse(harness.codex({"transcript_path": "/h/.claude/projects/-w/abc.jsonl", "prompt_id": "p1"}, {}))
        self.assertFalse(harness.codex({"turn_id": "t", "prompt_id": "p1"}, {}))
        self.assertFalse(harness.codex({"transcript_path": "/h/sessions/rollout-1.jsonl"}, {"VC_AGENT": "claude-code"}))
        self.assertFalse(harness.codex("not a dict", {}))


class RolloutTest(unittest.TestCase):
    def test_the_notes_of_a_turn_and_the_final_replies_are_read_and_nothing_else(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_rollout(tmp, commentary=("I will list the folder first.", "Now the tests."), final="Done.")
            self.assertEqual(rollout.commentary(path, TURN), [("msg_c1", "I will list the folder first."),
                                                              ("msg_c2", "Now the tests.")])
            self.assertEqual(rollout.commentary(path, "another turn"), [])
            self.assertEqual(rollout.final_answers(path), [(TURN, "Done.")])
            self.assertEqual(rollout.originator(path), "codex-tui")

    def test_a_record_that_cannot_be_read_says_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "rollout-gone.jsonl")
            self.assertEqual((rollout.commentary(missing, TURN), rollout.final_answers(missing),
                              rollout.originator(missing)), ([], [], ""))
            odd = os.path.join(tmp, "rollout-odd.jsonl")
            with open(odd, "wb") as handle:
                handle.write(b"\xff\xfe[1, 2]\n\"text\"\n{\"type\": \"response_item\", \"payload\": 3}\n")
            self.assertEqual((rollout.commentary(odd, TURN), rollout.final_answers(odd)), ([], []))


class InstallTest(unittest.TestCase):
    """`vc codex install` and `remove` in a made-up Codex folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.codex = os.path.join(self.tmp.name, "codex")
        os.makedirs(self.codex)
        self.env = dict(os.environ, VC_HOME=os.path.join(self.tmp.name, "home"), CODEX_HOME=self.codex)

    def vc(self, *args):
        done = subprocess.run(["sh", os.path.join(ROOT, "bin", "vc"), "codex"] + list(args), capture_output=True,
                              text=True, env=self.env, timeout=30)
        return done.returncode, done.stdout

    def hooks(self):
        with open(os.path.join(self.codex, "hooks.json"), encoding="utf-8") as handle:
            return json.load(handle)["hooks"]

    def test_the_hooks_are_merged_with_the_users_own_and_taken_out_again(self):
        own = {"type": "command", "command": "/usr/local/bin/my-stop-hook", "timeout": 5}
        with open(os.path.join(self.codex, "hooks.json"), "w", encoding="utf-8") as handle:
            json.dump({"hooks": {"Stop": [{"hooks": [own]}]}, "note": "mine"}, handle)
        code, said = self.vc("install")
        self.assertEqual(code, 0, said)
        self.assertIn("Trust all", said)
        self.assertIn("--profile", said)
        hooks = self.hooks()
        self.assertEqual(sorted(hooks), sorted(event for event, _name in install.EVENTS))
        self.assertEqual(hooks["Stop"][0]["hooks"][0], own)
        launcher = os.path.join(self.env["VC_HOME"], "codex", "vc-hook")
        self.assertIn(launcher, hooks["Stop"][1]["hooks"][0]["command"])
        self.assertTrue(hooks["Stop"][1]["hooks"][0]["command"].endswith(" reply"))
        self.assertTrue(os.access(launcher, os.X_OK))
        # Again: nothing moves, since Codex keeps the trust of a hook by its place in the file too.
        before = self.hooks()
        self.assertEqual(self.vc("install")[0], 0)
        self.assertEqual(self.hooks(), before)
        code, said = self.vc("remove")
        self.assertEqual(code, 0, said)
        with open(os.path.join(self.codex, "hooks.json"), encoding="utf-8") as handle:
            left = json.load(handle)
        self.assertEqual(left, {"hooks": {"Stop": [{"hooks": [own]}]}, "note": "mine"})
        self.assertFalse(os.path.exists(launcher))

    def test_a_file_that_was_ours_alone_goes_and_a_broken_one_is_left_alone(self):
        self.assertEqual(self.vc("install")[0], 0)
        self.assertEqual(self.vc("remove")[0], 0)
        self.assertFalse(os.path.exists(os.path.join(self.codex, "hooks.json")))
        with open(os.path.join(self.codex, "hooks.json"), "w", encoding="utf-8") as handle:
            handle.write("{broken")
        code, said = self.vc("install")
        self.assertEqual(code, 1)
        self.assertIn("left as it is", said)

    def ran(self, session, place):
        """A hook of the hooks file runs under Codex, in a session at `place`, as Codex would run it."""
        env = dict(self.env, VC_AGENT="codex", VC_PLACE=place, VC_MEDIA="0", VC_SAY=os.path.join(self.tmp.name, "x"))
        payload = {"session_id": session, "transcript_path": os.path.join(self.codex, "rollout-none.jsonl"),
                   "cwd": CWD, "hook_event_name": "SessionStart", "source": "startup", "model": "m"}
        done = subprocess.run(["sh", HOOK, "start"], input=json.dumps(payload), capture_output=True, text=True,
                              env=env, timeout=30)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def assert_not_run(self, said):
        self.assertIn("Codex has not run them since they were written", said)
        self.assertIn("no --profile", said)
        self.assertIn("once more in each profile", said)
        self.assertIn("cannot see whether Codex trusts them", said)
        self.assertNotRegex(said, r"(?m)(^|\. )Codex trusts")  # never said as a fact
        self.assertNotIn("Codex ran", said)

    def test_a_run_is_noted_at_most_once_a_minute_for_each_place(self):
        code = ("import sys; sys.path[:0] = [%r, %r]\nfrom vc_agents.codex import install as i\n"
                "print([i.note_run('hooks-file', 'the terminal', 1000), i.note_run('hooks-file', 'the terminal', 1030),"
                " i.note_run('hooks-file', 'VS Code', 1030), i.note_run('hooks-file', 'the terminal', 1061)])"
                % (ROOT, ENGINE))
        done = subprocess.run([sys.executable, "-c", code], env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.stdout.strip(), "[True, False, True, True]", done.stderr)

    def test_nothing_ran_yet_says_what_to_do_and_claims_no_trust(self):
        code, said = self.vc("install")
        self.assertEqual(code, 0, said)
        self.assert_not_run(said)
        self.assert_not_run(self.vc()[1])

    def test_a_run_before_the_hooks_were_written_does_not_count(self):
        self.ran("s-before", "the terminal")
        code, said = self.vc("install")
        self.assert_not_run(said)
        self.assert_not_run(self.vc()[1])

    def test_a_run_after_the_install_is_shown_with_its_place_and_the_places_not_seen(self):
        self.vc("install")
        self.ran("s-one", "the terminal")
        said = self.vc()[1]
        self.assertRegex(said, r"Codex ran them in the terminal \(today \d\d:\d\d\)\n")
        self.assertIn("Not seen yet: the Codex app, VS Code", said)
        self.assertNotIn("Codex has not run them", said)
        # Typed again, the hooks file is not written again, so the run still counts.
        code, again = self.vc("install")
        self.assertIn("were in", again)
        self.assertRegex(again, r"Codex ran them in the terminal \(today \d\d:\d\d\)\.\nNot seen yet: the Codex app, "
                                r"VS Code\.")

    def test_runs_in_two_places_are_each_shown(self):
        self.vc("install")
        self.ran("s-one", "the terminal")
        self.ran("s-two", "VS Code")
        said = self.vc()[1]
        self.assertRegex(said, r"Codex ran them in VS Code \(today \d\d:\d\d\), the terminal \(today \d\d:\d\d\)")
        self.assertIn("Not seen yet: the Codex app", said)

    def test_entries_left_in_codexs_settings_prove_nothing(self):
        # Trust entries at our places, from other hooks of an earlier test: their hashes no longer fit.
        path = os.path.join(self.codex, "hooks.json")
        events = ("session_start", "user_prompt_submit", "pre_tool_use", "permission_request", "post_tool_use",
                  "stop", "interrupt", "session_end")
        with open(os.path.join(self.codex, "config.toml"), "w", encoding="utf-8") as handle:
            handle.write('model = "m"\n\n[hooks.state]\n\n' + "".join(
                '[hooks.state."%s:%s:0:0"]\ntrusted_hash = "sha256:0011"\n\n' % (path, event) for event in events))
        code, said = self.vc("install")
        self.assert_not_run(said)
        self.assert_not_run(self.vc()[1])

    def test_the_plugin_way_in_claims_no_trust_either(self):
        with open(os.path.join(self.codex, "config.toml"), "w", encoding="utf-8") as handle:
            handle.write('[plugins."voice-companion@voice-companion"]\nenabled = true\n\n'
                         '[hooks.state."voice-companion@voice-companion:hooks/hooks.json:stop:0:0"]\n'
                         'trusted_hash = "sha256:11"\ntrusted_content_hash = "sha256:22"\n')
        said = self.vc()[1]
        self.assertIn("Codex plugin voice-companion@voice-companion, version", said)
        self.assertIn("Codex has not run its hooks at this version", said)
        self.assertNotIn("hooks trusted", said)


def env_for(tmp, **extra):
    env = {key: value for key, value in os.environ.items() if not key.startswith(("CLAUDE_", "VC_", "CODEX_"))}
    env.update(VC_HOME=os.path.join(tmp, "home"), VC_MEDIA="0", VC_SAY=os.path.join(tmp, "no-say"),
               VC_PLACE="the terminal", CODEX_HOME=os.path.join(tmp, "codex"), VC_IDLE_EXIT="60")
    env.update(extra)
    return env


class CodexHookCase(unittest.TestCase):
    """Session "one" is a Codex session in the terminal, and has the voice; its controller is a stand-in."""

    CONFIG = {"ladder": "updates", "voice": "Samantha (English (US))"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(base.clean_tmp, self.tmp)
        self.dir = self.tmp.name
        self.addCleanup(helpers.stop_controllers, self.dir)
        self.home = os.path.join(self.dir, "home")
        os.makedirs(self.home)
        os.makedirs(os.path.join(self.dir, "codex"))
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as handle:
            json.dump(self.CONFIG, handle)
        open(os.path.join(self.home, "first-run"), "a").close()
        self.record_path = write_rollout(os.path.join(self.dir, "codex"))
        self.owner = recorder.Recorder(self.dir, "one")
        self.addCleanup(self.owner.stop)
        self.event("start", "SessionStart", source="startup", turn=None)
        self.event("start", "UserPromptSubmit", prompt="Fix the login check")

    def event(self, script, name, session="one", turn=TURN, env=None, **fields):
        payload = {"session_id": session, "transcript_path": self.record_path, "cwd": CWD, "hook_event_name": name,
                   "model": "gpt-test", "permission_mode": "default"}
        if turn:
            payload["turn_id"] = turn
        payload.update(fields)
        done = subprocess.run(["sh", HOOK, script], input=json.dumps(payload), text=True, capture_output=True,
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


class ReadTest(CodexHookCase):
    def test_the_final_reply_is_read_and_the_session_is_named_by_its_folder_and_place(self):
        self.assertEqual(self.event("reply", "Stop", stop_hook_active=False,
                                    last_assistant_message="I fixed the login check. All tests pass."), "")
        reading = self.owner.readings(1)[0]
        self.assertEqual(reading["kind"], "final")
        self.assertIn("I fixed the login check. All tests pass.", said(reading["text"]))
        record = self.record()
        self.assertEqual((record["agent"], record["name"], record["state"], record["place"]),
                         ("Codex", "Demo app, Codex in the terminal", "done", "the terminal"))
        # The same Stop again reads nothing more.
        self.event("reply", "Stop", stop_hook_active=False, last_assistant_message="I fixed the login check. All tests pass.")
        self.assertTrue(self.owner.no_more_readings(1))

    def test_a_permission_and_a_question_are_said(self):
        self.event("prompt", "PermissionRequest", tool_name="Bash",
                   tool_input={"command": "touch notes.txt", "description": "Create the notes file"})
        self.assertIn("Approval needed", self.owner.readings(1)[0]["text"])
        self.assertEqual(self.record()["state"], "waiting")
        self.event("step", "PostToolUse", tool_name="Bash", tool_input={"command": "touch notes.txt"},
                   tool_response="", tool_use_id="call_1")
        self.assertEqual(self.record()["state"], "working")
        self.event("reply", "PreToolUse", tool_name="request_user_input", tool_use_id="call_2",
                   tool_input={"questions": [{"id": "q1", "header": "Pick", "question": "Which one should I keep?",
                                              "options": [{"label": "A", "description": "first"}]}]})
        self.assertIn("Question, Which one should I keep?", said(self.owner.readings(2)[1]["text"]))
        self.assertEqual(self.record()["waits"], "Question: Which one should I keep?")

    def test_the_updates_of_the_turn_are_read_once_from_codexs_record(self):
        self.record_path = write_rollout(os.path.join(self.dir, "codex"), commentary=("I will list the folder first.",))
        self.event("reply", "PreToolUse", tool_name="Bash", tool_input={"command": "ls"}, tool_use_id="call_3")
        reading = self.owner.readings(1)[0]
        self.assertEqual(reading["kind"], "update")
        self.assertIn("I will list the folder first.", reading["text"])
        self.event("reply", "PreToolUse", tool_name="Bash", tool_input={"command": "ls -l"}, tool_use_id="call_4")
        self.assertTrue(self.owner.no_more_readings(1))
        self.event("reply", "Stop", stop_hook_active=False, last_assistant_message="The folder has two files.")
        final = self.owner.readings(2)[1]
        self.assertEqual(final["kind"], "final")
        self.assertIn("Final reply", json.dumps(final.get("segments")))

    def test_a_record_that_cannot_be_read_breaks_nothing(self):
        self.record_path = os.path.join(self.dir, "codex", "rollout-missing.jsonl")
        self.event("reply", "PreToolUse", tool_name="Bash", tool_input={"command": "ls"}, tool_use_id="call_5")
        self.event("reply", "Stop", stop_hook_active=False, last_assistant_message="Done, nothing changed.")
        self.assertEqual([r["kind"] for r in self.owner.readings(1)], ["final"])

    def test_confirm_does_nothing_in_codex(self):
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as handle:
            json.dump(dict(self.CONFIG, confirm=True), handle)
        self.assertEqual(self.event("confirm", "UserPromptSubmit", prompt="Delete the old branch"), "")
        self.assertEqual(self.event("confirm", "PreToolUse", tool_name="Bash", tool_input={"command": "ls"}), "")

    def test_codex_exec_is_a_scripted_run_and_is_not_read(self):
        self.record_path = write_rollout(os.path.join(self.dir, "codex"), name="rollout-exec.jsonl",
                                         originator="codex_exec")
        self.event("start", "SessionStart", session="two", source="startup", turn=None)
        self.event("reply", "Stop", session="two", stop_hook_active=False, last_assistant_message="Scripted reply.")
        self.assertTrue(self.owner.no_more_readings(0))
        self.assertEqual(self.record("two"), {})
        self.event("reply", "Stop", session="two", stop_hook_active=False, last_assistant_message="Scripted reply.",
                   env=env_for(self.dir, VC_ATTENDED="1"))
        self.assertIn("Scripted reply.", self.owner.readings(1)[0]["text"])

    def test_a_session_that_ends_leaves_the_list_and_its_last_reading_is_not_cut(self):
        self.event("reply", "Stop", stop_hook_active=False, last_assistant_message="All done here.")
        self.owner.readings(1)
        self.event("session", "SessionEnd", turn=None, reason="other")
        self.assertEqual(self.record(), {})
        self.assertEqual([c for c in self.owner.every() if c.get("cmd") == "shutdown"], [])

    def test_the_terminal_program_of_codex_is_the_terminal_when_nothing_else_tells(self):
        self.event("start", "SessionStart", session="four", source="startup", turn=None,
                   env=env_for(self.dir, VC_PLACE=""))
        self.assertEqual(self.record("four")["name"], "Demo app, Codex in the terminal")

    def test_an_interrupted_turn_reads_as_done_and_stopped(self):
        self.event("session", "Interrupt")
        record = self.record()
        self.assertEqual((record["state"], record.get("stopped")), ("done", True))


class ElsewhereTest(CodexHookCase):
    def test_another_session_pings_by_its_name_and_place_and_two_of_one_name_are_told_apart(self):
        self.event("start", "SessionStart", session="two", source="startup", turn=None,
                   env=env_for(self.dir, VC_PLACE="VS Code"))
        self.event("reply", "Stop", session="two", stop_hook_active=False, last_assistant_message="The parser is done.",
                   env=env_for(self.dir, VC_PLACE="VS Code"))
        self.assertEqual(self.record("two")["name"], "Demo app, Codex in VS Code")
        self.assertIn("Codex in V S Code replied, The parser is done.", said(self.owner.readings(1)[0]["text"]))
        # A third session in the same folder and place as "one": each is called by the first words of its prompt.
        self.event("start", "SessionStart", session="three", source="startup", turn=None)
        self.event("start", "UserPromptSubmit", session="three", prompt="Write the release notes for 0.3")
        self.event("start", "UserPromptSubmit", session="one", prompt="Fix the login check")
        self.event("reply", "Stop", session="three", stop_hook_active=False, last_assistant_message="Notes written.")
        self.assertIn("Demo app, write the release notes, Codex in the terminal replied, Notes written.",
                      said(self.owner.readings(2)[1]["text"]))
        self.assertEqual(self.record("one")["name"], "Demo app, fix the login check, Codex in the terminal")

    def test_old_sessions_leave_the_list_by_age(self):
        self.event("start", "SessionStart", session="old", source="startup", turn=None)
        script = ("import json, os, sys, time; sys.path[:0] = [%r, %r]\n"
                  "from vc_agents.codex import sessions\n"
                  "print(json.dumps(sessions.prune(time.time() + sessions.AGE + 60)))\n") % (ROOT, ENGINE)
        done = subprocess.run([sys.executable, "-c", script], env=env_for(self.dir), capture_output=True, text=True,
                              timeout=30)
        self.assertEqual(sorted(json.loads(done.stdout)), ["old", "one"])
        self.assertEqual((self.record("old"), self.record("one")), ({}, {}))
        # A session that comes back after a long quiet keeps its name: its own event never takes it out.
        self.event("start", "SessionStart", session="back", source="resume", turn=None)
        script = script.replace("sessions.AGE + 60)", "sessions.AGE + 60, keep='back')")
        done = subprocess.run([sys.executable, "-c", script], env=env_for(self.dir), capture_output=True, text=True,
                              timeout=30)
        self.assertEqual(json.loads(done.stdout), [])
        self.assertEqual(self.record("back")["name"], "Demo app, Codex in the terminal")


class BriefTest(CodexHookCase):
    CONFIG = dict(CodexHookCase.CONFIG, brief=True)

    def test_the_stop_asks_once_and_the_spoken_version_is_read_in_place_of_the_reply(self):
        answer = json.loads(self.event("reply", "Stop", stop_hook_active=False, last_assistant_message=LONG_REPLY))
        self.assertEqual(answer["decision"], "block")
        self.assertIn("spoken version", answer["reason"])
        self.assertEqual(self.event("reply", "Stop", stop_hook_active=True,
                                    last_assistant_message="I fixed the login check. All 212 tests pass."), "")
        reading = self.owner.readings(1)[0]
        self.assertEqual(reading["kind"], "final")
        self.assertIn("All 212 tests pass.", reading["text"])
        self.assertNotIn("expires", reading["text"])
        self.assertTrue(self.owner.no_more_readings(1))

    def test_a_turn_with_no_spoken_version_reads_the_reply_in_full(self):
        self.event("reply", "Stop", stop_hook_active=False, last_assistant_message=LONG_REPLY)
        self.event("reply", "Stop", stop_hook_active=True, last_assistant_message="")
        self.assertIn("The cookie expiry is compared now.", self.owner.readings(1)[0]["text"])

    def test_no_second_stop_reads_the_reply_in_full_after_the_wait(self):
        env = env_for(self.dir, VC_CODEX_BRIEF_WAIT="1")
        self.event("reply", "Stop", stop_hook_active=False, last_assistant_message=LONG_REPLY, env=env)
        self.assertIn("The cookie expiry is compared now.", self.owner.readings(1, timeout=10)[0]["text"])
        # The Stop that comes too late reads nothing more.
        self.event("reply", "Stop", stop_hook_active=True, last_assistant_message="Late spoken version.", env=env)
        self.assertTrue(self.owner.no_more_readings(1))

    def test_a_plain_reply_is_read_as_it_is_and_a_new_prompt_drops_a_held_one(self):
        self.assertEqual(self.event("reply", "Stop", stop_hook_active=False, last_assistant_message="Done. It works."),
                         "")
        self.assertIn("Done. It works.", said(self.owner.readings(1)[0]["text"]))
        env = env_for(self.dir, VC_CODEX_BRIEF_WAIT="2")
        self.event("reply", "Stop", turn="turn-2", stop_hook_active=False, last_assistant_message=LONG_REPLY, env=env)
        self.event("start", "UserPromptSubmit", turn="turn-3", prompt="Never mind", env=env)
        time.sleep(3)
        self.assertTrue(self.owner.no_more_readings(1))


if __name__ == "__main__":
    unittest.main()


# The legacy fixtures above are POSIX-only; on Windows every test in this module is reported as
# skipped with its reason, rather than failing at import. Windows-specific coverage lives in
# test_windows.py and the engine's Windows suites.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
