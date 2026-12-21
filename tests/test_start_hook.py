#!/usr/bin/env python3
"""The hook at the start of a session and of each turn: commands, the lines for the user, and nothing for the agent."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the `vc` launcher; the hooks
# are started by their file names.
REACHES = ["bin"]
HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "start_hook.py")
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]
import recorder  # noqa: E402
import test_hook as base  # noqa: E402
import test_reliability as helpers  # noqa: E402
from vc_agents import kinds  # noqa: E402
from vc_agents.claude_code import start_hook  # noqa: E402

# A voice that writes down what it is asked to say: nothing a test of this hook does can be heard.
STUB_SAY = """#!/bin/sh
cat >> "$VC_SAY_LOG"
"""


def run(payload, tmp, config=None, first_run=True, extra_env=None):
    home_dir = os.path.join(tmp, "home")
    os.makedirs(home_dir, exist_ok=True)
    if config is not None:
        with open(os.path.join(home_dir, "config.json"), "w", encoding="utf-8") as handle:
            json.dump(config, handle)
    if first_run:
        # Most tests are about something else; the first-run line has its own.
        open(os.path.join(home_dir, "first-run"), "a").close()
    stub = base.say_stub_path(tmp)
    if not os.path.exists(stub):
        base.write_say(tmp)
    env = dict(os.environ)
    for name in ("CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT", "VC_OFF", "VC_CONFIG"):
        env.pop(name, None)
    env.update(VC_HOME=home_dir, VC_SAY=stub, VC_SAY_LOG=os.path.join(tmp, "say.log"), VC_MEDIA="0")
    env.update(extra_env or {})
    return subprocess.run(
        [sys.executable, HOOK],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        env=env,
        timeout=10,
    )


def stand_in_voice(tmp, test):
    """On Linux a voice is there only once a speech engine is installed (start_hook._has_voice): give the private
    home a stand-in eSpeak NG, a program that says nothing, so the first-run line is said as on a Mac."""
    stub = os.path.join(tmp, "espeak-stub")
    with open(stub, "w", encoding="utf-8") as handle:
        handle.write("#!/bin/sh\ncat >/dev/null\n")
    os.chmod(stub, 0o755)
    engine = os.path.join(tmp, "home", "engines", "espeak")
    os.makedirs(engine, exist_ok=True)
    with open(os.path.join(engine, "installed.json"), "w", encoding="utf-8") as handle:
        json.dump({"engine": "espeak"}, handle)
    patch = mock.patch.dict(os.environ, VC_ESPEAK=stub)
    patch.start()
    test.addCleanup(patch.stop)


def output(result):
    if not result.stdout.strip():
        return None
    return json.loads(result.stdout)


class NothingForTheAgentTest(unittest.TestCase):
    """In Read mode the conversation is what it would be without the plugin: the hook adds nothing to it."""

    EVENTS = (
        {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"},
        {"hook_event_name": "SessionStart", "session_id": "s1", "source": "compact"},
        {"hook_event_name": "SessionStart", "session_id": "s1", "source": "resume"},
        {"hook_event_name": "SessionStart", "session_id": "s1", "source": "clear", "cwd": "/work/app"},
        {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "fix the login bug"},
    )

    def test_no_event_writes_a_single_byte_once_the_first_run_is_over(self):
        for payload in self.EVENTS:
            with helpers.temporary_home() as tmp:
                for _again in range(2):
                    result = run(payload, tmp)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""), payload)

    def test_the_lines_for_the_user_never_reach_the_agent(self):
        with helpers.temporary_home() as tmp:
            stand_in = recorder.Recorder(tmp, "s1")
            self.addCleanup(stand_in.stop)
            first = output(run(self.EVENTS[0], tmp, first_run=False))
            self.assertEqual(list(first), ["systemMessage"])
            # Another session is told nothing: it pings, and a message there moves the voice.
            self.assertIsNone(output(run({"hook_event_name": "SessionStart", "session_id": "two",
                                          "source": "startup"}, tmp)))

    def test_the_mode_and_the_rung_change_nothing_for_the_agent(self):
        for ladder in ("final", "updates", "steps"):
            with helpers.temporary_home() as tmp:
                # At the rung of steps a prompt arms the heartbeat in a controller, here a stand-in.
                stand_in = recorder.Recorder(tmp, "s1")
                try:
                    result = run(self.EVENTS[-1], tmp, config={"mode": "read", "ladder": ladder})
                    self.assertEqual(result.stdout, "", ladder)
                    if ladder == "steps":
                        self.assertTrue(stand_in.commands("heartbeat")[0]["on"])
                finally:
                    stand_in.stop()

    def test_a_helper_agent_is_left_alone(self):
        with helpers.temporary_home() as tmp:
            payload = dict(self.EVENTS[0], agent_id="agent-1")
            self.assertEqual(run(payload, tmp, first_run=False).stdout, "")
            self.assertFalse(os.path.exists(os.path.join(tmp, "home", "owner.json")))

    def test_a_scripted_run_is_left_alone(self):
        with helpers.temporary_home() as tmp:
            for extra in ({"CLAUDE_CODE_SESSION_ATTENDED": "0"}, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, {"VC_OFF": "1"}):
                result = run(self.EVENTS[0], tmp, first_run=False, extra_env=extra)
                self.assertEqual((result.returncode, result.stdout), (0, ""), extra)
            # It did not take the voice either, and the first-run line is still to come.
            self.assertFalse(os.path.exists(os.path.join(tmp, "home", "owner.json")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "home", "first-run")))


def owner_of(tmp):
    """The key of the session that owns the voice, as the record says."""
    try:
        with open(os.path.join(tmp, "home", "owner.json"), encoding="utf-8") as handle:
            return json.load(handle).get("session")
    except OSError:
        return None


def current_of(tmp):
    """The session marked current, which the media keys act on."""
    try:
        with open(os.path.join(tmp, "home", "current"), encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return None


def record_of(tmp, session):
    """The record of where a session stands, for Next."""
    try:
        with open(os.path.join(tmp, "home", "status", session + ".json"), encoding="utf-8") as handle:
            return json.load(handle)
    except OSError:
        return {}


class SessionsTest(unittest.TestCase):
    """The voice follows the session the user last sent a message in, silently ()."""

    def start(self, tmp, session, cwd="/work/app"):
        return run({"hook_event_name": "SessionStart", "session_id": session, "source": "startup", "cwd": cwd}, tmp)

    def prompt(self, tmp, session, prompt="fix the login bug", **extra):
        return run(dict({"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": prompt}, **extra), tmp)

    def test_the_users_message_moves_the_voice_and_the_keys_silently(self):
        with helpers.temporary_home() as tmp:
            self.start(tmp, "one")
            self.start(tmp, "two")
            self.assertEqual(owner_of(tmp), "one")  # the first session to start, while nobody had it
            moved = self.prompt(tmp, "two")
            self.assertEqual((moved.returncode, moved.stdout), (0, ""))  # nothing shown, nothing said
            self.assertEqual((owner_of(tmp), current_of(tmp)), ("two", "two"))
            self.prompt(tmp, "one", "and the other bug")
            self.assertEqual((owner_of(tmp), current_of(tmp)), ("one", "one"))

    def test_the_session_it_left_stops_reading_and_its_controller_stays(self):
        with helpers.temporary_home() as tmp:
            stand_in = recorder.Recorder(tmp, "one")
            self.addCleanup(stand_in.stop)
            self.start(tmp, "one")
            self.prompt(tmp, "two")
            sent = [payload.get("cmd") for payload in stand_in.every() if payload.get("cmd") != "ping"]
            self.assertEqual(sent, ["interrupt"])  # its list stays: the voice may come back to it

    def test_prompts_nobody_typed_never_move_the_voice(self):
        with helpers.temporary_home() as tmp:
            self.start(tmp, "one")
            for prompt, extra in (
                    ("<task-notification><task-id>a1</task-id><status>completed</status></task-notification>", {}),
                    ("[SYSTEM NOTIFICATION] The scheduled task ran.", {}),
                    ("  <teammate-message>done</teammate-message>", {}),
                    ("check the build", {"source": "schedule_wakeup"}),
                    ("check the build", {"source": "system"}),
                    ("/vc status", {}),
                    ("/voice-companion:vc next", {}),
                    ("   ", {})):
                self.prompt(tmp, "two", prompt, **extra)
                self.assertEqual(owner_of(tmp), "one", prompt)
            # A prompt of the user's that says where it comes from moves it, from any app.
            self.prompt(tmp, "two", "go on", source="user")
            self.assertEqual(owner_of(tmp), "two")
            self.prompt(tmp, "one", "go on", source="sdk")
            self.assertEqual(owner_of(tmp), "one")

    def test_the_users_own_words_move_it_past_what_claude_code_or_an_editor_put_before_them(self):
        with helpers.temporary_home() as tmp:
            self.start(tmp, "one")
            for session, prompt in (
                    ("two", '<pasted_content id="a1">\nTraceback: boom\n</pasted_content id="a1">\nwhy?'),
                    ("one", "<system-reminder>The date is today.</system-reminder>\nWhat about commas?"),
                    ("two", "<ide_opened_file>The user opened app.py.</ide_opened_file>push it"),
                    ("one", "<< and >> together, can we?"),
                    ("two", "<= is the wrong sign here")):
                self.prompt(tmp, session, prompt)
                self.assertEqual(owner_of(tmp), session, prompt)
            # What only the app put there is no message of the user's.
            self.prompt(tmp, "one", "<system-reminder>A reminder and nothing else.</system-reminder>")
            self.assertEqual(owner_of(tmp), "two")

    def test_a_prompt_nobody_typed_takes_no_voice_that_nobody_has(self):
        with helpers.temporary_home() as tmp:
            self.prompt(tmp, "one", "<task-notification><status>completed</status></task-notification>")
            self.assertIsNone(owner_of(tmp))
            # Nor does a compaction, which Claude Code starts by itself.
            run({"hook_event_name": "SessionStart", "session_id": "one", "source": "compact"}, tmp)
            self.assertIsNone(owner_of(tmp))
            # The user's own message does, and so does a session that starts (here, one resumed).
            self.prompt(tmp, "one", "go on")
            self.assertEqual(owner_of(tmp), "one")
            with open(os.path.join(tmp, "home", "owner.json"), "w", encoding="utf-8") as handle:
                json.dump({"session": None, "released": time.time()}, handle)
            run({"hook_event_name": "SessionStart", "session_id": "two", "source": "resume"}, tmp)
            self.assertEqual(owner_of(tmp), "two")

    def test_a_pointer_that_cannot_be_written_still_stops_the_session_it_left(self):
        with helpers.temporary_home() as tmp:
            stand_in = recorder.Recorder(tmp, "one")
            self.addCleanup(stand_in.stop)
            self.start(tmp, "one")
            os.mkdir(os.path.join(tmp, "home", "current"))  # the pointer cannot be replaced
            self.prompt(tmp, "two")
            self.assertEqual(owner_of(tmp), "two")
            sent = [payload.get("cmd") for payload in stand_in.every() if payload.get("cmd") != "ping"]
            self.assertEqual(sent, ["interrupt"])

    def test_the_message_stops_what_the_voice_read_where_the_keys_were(self):
        with helpers.temporary_home() as tmp:
            keys = recorder.Recorder(tmp, "three")
            self.addCleanup(keys.stop)
            self.start(tmp, "one")
            with open(os.path.join(tmp, "home", "current"), "w", encoding="utf-8") as handle:
                handle.write("three")  # the last session that read, which the media keys follow
            self.prompt(tmp, "two")
            self.assertEqual([p.get("cmd") for p in keys.every() if p.get("cmd") != "ping"], ["interrupt"])
            self.assertEqual((owner_of(tmp), current_of(tmp)), ("two", "two"))

    def test_a_scripted_run_never_moves_the_voice(self):
        with helpers.temporary_home() as tmp:
            self.start(tmp, "one")
            run({"hook_event_name": "UserPromptSubmit", "session_id": "two", "prompt": "summarize"}, tmp,
                config={"unattended": True}, extra_env={"CLAUDE_CODE_SESSION_ATTENDED": "0"})
            self.assertEqual(owner_of(tmp), "one")

    def test_the_voice_moves_while_it_is_off_and_nothing_is_stopped_or_said(self):
        with helpers.temporary_home() as tmp:
            stand_in = recorder.Recorder(tmp, "one")
            self.addCleanup(stand_in.stop)
            self.start(tmp, "one")
            open(os.path.join(tmp, "home", "disabled"), "w").close()
            self.assertIsNone(output(self.prompt(tmp, "two")))
            self.assertEqual(owner_of(tmp), "two")
            self.assertEqual([p for p in stand_in.every() if p.get("cmd") != "ping"], [])

    @unittest.skipIf(os.name == "nt", "uses fcntl.flock to hold the media-key helper's lock")
    def test_the_keys_reach_the_new_session_at_once_when_the_helper_holds_them(self):
        import fcntl
        with helpers.temporary_home() as tmp:
            home = os.path.join(tmp, "home")
            self.start(tmp, "one")
            # A media-key helper that is alive: its ready file names a live process, which holds its lock.
            with open(os.path.join(home, "media.ready"), "w", encoding="utf-8") as handle:
                json.dump({"pid": os.getpid()}, handle)
            lock = open(os.path.join(home, "media.lock"), "a+", encoding="utf-8")
            self.addCleanup(lock.close)
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.prompt(tmp, "two")
            socket_path = os.path.join(home, "control", "two.sock")
            deadline = time.time() + 10
            while time.time() < deadline and not os.path.exists(socket_path):
                time.sleep(0.05)
            started = os.path.exists(socket_path)
            subprocess.run([sys.executable, "-c", (
                "import sys; sys.path.insert(0, %r)\n"
                "from voice_companion import client; client.shutdown_all(wait=5)" % ENGINE)],
                env=dict(os.environ, VC_HOME=home), capture_output=True, timeout=30)
            self.assertTrue(started)

    def test_no_controller_is_started_when_no_helper_holds_the_keys(self):
        with helpers.temporary_home() as tmp:
            self.start(tmp, "one")
            self.prompt(tmp, "two")
            time.sleep(0.3)
            self.assertFalse(os.path.exists(os.path.join(tmp, "home", "control", "two.sock")))

    def test_each_event_writes_where_the_session_stands(self):
        with helpers.temporary_home() as tmp:
            self.start(tmp, "one", cwd="/work/voice-companion-engine")
            self.assertEqual(record_of(tmp, "one").get("name"), "voice companion engine")
            self.assertNotIn("state", record_of(tmp, "one"))  # nothing has happened in it yet
            before = time.time()
            self.prompt(tmp, "one", session_title="Ping mode")
            record = record_of(tmp, "one")
            self.assertEqual((record["state"], record["name"]), ("working", "Ping mode"))
            self.assertGreaterEqual(record["since"], before - 1)
            # A task notice starts a turn too, and keeps the clock of the user's message while it works.
            since = record["since"]
            self.prompt(tmp, "one", "<task-notification>done</task-notification>")
            self.assertEqual((record_of(tmp, "one")["state"], record_of(tmp, "one")["since"]), ("working", since))
            # A compaction is no new start: the turn goes on.
            run({"hook_event_name": "SessionStart", "session_id": "one", "source": "compact"}, tmp)
            self.assertEqual(record_of(tmp, "one")["state"], "working")
            # A resumed session starts with nothing going on.
            run({"hook_event_name": "SessionStart", "session_id": "one", "source": "resume"}, tmp)
            self.assertNotIn("state", record_of(tmp, "one"))

    def test_clear_passes_the_voice_to_the_session_that_continues(self):
        with helpers.temporary_home() as tmp:
            home = os.path.join(tmp, "home")
            session = os.path.join(ROOT, "vc_agents", "claude_code", "session_hook.py")
            run({"hook_event_name": "SessionStart", "session_id": "one", "source": "startup", "cwd": "/work/app"}, tmp)
            env = dict(os.environ, VC_HOME=home)
            subprocess.run([sys.executable, session], text=True, capture_output=True, env=env, timeout=10,
                           input=json.dumps({"hook_event_name": "SessionEnd", "session_id": "one",
                                             "reason": "clear", "cwd": "/work/app"}))
            # Another window in the same folder starts first: not for it.
            run({"hook_event_name": "SessionStart", "session_id": "bystander", "source": "startup",
                 "cwd": "/work/app"}, tmp)
            run({"hook_event_name": "SessionStart", "session_id": "two", "source": "clear", "cwd": "/work/app"}, tmp)
            self.assertEqual(owner_of(tmp), "two")
            # The record of the session that ended is gone.
            self.assertEqual(record_of(tmp, "one"), {})

    def test_a_message_moves_the_voice_even_while_it_is_on_its_way_after_clear(self):
        with helpers.temporary_home() as tmp:
            home = os.path.join(tmp, "home")
            session = os.path.join(ROOT, "vc_agents", "claude_code", "session_hook.py")
            self.start(tmp, "one")
            subprocess.run([sys.executable, session], text=True, capture_output=True,
                           env=dict(os.environ, VC_HOME=home), timeout=10,
                           input=json.dumps({"hook_event_name": "SessionEnd", "session_id": "one",
                                             "reason": "clear", "cwd": "/work/app"}))
            self.prompt(tmp, "bystander", "hello", cwd="/work/app")
            self.assertEqual(owner_of(tmp), "bystander")

    @unittest.skipIf(os.name == "nt", "checks the POSIX launcher; Windows writes vc.cmd and vc-hook.cmd")
    def test_session_start_leaves_a_command_at_a_stable_path(self):
        with helpers.temporary_home() as tmp:
            run({"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"}, tmp)
            shim = os.path.join(tmp, "home", "bin", "vc")
            self.assertTrue(os.access(shim, os.X_OK))
            env = {key: value for key, value in os.environ.items()
                   if key not in ("VC_HOME", "CLAUDE_CODE_SESSION_ID")}
            result = subprocess.run([shim], capture_output=True, text=True, env=env, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("enabled=True owner=s1", result.stdout)
            # Without a recorded plugin it explains itself instead of failing oddly.
            os.unlink(os.path.join(tmp, "home", "plugin-root"))
            missing = subprocess.run([shim], capture_output=True, text=True, env=env, timeout=20)
            self.assertEqual(missing.returncode, 1)
            self.assertIn("not installed", missing.stderr)

    def test_a_prompt_records_the_plugin_when_the_recorded_folder_is_gone(self):
        # Installed or updated in an open session: no session starts, and the record named a folder
        # that is gone (or nothing), so `vc` and the reader app took the plugin for absent.
        with helpers.temporary_home() as tmp:
            record = os.path.join(tmp, "home", "plugin-root")
            for before in (None, os.path.join(tmp, "removed-version")):
                if before:
                    with open(record, "w", encoding="utf-8") as handle:
                        handle.write(before)
                elif os.path.exists(record):
                    os.unlink(record)
                run({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "hello"}, tmp)
                with open(record, encoding="utf-8") as handle:
                    self.assertEqual(handle.read(), ROOT)

    def test_a_prompt_leaves_another_plugin_folder_that_is_still_there(self):
        # Two sessions of two versions: the one that started last keeps the record.
        with helpers.temporary_home() as tmp:
            other = os.path.join(tmp, "other-version")
            os.makedirs(os.path.join(other, "bin"))
            open(os.path.join(other, "bin", "vc"), "w").close()
            os.makedirs(os.path.join(tmp, "home"), exist_ok=True)
            record = os.path.join(tmp, "home", "plugin-root")
            with open(record, "w", encoding="utf-8") as handle:
                handle.write(other)
            run({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "hello"}, tmp)
            with open(record, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), other)


class FirstRunTest(unittest.TestCase):
    """The first-run line: how to stop a reading and how to change what is read, said once and shown."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.addCleanup(helpers.stop_controllers, self.dir)  # last in, first out: before the folder goes
        self.stand_in = recorder.Recorder(self.dir, "s1")
        self.addCleanup(self.stand_in.stop)
        if sys.platform != "darwin" and os.name != "nt":
            stand_in_voice(self.dir, self)

    @unittest.skipIf(os.name == "nt", "expects the macOS/Linux first-run wording and Siri advice")
    def test_the_words(self):
        self.assertEqual(start_hook.first_line(True, True), (
            "Voice Companion reads replies aloud. Press play or pause twice quickly to stop a reading, and type /vc "
            "to change what is read.",
            "Voice Companion reads replies aloud. Press play or pause twice quickly to stop a reading, and type "
            "slash V C to change what is read."))
        # Without the media keys, the play key would do nothing: the line names the typed command.
        shown, said = start_hook.first_line(True, False)
        self.assertEqual(shown, "Voice Companion reads replies aloud. Type /vc stop to stop a reading, and /vc to "
                                "change what is read.")
        self.assertEqual(said, "Voice Companion reads replies aloud. Type slash V C stop to stop a reading, and "
                               "slash V C to change what is read.")
        # The words are the word list's, as every fixed line is: the voice says them as the list writes them.
        from voice_companion import words
        self.assertEqual(start_hook.first_line(True, True)[1], words.say("first_run"))
        self.assertEqual(start_hook.first_line(True, False)[1], words.say("first_run.no_keys"))
        # Without PyObjC the line that is shown says how to get the media keys; the voice does not.
        shown, said = start_hook.first_line(False, True, mac=True)
        self.assertTrue(shown.endswith("Type /vc stop to stop a reading, and /vc to change what is read. "
                                       "For Siri voices and the media keys, run /vc setup once."))
        self.assertNotIn("setup", said)

    @unittest.skipIf(os.name == "nt", "Windows first-run wording depends on installed OneCore voices")
    def test_the_first_session_says_the_line_and_shows_it_once_ever(self):
        start = {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"}
        first = output(run(start, self.dir, first_run=False))
        self.assertEqual(list(first), ["systemMessage"])
        self.assertTrue(first["systemMessage"].startswith("Voice Companion reads replies aloud."), first)
        sent = self.stand_in.readings()[0]
        self.assertEqual(sent["kind"], kinds.PROMPT)  # said at once, as a prompt line is
        self.assertTrue(sent["text"].startswith("Voice Companion reads replies aloud."), sent)
        self.assertIn("slash V C", sent["text"])
        self.assertNotIn("/vc", sent["text"])
        self.assertNotIn("this", sent["text"])  # the command is never read as a path
        self.assertNotIn("setup", sent["text"])
        # Once ever: not after a compaction, not in a new session.
        self.assertIsNone(output(run(dict(start, source="compact"), self.dir, first_run=False)))
        self.assertIsNone(output(run({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "go"},
                                     self.dir, first_run=False)))
        self.assertTrue(self.stand_in.no_more_readings(1, wait=0.5))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "home", "first-run")))

    @unittest.skipIf(os.name == "nt", "Windows first-run wording depends on installed OneCore voices")
    def test_a_first_prompt_hears_the_line_too(self):
        # A session that was already open when the plugin came has no start of its own: its first prompt does it.
        prompt = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "go"}, self.dir,
                            first_run=False))
        self.assertTrue(prompt["systemMessage"].startswith("Voice Companion reads replies aloud."))
        self.assertTrue(self.stand_in.readings()[0]["text"].startswith("Voice Companion reads replies aloud."))

    def test_a_session_without_the_voice_does_not_say_it(self):
        run({"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"}, self.dir)
        os.unlink(os.path.join(self.dir, "home", "first-run"))
        other = output(run({"hook_event_name": "SessionStart", "session_id": "two", "source": "startup"}, self.dir,
                           first_run=False))
        self.assertIsNone(other)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "home", "first-run")))
        self.assertTrue(self.stand_in.no_more_readings(0, wait=0.5))

    def test_nothing_is_said_while_the_voice_is_off(self):
        os.makedirs(os.path.join(self.dir, "home"), exist_ok=True)
        open(os.path.join(self.dir, "home", "disabled"), "w").close()
        start = {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"}
        self.assertIsNone(output(run(start, self.dir, first_run=False)))
        self.assertTrue(self.stand_in.no_more_readings(0, wait=0.5))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "home", "first-run")))  # it waits for the voice

    @unittest.skipIf(os.name == "nt", "requires an installed voice to build the first-run line; OneCore is unavailable in this harness")
    def test_a_line_no_controller_was_reached_for_is_said_at_the_next_prompt(self):
        # The first try reaches no controller, so the mark is taken back; the next prompt says the line,
        # and after that it is never said again.
        code = (
            "import json, os, sys\n"
            "sys.path[:0] = [%r, %r]\n"
            "from voice_companion import client\n"
            "from vc_agents import kinds, settings\n"
            "from vc_agents.claude_code import start_hook\n"
            "sent = []\n"
            "def enqueue(session_id, text, reading_id, voice, rate, **kwargs):\n"
            "    sent.append(kwargs.get('kind'))\n"
            "    if len(sent) == 1:\n"
            "        return {'ok': False, 'sent': False, 'error': 'controller unavailable'}\n"
            "    return {'ok': True}\n"
            "client.enqueue = enqueue\n"
            "config = settings.load()\n"
            "first = start_hook._first_run('s1', config)\n"
            "marked = os.path.exists(start_hook.FIRST_RUN)\n"
            "second = start_hook._first_run('s1', config)\n"
            "third = start_hook._first_run('s1', config)\n"
            "print(json.dumps({'first': first is not None, 'marked_after_refusal': marked,\n"
            "                  'second': second is not None, 'third': third is not None,\n"
            "                  'kinds': sent, 'marked': os.path.exists(start_hook.FIRST_RUN)}))\n"
        ) % (ROOT, ENGINE)
        env = dict(os.environ, VC_HOME=os.path.join(self.dir, "home"), VC_MEDIA="0")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        result = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(result, {"first": True, "marked_after_refusal": False, "second": True, "third": False,
                                  "kinds": [kinds.PROMPT, kinds.PROMPT], "marked": True})


class CommandTest(unittest.TestCase):
    def test_typed_command_runs_without_a_model_turn(self):
        with helpers.temporary_home() as tmp:
            result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                 "prompt": "/vc config rate 230"}, tmp))
            self.assertEqual(result["decision"], "block")
            self.assertEqual(result["reason"], "rate=230")
            self.assertTrue(result["hookSpecificOutput"]["suppressOriginalPrompt"])
            namespaced = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                     "prompt": "/voice-companion:vc"}, tmp))
            self.assertIn("enabled=True", namespaced["reason"])
            # Ordinary prompts that merely mention the command pass through.
            plain = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                "prompt": "what does /vc help do?"}, tmp))
            self.assertNotIn("decision", plain or {})

    @unittest.skipIf(os.name == "nt", "legacy slash-command capture fixture is POSIX-only")
    def test_help_and_the_voice_and_the_speed_run_at_once(self):
        with helpers.temporary_home() as tmp:
            said = {}
            for line in ("/vc help", "/vc speed 230", "/vc speed", "/vc speed fast"):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": line},
                                    tmp))
                self.assertEqual(result["decision"], "block", line)
                said[line] = result["reason"]
            self.assertIn("vc more | less ", said["/vc help"])
            self.assertIn("Double-press that key. Stop: end what plays, and drop what waits.", said["/vc help"])
            self.assertEqual(said["/vc speed 230"], "The voice now speaks 230 words a minute.")
            self.assertIn("1\u00d7 (230 words a minute; normal speed 230)", said["/vc speed"])
            self.assertIn("Speed is a number of words a minute from 90 to 400.", said["/vc speed fast"])
            with open(os.path.join(tmp, "home", "config.json"), encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["rate"], 230)

    def test_a_command_that_is_gone_says_it_is_no_command(self):
        with helpers.temporary_home() as tmp:
            for word in ("status", "sessions", "move 2", "history", "replay 3", "resume", "interrupt", "voices"):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                     "prompt": "/vc " + word}, tmp))
                self.assertEqual(result["decision"], "block", word)
                self.assertEqual(result["reason"], "`%s` is not a command. Type `/vc help` for the commands."
                                 % word.split()[0], word)

    @unittest.skipIf(os.name == "nt", "Brief is not on Windows yet: see modes.BRIEF_NOT_WINDOWS")
    def test_capitals_the_marks_of_dictation_and_the_slash_do_not_count(self):
        briefed = ("You hear replies and updates: the updates between tool calls and the final reply, read in "
                   "brief.")
        with helpers.temporary_home() as tmp:
            for line in ("/vc brief on.", "/vc Brief On", "/VC BRIEF ON", "/Vc brief on!", "/voice-companion:VC Brief On."):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": line}, tmp))
                self.assertEqual(result["decision"], "block", line)
                self.assertTrue(result["reason"].startswith(briefed), line)
            for line in ("vc follow", "VC Follow.", "vc follow?", "vc free", "VC Free.", "vc free?"):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": line}, tmp))
                self.assertEqual((result["decision"], result["reason"]),
                                 ("block", "The voice was not held: it follows you."), line)
            for line in ("/vc.", "/VC"):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": line}, tmp))
                self.assertIn("brief=on", result["reason"], line)
            result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                 "prompt": "/vc Confirm On."}, tmp))
            self.assertTrue(result["reason"].startswith("Confirm is on."), result["reason"])
            with open(os.path.join(tmp, "home", "config.json"), encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"brief": True, "confirm": True})
            # Without the slash, only `vc` and one command is a command: a message that starts with vc is the user's.
            for line in ("vc rocks", "vc say hello", "vc test fails again", "vc next steps", "VC.", "vc", "vc helpers",
                         "vc, free"):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": line}, tmp))
                self.assertNotIn("decision", result or {}, line)
            # Text to read aloud is kept as typed. A voice's name and a setting keep their capitals, and lose the
            # full stop of dictation: none ends in one.
            from vc_agents.claude_code import commands
            self.assertEqual(commands.words("/vc Say Hello There."), ["say", "Hello", "There."])
            self.assertEqual(commands.words("/vc test Is this on?"), ["test", "Is", "this", "on?"])
            self.assertEqual(commands.words("/vc Voice Samantha."), ["voice", "Samantha"])
            self.assertEqual(commands.words("/vc voice Eddy (English (US))."), ["voice", "Eddy", "(English", "(US))"])
            self.assertEqual(commands.words("/vc voice ."), ["voice"])
            self.assertEqual(commands.words("/vc Config voice.ja Kyoko!"), ["config", "voice.ja", "Kyoko"])
            self.assertEqual(commands.words("/vc --session X Ping."), ["--session", "X", "ping"])
            # A value typed empty, in quotes, is a setting's value: its default again. Only the marks of dictation
            # leave nothing, and only after config is an empty word a value.
            self.assertEqual(commands.words('/vc config confirm-words ""'), ["config", "confirm-words", ""])
            self.assertEqual(commands.words("/vc config voice.ja ."), ["config", "voice.ja"])
            self.assertEqual(commands.words('/vc voice ""'), ["voice"])
            # Setup is slow, however it is typed: the start hook leaves it to a turn (and Confirm lets it drop a request).
            for line in ("/vc setup", "/VC Setup.", "/vc --session x setup kokoro", "/vc --session=x setup --dry-run"):
                self.assertTrue(commands.slow(commands.words(line)), line)
            for line in ("/vc", "/vc ping", "/vc config setup"):
                self.assertFalse(commands.slow(commands.words(line)), line)
            result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                 "prompt": "/vc config now-playing-title Off."}, tmp))
            self.assertEqual((result["decision"], result["reason"]), ("block", "now_playing_title=off"))

    def test_a_line_that_cannot_be_run_gets_one_line_never_the_usage(self):
        with helpers.temporary_home() as tmp:
            os.makedirs(os.path.join(tmp, "home"))
            with open(os.path.join(tmp, "home", "config.json"), "w", encoding="utf-8") as handle:
                json.dump({"ladder": "final"}, handle)
            for line, said in (
                ("/vc more please", "`more` takes nothing after it. Type `/vc help` for the commands."),
                ("/vc help me", "`help` takes nothing after it. Type `/vc help` for the commands."),
                ("/vc less now", "`less` takes nothing after it. Type `/vc help` for the commands."),
                ("/vc confirm maybe", "`confirm` does not take `maybe`. Type `/vc help` for the commands."),
                # Only the words the command does not take are named: `confirm` takes on or off.
                ("/vc confirm on please", "`confirm` does not take `please`. Type `/vc help` for the commands."),
                # A shortened --help is a word like any other, never a way to argparse's usage.
                ("/vc less --he", "`less` takes nothing after it. Type `/vc help` for the commands."),
                ("/vc confirm --hel", "`confirm` does not take `--hel`. Type `/vc help` for the commands."),
            ):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": line}, tmp))
                self.assertEqual((result["decision"], result["reason"]), ("block", said), line)
            # -h is the help, though the hook puts --session before it.
            result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": "/vc -h"}, tmp))
            self.assertIn("Double-press that key. Stop: end what plays, and drop what waits.", result["reason"])
            self.assertNotIn("usage:", result["reason"])
            with open(os.path.join(tmp, "home", "config.json"), encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"ladder": "final"})  # nothing that was refused was done

    @unittest.skipIf(os.name == "nt", "legacy slash-command capture fixture is POSIX-only")
    def test_inside_a_session_the_help_and_the_messages_name_the_slash_form(self):
        with helpers.temporary_home() as tmp:
            said = {}
            for line in ("/vc help", "/vc speed", "/vc off", "/vc", "/vc on"):
                said[line] = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": line},
                                        tmp))["reason"]
            commands = [row for row in said["/vc help"].splitlines() if "vc " in row]
            self.assertEqual([row for row in commands if not row.startswith("/vc ")], [])
            self.assertIn("Type `/vc faster` or `/vc slower` to step it, `/vc speed 1.5x` for a multiple of the normal "
                          "speed, or `/vc speed NUMBER` for the normal speed", said["/vc speed"])
            self.assertIn("type /vc hear pings instead", said["/vc off"])
            self.assertIn("The voice is off. Type /vc on to turn it on.", said["/vc"])

    def test_off_then_less_turns_the_voice_on_and_tells_the_controller(self):
        # The review's case: /vc off suggests Ping, which used to leave the voice off and Ping silent.
        with helpers.temporary_home() as tmp:
            stand_in = recorder.Recorder(tmp, "one")
            self.addCleanup(stand_in.stop)
            off = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": "/vc off"}, tmp))
            self.assertIn("type /vc hear pings instead", off["reason"])
            self.assertTrue(os.path.exists(os.path.join(tmp, "home", "disabled")))
            less = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": "/vc less"}, tmp))
            self.assertEqual(less["reason"], "You hear replies: the final reply of each turn, read in full.\n"
                                             "Voice Companion is on.")
            self.assertFalse(os.path.exists(os.path.join(tmp, "home", "disabled")))
            self.assertTrue(stand_in.commands("on"))

    def test_vc_alone_shows_the_rung_and_brief(self):
        with helpers.temporary_home() as tmp:
            result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": "/vc"}, tmp))
            self.assertEqual(result["decision"], "block")
            self.assertIn("hear=updates brief=off", result["reason"])
            self.assertIn("You hear replies and updates: the updates between tool calls and the final reply, read in "
                          "full.", result["reason"])

    def test_vc_alone_shows_the_state_and_says_nothing(self):
        # `/vc` is for settings; the spoken state is Next when there is nothing newer (the owner's word).
        with helpers.temporary_home() as tmp:
            stand_in = recorder.Recorder(tmp, "one")
            self.addCleanup(stand_in.stop)
            # The first session to start has the voice; the first-run line is its one reading.
            run({"hook_event_name": "SessionStart", "session_id": "one", "source": "startup"}, tmp)
            before = len([p for p in stand_in.every() if p.get("cmd") == "enqueue"])
            for prompt in ("/vc", "/voice-companion:vc"):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": prompt},
                                    tmp))
                self.assertIn("You hear replies and updates: the updates between tool calls and the final reply, "
                              "read in full.", result["reason"])
            self.assertTrue(stand_in.no_more_readings(before, wait=1.0))

    def test_more_and_less_run_without_a_model_turn(self):
        with helpers.temporary_home() as tmp:
            said = {}
            for word in ("less", "more", "more"):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                     "prompt": "/vc " + word}, tmp))
                self.assertEqual(result["decision"], "block", word)
                said.setdefault(word, []).append(result["reason"])
            self.assertEqual(said["less"], ["You hear replies: the final reply of each turn, read in full."])
            self.assertTrue(said["more"][1].startswith("You hear everything (experimental): the steps, the updates and "
                                                       "the final reply"))
            with open(os.path.join(tmp, "home", "config.json"), encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"ladder": "steps"})

    def test_setup_is_left_to_the_model(self):
        # It downloads packages, which takes longer than a hook may.
        with helpers.temporary_home() as tmp:
            result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                 "prompt": "/vc setup"}, tmp))
            self.assertNotIn("decision", result or {})

    def test_setup_is_left_to_the_model_however_it_is_typed(self):
        with helpers.temporary_home() as tmp:
            for line in ("/vc setup", "/vc --session x setup", "/vc --session=x setup --dry-run"):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                     "prompt": line}, tmp))
                self.assertNotIn("decision", result or {}, line)

    def test_adding_a_voice_is_left_to_the_model_and_the_other_voice_commands_are_not(self):
        # It downloads a voice, and its engine first where it is missing, which takes longer than a hook may; the skill
        # says the size first and asks before a voice whose terms are not open.
        with helpers.temporary_home() as tmp:
            for line in ("/vc voice add piper:en_GB-cori-medium", "/vc voice Add piper:en_GB-cori-medium --dry-run",
                         "/VC Voice add bf_emma.", "/vc --session x voice add kokoro:bf_emma"):
                result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                     "prompt": line}, tmp))
                self.assertNotIn("decision", result or {}, line)
        from vc_agents.claude_code import commands
        for line in ("/vc voice", "/vc voice remove piper:en_GB-cori-medium", "/vc voice catalogue piper en",
                     "/vc voice others auto"):
            self.assertFalse(commands.slow(commands.words(line)), line)
        self.assertTrue(commands.slow(commands.words("/vc voice add")))  # the skill says which voice to name

    def test_setup_typed_in_capitals_is_left_to_the_model_and_moves_nothing(self):
        with helpers.temporary_home() as tmp:
            result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": "/VC Setup."},
                                tmp))
            self.assertNotIn("decision", result or {})
            self.assertIsNone(owner_of(tmp))  # a typed /vc line is no message of the user's: the voice does not move
            # Without the slash it is a message like any other, which the skill takes.
            result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one", "prompt": "vc setup"},
                                tmp))
            self.assertNotIn("decision", result or {})
            self.assertEqual(owner_of(tmp), "one")

    def test_the_session_rule_reads_a_typed_command_as_the_start_hook_does(self):
        # One reader decides what a typed command is (commands.py), for the session rule as for the start hook and
        # Confirm. A typed command moves nothing, /vc setup too, which the skill runs, and also after what the editor
        # put before it; a line that is no command, as one that goes on to another line, is the user's message.
        from unittest import mock
        from vc_agents.claude_code import sessions

        def own(prompt):
            with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ATTENDED": "1", "VC_OFF": ""}):
                return sessions.own_message({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                             "prompt": prompt})

        for prompt in ("/vc less", "/VC Less.", "/vc.", "/vc!", "vc less", "VC Help.", "vc test", "/VC Setup.",
                       "<ide_opened_file>a.py</ide_opened_file>\n/vc next"):
            self.assertFalse(own(prompt), prompt)
        for prompt in ("vc less now please", "vc setup", "vc test fails again", "VC.", "vc, less",
                       "/vc less\nand then fix the login bug", "fix the login bug"):
            self.assertTrue(own(prompt), prompt)

    def test_a_typed_line_with_an_apostrophe_still_runs(self):
        with helpers.temporary_home() as tmp:
            os.makedirs(os.path.join(tmp, "home"), exist_ok=True)
            open(os.path.join(tmp, "home", "disabled"), "w").close()  # nothing is spoken
            result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                 "prompt": "/vc say it's fine"}, tmp))
            self.assertEqual(result["decision"], "block")
            self.assertIn("Voice Companion is off", result["reason"])

    def test_a_typed_command_always_runs_at_once(self):
        # `instant_commands` was a setting once: a file of an earlier version that turned it off changes nothing.
        with helpers.temporary_home() as tmp:
            result = output(run({"hook_event_name": "UserPromptSubmit", "session_id": "one",
                                 "prompt": "/vc"}, tmp, config={"instant_commands": False}))
            self.assertEqual(result["decision"], "block")
            self.assertIn("enabled=True", result["reason"])


class WarmTest(unittest.TestCase):
    """A prompt means a reply is coming, so the engine of the chosen voice starts loading."""

    ENV = {"VC_FAKE_ENGINE": "1", "VC_FAKE_ENGINE_CPS": "0.02", "VC_ENGINE_IDLE": "30", "VC_MEDIA": "0"}

    def engine(self, tmp, code):
        env = dict(os.environ, VC_HOME=os.path.join(tmp, "home"), **self.ENV)
        prelude = "import json, sys; sys.path.insert(0, %r)\nfrom voice_companion import engines\n" % ENGINE
        done = subprocess.run([sys.executable, "-c", prelude + code], capture_output=True, text=True, env=env,
                              timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def loaded(self, tmp):
        code = "print(json.dumps(engines.request('fake', {'cmd': 'status'}).get('loaded')))"
        try:
            return json.loads(self.engine(tmp, code))
        except (AssertionError, ValueError):
            return False

    def folder(self):
        # Cleanups run last in, first out: the engine is stopped while its folder still exists.
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.addCleanup(helpers.stop_controllers, tmp)  # after the engine is stopped, before the folder goes
        self.addCleanup(self.engine, tmp, "engines.stop_all('shutdown')")
        return tmp

    def test_a_prompt_warms_the_engine_of_the_chosen_voice(self):
        tmp = self.folder()
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": "s-warm", "prompt": "hello"}
        done = run(payload, tmp, config={"voice": "fake:en"}, extra_env=self.ENV)
        self.assertEqual(done.returncode, 0, done.stderr)
        deadline = time.time() + 10
        while time.time() < deadline and not self.loaded(tmp):
            time.sleep(0.1)
        self.assertTrue(self.loaded(tmp))

    def test_a_prompt_starts_nothing_when_the_voice_is_not_an_engine_voice(self):
        tmp = self.folder()
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": "s-warm", "prompt": "hello"}
        done = run(payload, tmp, config={"voice": "Samantha (English (US))"}, extra_env=self.ENV)
        self.assertEqual(done.returncode, 0, done.stderr)
        time.sleep(0.5)
        self.assertEqual(self.engine(tmp, "print(engines.running('fake'))"), "False")


if __name__ == "__main__":
    unittest.main()
