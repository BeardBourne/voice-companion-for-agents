#!/usr/bin/env python3
"""The vc command of the plugin: its commands and settings, the state, the sessions in doctor, the notes about hooks."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the `vc` launcher, and the
# record of the engine's copy it reads.
REACHES = ["bin", "vendor/ENGINE.json"]
ENGINE = os.path.join(ROOT, "vendor")
CLI = os.path.join(ROOT, "vc_agents", "cli.py")
SESSION_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "session_hook.py")
START_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "start_hook.py")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]
import test_hook as base  # noqa: E402
from voice_companion import cli as engine  # noqa: E402
from vc_agents import cli as agent_cli  # noqa: E402

PROFILE = agent_cli.PROFILE
STUB_SAY = """#!/bin/sh
printf '%s\\n' "$@" >> "$VC_SAY_LOG"
cat >> "$VC_SAY_LOG"
printf '\\n' >> "$VC_SAY_LOG"
sleep "${VC_SAY_SLEEP:-0}"
"""


# What `vc hear` and the other commands say of each rung, with a reply read in full (Brief off).
PINGS = "You hear pings only: the first paragraph when a turn ends, and one line when something waits for you."
REPLIES = "You hear replies: the final reply of each turn, read in full."
UPDATES = "You hear replies and updates: the updates between tool calls and the final reply, read in full."
EVERYTHING = "You hear everything (experimental): the steps, the updates and the final reply, read in full."

class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.home = os.path.join(self.dir, "home")
        stub = os.path.join(self.dir, "say-stub")
        with open(stub, "w", encoding="utf-8") as handle:
            handle.write(STUB_SAY)
        os.chmod(stub, 0o755)
        self.env = dict(os.environ)
        for name in ("CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "VC_OFF"):
            self.env.pop(name, None)
        self.env.update({"VC_HOME": self.home, "VC_SAY": stub, "VC_MEDIA": "0",
                         "VC_SAY_LOG": os.path.join(self.dir, "say.log"),
                         "VC_SERVICES_DIR": os.path.join(self.dir, "Services")})

    def tearDown(self):
        self.vc("off")
        for key in ("s-one", "s-two", "vc-say"):
            self.vc("--session", key, "stop")
        subprocess.run([sys.executable, "-c", (
            "import sys; sys.path.insert(0, %r)\n"
            "from voice_companion import client; client.shutdown_all()" % ENGINE)],
            env=self.env, capture_output=True, timeout=10)
        base.clean_tmp(self.tmp)

    def vc(self, *args):
        return subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True,
                              env=self.env, timeout=20)

    def config(self):
        with open(os.path.join(self.home, "config.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def wait_log(self, needle, timeout=8.0):
        deadline, log = time.time() + timeout, ""
        while time.time() < deadline:
            try:
                with open(os.path.join(self.dir, "say.log"), encoding="utf-8") as handle:
                    log = handle.read()
            except OSError:
                log = ""
            if needle in log:
                return log
            time.sleep(0.05)
        raise AssertionError("%r was not spoken; log: %r" % (needle, log[-300:]))

    def voice_off(self):
        """`vc off`, and wait until the switch is off. A controller says "VC off." first and turns the switch off
        when that line has been said (Controller.off), so the command may return before `disabled` is there."""
        self.assertEqual(self.vc("off").returncode, 0)
        path = os.path.join(self.home, "disabled")
        deadline = time.time() + 8.0
        while time.time() < deadline and not os.path.exists(path):
            time.sleep(0.02)
        self.assertTrue(os.path.exists(path), "the voice did not turn off")

    def use_stub_voice(self):
        """Name a voice in the file itself, so playback always goes to the `say` stub."""
        os.makedirs(self.home, exist_ok=True)
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as handle:
            json.dump({"voice": "Samantha (English (US))"}, handle)

    def seed(self, code):
        prelude = "import sys, time; sys.path.insert(0, %r)\nfrom voice_companion import ownership\n" % ENGINE
        result = subprocess.run([sys.executable, "-c", prelude + code], capture_output=True,
                                text=True, env=self.env, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_switches_that_became_fixed_behavior_are_no_settings(self):
        # A new prompt always stops what is read, a typed /vc always runs at once, scripted runs are never read,
        # the labels and the microphone rule are always on: none of them can be switched.
        for key in ("hush-on-prompt", "instant-commands", "unattended", "cues", "mic-pause"):
            for words in ((key,), (key, "off"), (key, "on")):
                result = self.vc("config", *words)
                self.assertEqual(result.returncode, 1, words)
                self.assertIn("Unknown setting", result.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.home, "config.json")))
        # What switches remain are the engine's, and they take only on or off.
        self.assertEqual(self.vc("config", "languages", "no").stdout.strip(), "languages=off")
        bad = self.vc("config", "languages", "enabled")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("takes on or off", bad.stdout)
        self.assertFalse(self.config()["languages"])

    def test_unknown_setting(self):
        result = self.vc("config", "volume", "11")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unknown setting", result.stdout)
        # The names it offers are the engine's and the plugin's.
        for name in ("ladder", "brief", "media-keys", "now-playing-title", "languages", "voice", "rate"):
            self.assertIn(name, result.stdout)
        for gone in ("mode", "contract", "final", "middle", "brief-min-chars", "brief-words", "questions", "alerts",
                     "hush-on-prompt", "instant-commands", "unattended", "cues", "mic-pause"):
            self.assertNotIn(gone, result.stdout)

    def test_the_ladder_takes_only_its_words_and_brief_is_a_switch(self):
        self.assertEqual(self.vc("config", "ladder", "Ping").stdout.strip(), "ladder=ping")
        self.assertEqual(self.vc("config", "brief", "on").stdout.strip(), "brief=on")
        self.assertEqual((self.config()["ladder"], self.config()["brief"]), ("ping", True))
        result = self.vc("config", "ladder", "loud")
        self.assertEqual((result.returncode, result.stdout.strip()),
                         (1, "ladder takes ping, final, updates or steps, not 'loud'."))
        self.assertEqual(self.config()["ladder"], "ping")

    def test_the_listing_of_settings_has_the_ladder_and_brief(self):
        lines = self.vc("config").stdout.splitlines()
        for line in ("ladder=updates", "brief=off"):
            self.assertIn(line, lines)
        self.assertEqual([line for line in lines if line.split("=")[0] in (
            "mode", "hush_on_prompt", "instant_commands", "unattended", "cues", "mic_pause")], [])
        self.assertEqual(self.vc("config", "ladder").stdout.strip(), "ladder=updates")

    def test_a_setting_of_an_earlier_version_is_not_read(self):
        os.makedirs(self.home, exist_ok=True)
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as handle:
            json.dump({"contract": False, "final": "brief", "middle": "off", "brief_words": 50, "questions": False,
                       "hush_on_prompt": False, "instant_commands": False, "unattended": True, "cues": False,
                       "mic_pause": False, "rate": 230}, handle)
        listing = self.vc("config").stdout
        self.assertIn("ladder=updates", listing)
        self.assertIn("rate=230", listing)
        for gone in ("contract", "final=", "middle", "brief_words", "questions", "hush_on_prompt", "instant_commands",
                     "unattended", "cues", "mic_pause"):
            self.assertNotIn(gone, listing)
        result = self.vc("config", "contract", "on")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unknown setting 'contract'", result.stdout)

    def test_off_suggests_ping_once_ever_and_on_says_nothing_of_it(self):
        first = self.vc("off")
        self.assertEqual(first.returncode, 0)
        self.assertEqual(first.stdout.splitlines(), [
            "Voice Companion is off.",
            "If you only want to hear when a turn ends, or when something waits for you, type vc hear pings "
            "instead: the first paragraph when a turn ends."])
        self.assertTrue(os.path.exists(os.path.join(self.home, "ping-suggested")))
        self.assertEqual(self.vc("off").stdout.strip(), "Voice Companion is off.")
        self.assertEqual(self.vc("on").stdout.strip(), "Voice Companion is on.")
        self.assertEqual(self.vc("off").stdout.strip(), "Voice Companion is off.")  # not again, however often

    def test_off_does_not_suggest_ping_to_someone_who_listens_that_way(self):
        self.vc("config", "ladder", "ping")
        self.assertEqual(self.vc("off").stdout.strip(), "Voice Companion is off.")
        self.assertFalse(os.path.exists(os.path.join(self.home, "ping-suggested")))

    def test_the_state_shows_the_rung_and_how_to_change_it(self):
        lines = self.vc().stdout.splitlines()
        self.assertEqual(lines[0], "enabled=True owner=none hear=updates brief=off")
        self.assertEqual(lines[1], UPDATES)
        # The first-run line sends a new user here "to change what is read".
        self.assertEqual(lines[2], "To change how much you hear, type vc hear pings, replies, updates or everything "
                                   "(experimental), or vc more or vc less. Type vc brief on to read a reply in brief, "
                                   "vc off to stop the voice, or vc help for the commands.")
        self.vc("config", "ladder", "final")
        self.assertEqual(self.vc().stdout.splitlines()[1], REPLIES)
        self.vc("config", "brief", "on")
        self.assertEqual(self.vc().stdout.splitlines()[1], "You hear replies: the final reply of each turn, read in brief.")
        self.assertTrue(self.vc().stdout.splitlines()[2].endswith(
            "Type vc brief off to read a reply in full, vc off to stop the voice, or vc help for the commands."))
        self.vc("off")
        self.assertEqual(self.vc().stdout.splitlines()[2], "The voice is off. Type vc on to turn it on.")

    def test_inside_a_session_the_commands_are_written_with_the_slash(self):
        # The agent's Bash runs this `vc` inside the session, where the user types /vc.
        self.env["CLAUDE_CODE_SESSION_ID"] = "s-one"
        self.assertEqual(self.vc().stdout.splitlines()[2],
                         "To change how much you hear, type /vc hear pings, replies, updates or everything "
                         "(experimental), or /vc more or /vc less. Type /vc brief on to read a reply in brief, "
                         "/vc off to stop the voice, or /vc help for the commands.")
        self.assertIn("/vc %-26s%s" % ("brief [on | off]", "a reply is read in brief"), self.vc("help").stdout)
        self.assertEqual(self.vc("status").stdout.strip(), "`status` is not a command. Type `/vc help` for the commands.")

    def test_more_and_less_turn_the_voice_on_and_say_so(self):
        # `/vc off` offers Ping "instead": Ping that stayed silent would be no way to listen.
        for word, line in (("less", REPLIES), ("less", PINGS)):
            self.voice_off()
            done = self.vc(word)
            self.assertEqual((done.returncode, done.stdout.splitlines()[:2]), (0, [line, "Voice Companion is on."]), word)
            self.assertFalse(os.path.exists(os.path.join(self.home, "disabled")), word)
        # With the voice on, a step says nothing of the switch.
        self.assertEqual(self.vc("more").stdout.strip(), REPLIES)

    @unittest.skipIf(os.name == "nt", "Brief is not on Windows yet: see modes.BRIEF_NOT_WINDOWS")
    def test_brief_turns_the_other_way_or_as_told_and_waits_at_ping(self):
        on = self.vc("brief")
        self.assertEqual(on.stdout.splitlines()[0],
                         "You hear replies and updates: the updates between tool calls and the final reply, read in "
                         "brief.")
        self.assertIs(self.config()["brief"], True)
        self.assertEqual(self.vc("brief", "on").returncode, 0)
        self.assertIs(self.config()["brief"], True)
        self.assertEqual(self.vc("brief").stdout.strip(), UPDATES)
        self.assertIs(self.config()["brief"], False)
        self.vc("config", "ladder", "ping")
        self.assertEqual(self.vc("brief", "on").stdout.splitlines()[0], PINGS + " Above pings, a reply is read in brief.")
        self.assertEqual(self.vc("brief", "off").stdout.strip(), PINGS)

    def test_the_state_says_nothing_aloud(self):
        self.use_stub_voice()
        for words in ((), ("--session", "s-one")):
            self.assertEqual(self.vc(*words).returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "say.log")))
        control = os.path.join(self.home, "control")
        self.assertEqual([name for name in os.listdir(control) if name.endswith(".sock")]
                         if os.path.isdir(control) else [], [])  # not even a controller was started

    def test_more_and_less_move_one_rung_and_stop_at_either_end(self):
        said = [self.vc("less").stdout.strip() for _ in range(3)]
        self.assertEqual(said, [REPLIES, PINGS, "That is already the least that is read. Type vc off to stop the voice.\n"
                                + PINGS])
        self.assertEqual(self.config()["ladder"], "ping")
        self.assertEqual(self.vc("more").stdout.strip(), REPLIES)
        self.assertEqual(self.vc("more").stdout.strip(), UPDATES)
        self.assertEqual(self.vc("more").stdout.strip(), EVERYTHING)
        top = self.vc("more")
        self.assertEqual(top.returncode, 0)
        self.assertTrue(top.stdout.startswith("That is already the most that is read.\n"), top.stdout)
        self.assertEqual(self.config()["ladder"], "steps")
        # Nothing but the ladder is written.
        self.assertEqual(sorted(self.config()), ["ladder"])

    def test_reaching_the_steps_in_the_command_line_names_the_switch_of_the_task_tools(self):
        # Claude Code turns its task tools on by itself only for some Claude models, and the steps of a task list
        # come from them: inside a session of the command line or VS Code, `vc more` says which switch it takes.
        hint = ("The steps of a task list need Claude Code's task tools, which are on by default only for some "
                "Claude models. If you hear none, set CLAUDE_CODE_ENABLE_TODO_TOOLS=1 in the env of your Claude "
                "Code settings.")
        steps = EVERYTHING
        cases = (({"CLAUDE_CODE_ENTRYPOINT": "cli"}, [steps, hint]),
                 ({"CLAUDE_CODE_ENTRYPOINT": "claude-vscode"}, [steps, hint]),
                 ({"CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CODE_ENABLE_TODO_TOOLS": "1"}, [steps]),
                 ({"CLAUDE_CODE_ENTRYPOINT": "claude-desktop"}, [steps]),  # the app's own task list is read
                 ({}, [steps]))  # outside a session, whose settings are not known here
        for extra, said in cases:
            env = dict(self.env)
            env.pop("CLAUDE_CODE_ENABLE_TODO_TOOLS", None)
            env.update(extra)
            done = subprocess.run([sys.executable, CLI, "more"], capture_output=True, text=True, env=env, timeout=20)
            self.assertEqual((done.returncode, done.stdout.splitlines()), (0, said), extra)
            top = subprocess.run([sys.executable, CLI, "more"], capture_output=True, text=True, env=env, timeout=20)
            self.assertNotIn(hint, top.stdout)  # already at the top: no rung was reached
            self.vc("less")  # back to the rung of updates for the next case

    def test_help_names_the_ladder_and_brief(self):
        out = self.vc("help").stdout
        self.assertIn(engine.command_line("more | less", "how much you hear, a step at a time: pings, replies, updates, "
                                                         "everything (experimental)"), out)
        self.assertIn(engine.command_line("hear [WHAT]", "how much you hear, by name: pings, replies, updates or "
                                                         "everything (experimental); alone, what it is"), out)
        self.assertIn(engine.command_line("brief [on | off]", "a reply is read in brief, the agent's short spoken version "
                                                              "of it (on), or in full (off)"), out)
        self.assertNotIn("level", out)
        self.assertNotIn(" mode", out)

    def test_hear_says_what_is_heard_and_sets_it_by_name(self):
        self.assertEqual(self.vc("hear").stdout.splitlines(), [
            UPDATES,
            "To change how much you hear, type vc hear pings, replies, updates or everything (experimental), or vc more "
            "or vc less. Type vc brief on to read a reply in brief."])
        for word, rung, said in (("pings", "ping", PINGS), ("replies", "final", REPLIES),
                                 ("everything", "steps", EVERYTHING), ("updates", "updates", UPDATES)):
            self.assertEqual(self.vc("hear", word).stdout.strip(), said, word)
            self.assertEqual(self.vc("config", "ladder").stdout.strip(), "ladder=" + rung, word)
            self.assertEqual(self.vc("hear").stdout.splitlines()[0], said, word)
            self.assertIn("hear=" + word, self.vc().stdout.splitlines()[0])  # the state says it in the same words

    def test_hear_takes_only_the_four_names_and_turns_the_voice_on_when_it_sets_one(self):
        for word in ("most", "final", "steps"):  # the last two are names of the setting, not of what is heard
            wrong = self.vc("hear", word)
            self.assertEqual((wrong.returncode, wrong.stdout.strip()), (
                1, "`hear` does not take `%s`. It takes pings, replies, updates or everything (experimental)." % word))
        self.assertEqual(self.vc("config", "ladder").stdout.strip(), "ladder=updates")  # nothing was set
        self.assertEqual(self.vc("hear", "PINGS").returncode, 0)  # a capital letter is no other word
        self.assertEqual(self.vc("config", "ladder").stdout.strip(), "ladder=ping")
        self.vc("hear", "updates")
        self.vc("off")
        self.assertTrue(os.path.exists(os.path.join(self.home, "disabled")))
        self.assertNotIn("Voice Companion is on.", self.vc("hear").stdout)  # asking says what is heard, and no more
        self.assertTrue(os.path.exists(os.path.join(self.home, "disabled")))
        self.assertIn("Voice Companion is on.", self.vc("hear", "replies").stdout)  # setting it is `more` and `less` too
        self.assertFalse(os.path.exists(os.path.join(self.home, "disabled")))

    @unittest.skipIf(os.name == "nt", "Brief cannot be turned on in Windows yet: see modes.BRIEF_NOT_WINDOWS")
    def test_hear_json_gives_both_settings_as_data_and_changes_nothing(self):
        # For the reader apps' menu, Agent Replies: How Much You Hear is `hear`, How a Reply Is Read is `brief`.
        def state():
            done = self.vc("hear", "--json")
            self.assertEqual(done.returncode, 0, done.stdout)
            return json.loads(done.stdout)
        self.assertEqual(state(), {"hear": "updates", "brief": False})
        self.vc("hear", "everything")
        self.vc("brief", "on")
        self.assertEqual(state(), {"hear": "everything", "brief": True})
        self.vc("hear", "pings")  # Brief waits at pings, and stays on
        self.assertEqual(state(), {"hear": "pings", "brief": True})
        self.vc("off")
        self.assertEqual(state(), {"hear": "pings", "brief": True})
        self.assertTrue(os.path.exists(os.path.join(self.home, "disabled")))  # asking turns nothing on
        with_word = self.vc("hear", "replies", "--json")
        self.assertEqual((with_word.returncode, with_word.stdout.strip()),
                         (1, "`--json` says what is set: type vc hear --json alone."))
        self.assertEqual(self.config()["ladder"], "ping")  # nothing was set

    def test_doctor_says_the_rung_and_brief(self):
        self.vc("config", "ladder", "final")
        self.assertIn("info     hear: replies, brief: off", self.vc("doctor").stdout)

    def test_help_explains_the_media_keys_and_lists_the_commands_there_are(self):
        out = self.vc("help").stdout
        self.assertIn("Double-press that key. Stop: end what plays, and drop what waits.", out)
        listed = set()  # the words typed in the first column: "play | pause | stop" is three
        for line in out.splitlines():
            if line.startswith("vc "):
                typed = re.sub(r"\[[^\]]*\]", "", line[3:29])  # what is in brackets is an argument: [on | off]
                listed.update(part.split()[0] for part in typed.split("|") if part.strip())
        self.assertEqual(listed, set(engine.command_names(PROFILE)))
        self.assertLessEqual({"more", "less", "brief", "on", "off", "play", "pause", "stop", "previous", "next",
                              "voice", "speed", "say", "test", "setup", "doctor", "help"}, listed)
        for hidden in engine.command_names(PROFILE, hidden=True):
            self.assertNotIn("vc " + hidden, out)
        for gone in ("read", "ping", "sessions", "move", "history", "replay", "status", "resume", "interrupt", "voices"):
            self.assertNotIn("vc " + gone, out)

    def test_here_and_free_are_the_old_names_of_stay_and_follow(self):
        # They still work, and the help no longer lists them: the engine counts them among what it leaves out.
        self.assertLessEqual({"here", "free"}, set(engine.command_names(PROFILE, hidden=True)))
        self.assertLessEqual({"stay", "follow"}, set(engine.command_names(PROFILE)))
        out = self.vc("help").stdout
        self.assertIn("vc stay                      the voice moves to this session and stays, whatever you do elsewhere", out)
        self.assertIn("vc follow                    the voice follows you again, to where you send a message or answer", out)
        for old in ("here", "free"):
            self.assertNotIn("vc " + old, out)
        self.assertEqual(self.vc("here").stdout, self.vc("stay").stdout)  # nothing to hold without a session
        self.assertEqual(self.vc("free").stdout, self.vc("follow").stdout)
        self.assertEqual(self.vc("follow").stdout.strip(), "The voice was not held: it follows you.")

    def test_the_commands_that_are_gone_are_no_commands_even_here(self):
        for word in ("read", "ping", "status", "sessions", "move", "history", "replay", "back", "forward", "resume",
                     "interrupt", "voices", "toggle"):
            result = self.vc(word)
            self.assertEqual((result.returncode, result.stdout.strip()),
                             (1, "`%s` is not a command. Type `vc help` for the commands." % word), word)
            self.assertEqual(self.vc("--session", "s-one", word).returncode, 1, word)

    @unittest.skipIf(os.name == "nt", "bin/vc is the POSIX launcher; Windows uses bin/vc.cmd")
    def test_the_vc_launcher_of_the_plugin_runs_the_bridge_with_the_pipes_of_an_app(self):
        # What a Mac app starts: this plugin's `vc` script, which hands over to the right Python and then is the
        # bridge. The bridge talks JSON lines, so nothing else may be written to standard output or standard error,
        # and it starts no controller before the first `read`: nothing is spoken here, and nothing could be.
        with open(os.path.join(ROOT, "vendor", "ENGINE.json"), encoding="utf-8") as handle:
            pinned = json.load(handle)
        proc = subprocess.Popen([os.path.join(ROOT, "bin", "vc"), "bridge"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env)
        try:
            out, err = proc.communicate(b'{"cmd":"hello","client":"reader-mac","version":"0.1"}\n{"cmd":"quit"}\n',
                                        timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        self.assertEqual((proc.returncode, err), (0, b""))
        hello = json.loads(out.decode("utf-8"))
        # the engine's own tests check what else the hello lists (its commands and speeds)
        self.assertEqual({key: hello.get(key) for key in ("event", "engine", "protocol")},
                         {"event": "hello", "engine": pinned["version"], "protocol": pinned["protocol"]})
        self.assertIn("read", hello.get("commands", []))
        self.assertEqual(out.count(b"\n"), 1)
        control = os.path.join(self.home, "control")
        self.assertEqual([name for name in os.listdir(control) if name.endswith(".sock")]
                         if os.path.isdir(control) else [], [])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "say.log")))

    def test_doctor_lists_the_sessions_and_marks_the_one_with_the_voice(self):
        self.use_stub_voice()
        out = self.vc("doctor").stdout
        self.assertIn("info     no sessions seen yet", out)
        self.seed(
            "ownership.touch('s-one', '/work/alpha')\n"
            "time.sleep(0.05)\n"
            "ownership.touch('s-two', '/work/beta', 'Fix the login')\n"
            "ownership.is_owner('s-one')\n"
        )
        out = self.vc("doctor").stdout
        self.assertIn("info     sessions, newest first (* is the main session, the one with the voice):", out)
        self.assertIn("info     main session: s-one", out)
        beta = [line for line in out.splitlines() if "beta" in line][0]
        alpha = [line for line in out.splitlines() if "alpha" in line][0]
        self.assertTrue(beta.startswith("info       "), beta)
        self.assertNotIn("*", beta)
        self.assertIn("Fix the login", beta)
        self.assertIn("*", alpha)
        self.assertLess(out.index("beta"), out.index("alpha"))  # newest first

    def test_doctor_lists_ten_sessions_and_counts_the_rest(self):
        self.seed("".join("ownership.touch('s-%d', '/work/folder%d')\n" % (number, number) for number in range(13)))
        lines = self.vc("doctor").stdout.splitlines()
        rows = [line for line in lines if re.match(r"^info\s+[* ]\s+\d+\s+folder\d+ ", line)]
        self.assertEqual(len(rows), 10)
        self.assertIn("info       and 3 more", lines)

    def test_status_tells_a_session_without_the_voice_that_it_pings(self):
        self.seed("ownership.is_owner('s-one', '/work/alpha')\nownership.touch('s-two', '/work/beta')\n")
        out = self.vc("--session", "s-two").stdout
        self.assertIn("This session pings: another session has the voice, the one you last acted in. Type vc stay to bring "
                      "it.", out)

    def test_status_says_when_hooks_are_not_running_here(self):
        # Inside a session, a hook event comes just before any command. A
        # session with none has not loaded the plugin's hooks.
        self.seed("ownership.is_owner('s-one', '/work/alpha')\n")
        self.env["CLAUDE_CODE_SESSION_ID"] = "s-two"
        out = self.vc().stdout
        self.assertIn("Hooks are not running in this session", out)
        self.assertIn("/reload-plugins", out)
        doctor = self.vc("doctor")
        self.assertIn("PROBLEM  hooks are running in this session", doctor.stdout)
        # A hook event was just seen: nothing to report.
        self.seed("ownership.touch('s-two', '/work/beta')\n")
        out = self.vc().stdout
        self.assertNotIn("Hooks are not running", out)
        self.assertIn("another session has the voice", self.vc("--session", "s-two").stdout)
        self.assertIn("ok       hooks are running in this session", self.vc("doctor").stdout)

    def test_a_session_open_before_the_update_is_told_its_prompt_hook_is_not_running(self):
        # The reply hook runs in this session, so it is read; its start hook is the old one, which never runs.
        self.seed("ownership.is_owner('s-one', '/work/alpha')\nownership.touch('s-two', '/work/beta')\n")
        self.env["CLAUDE_CODE_SESSION_ID"] = "s-two"
        out = self.vc().stdout
        self.assertIn("its prompt hook is not running", out)
        self.assertNotIn("Hooks are not running", out)
        self.assertIn("PROBLEM  the prompt hook runs in this session", self.vc("doctor").stdout)
        # Once the start hook has run in the session, it says nothing of the kind.
        started = subprocess.run([sys.executable, START_HOOK], text=True, capture_output=True, env=self.env,
                                 timeout=20, input=json.dumps({"hook_event_name": "UserPromptSubmit",
                                                               "session_id": "s-two", "prompt": "hello"}))
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertNotIn("its prompt hook is not running", self.vc().stdout)
        self.assertIn("ok       the prompt hook runs in this session", self.vc("doctor").stdout)

    def test_hooks_check_stays_quiet_outside_a_session_and_in_scripted_runs(self):
        self.assertNotIn("Hooks are not running", self.vc().stdout)
        self.assertNotIn("hooks are running", self.vc("doctor").stdout)
        self.env["CLAUDE_CODE_SESSION_ID"] = "s-two"
        self.env["CLAUDE_CODE_SESSION_ATTENDED"] = "0"
        self.assertNotIn("Hooks are not running", self.vc().stdout)
        # Asking about another session says nothing about this one.
        self.env["CLAUDE_CODE_SESSION_ATTENDED"] = "1"
        self.assertNotIn("Hooks are not running", self.vc("--session", "s-nine").stdout)

    def test_session_end_frees_the_voice(self):
        self.use_stub_voice()
        self.seed("ownership.is_owner('s-one', '/work/alpha')\n")

        def hook(payload):
            return subprocess.run([sys.executable, SESSION_HOOK], input=json.dumps(payload), text=True,
                                  capture_output=True, env=self.env, timeout=10)

        # A notification of another kind is left alone.
        done = hook({"hook_event_name": "Notification", "session_id": "s-one",
                     "notification_type": "idle_prompt", "message": "Claude is waiting for your input"})
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        time.sleep(0.6)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "say.log")))

        hook({"hook_event_name": "SessionEnd", "session_id": "s-one", "reason": "other", "cwd": "/work/alpha"})
        self.assertIn("owner=none", self.vc().stdout)
        self.assertFalse(os.path.exists(os.path.join(self.home, "control", "s-one.sock")))

    def test_session_end_drops_the_reply_brief_held_for_it(self):
        # Brief holds a reply until its spoken version comes; after an Esc no Stop comes, and the window may close.
        os.makedirs(self.home, exist_ok=True)
        state = os.path.join(self.home, "brief-state.json")
        with open(state, "w", encoding="utf-8") as handle:
            json.dump({"s-one": {"turn": "p1", "asked": time.time(), "reply": "I changed the session file.",
                                 "at": time.time()},
                       "s-two": {"turn": "p2", "asked": time.time(), "reply": "Another session waits.",
                                 "at": time.time()}}, handle)
        done = subprocess.run([sys.executable, SESSION_HOOK], text=True, capture_output=True, env=self.env, timeout=10,
                              input=json.dumps({"hook_event_name": "SessionEnd", "session_id": "s-one",
                                                "reason": "prompt_input_exit", "cwd": "/work/alpha"}))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        with open(state, encoding="utf-8") as handle:
            records = json.load(handle)
        self.assertNotIn("s-one", records)
        self.assertNotIn("I changed the session file.", json.dumps(records))
        self.assertEqual(records["s-two"]["reply"], "Another session waits.")  # another session's turn goes on


if __name__ == "__main__":
    unittest.main()
