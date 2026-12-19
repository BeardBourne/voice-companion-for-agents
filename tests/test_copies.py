#!/usr/bin/env python3
"""The plugin on a Mac that also has the standalone reader, at another version of the engine.

The reader keeps its copy in VC_HOME/engine; here a copy of this plugin's pinned
engine stands in for it. The plugin records its own folder in VC_HOME/plugin-root.
Both share the rest of VC_HOME, and the rules are the engine's: which copy answers
`vc` (the plugin's while it is installed), that a copy never sends commands to a
controller of another protocol, and that what one copy removes or updates, the
other keeps working.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

_WINDOWS_SKIP = "legacy update fixtures use fcntl.flock and AF_UNIX stand-ins"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the `vc` launcher; the
# engine's programs are started by their file names.
REACHES = ["bin"]
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]
import test_hook as base  # noqa: E402
import test_reliability as helpers  # noqa: E402

SESSION_HOOK = helpers.SESSION_HOOK
START_HOOK = helpers.START_HOOK

# Stands in for a controller of another copy of the engine: it holds the lock and the socket the
# way a real one does, says what it is told to say to `ping`, and writes down what it receives.
OTHER = r'''
import fcntl, json, os, select, socket, sys, time
sys.path.insert(0, %(engine)r)
from voice_companion import state
name, number, delay, log = sys.argv[1:5]
path = state.socket_path(name)
os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
lock = open(path + ".lock", "a+")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
try:
    os.unlink(path)
except OSError:
    pass
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(path)
server.listen(8)
with open(state.pid_path(name), "w") as handle:
    handle.write(str(os.getpid()))
open(log + ".ready", "w").close()
leave_at = None
while leave_at is None or time.time() < leave_at:
    ready, _, _ = select.select([server], [], [], 0.05)
    if not ready:
        continue
    conn, _ = server.accept()
    data = b""
    while not data.endswith(b"\n"):
        chunk = conn.recv(65536)
        if not chunk:
            break
        data += chunk
    if not data.strip():
        conn.close()
        continue
    command = json.loads(data.decode("utf-8")).get("cmd")
    with open(log, "a") as handle:
        handle.write(command + "\n")
    if command == "ping":
        answer = {"ok": True, "session": name, "version": "other", "root": "/elsewhere"}
        if number != "none":
            answer["protocol"] = int(number)
    elif command == "retire":
        leave_at = time.time() + float(delay)
        answer = {"ok": True, "busy": float(delay) > 0}
    elif command == "shutdown":
        leave_at = time.time()
        answer = {"ok": True}
    else:
        answer = {"ok": True, "misread": command}
    conn.sendall((json.dumps(answer) + "\n").encode("utf-8"))
    conn.close()
for leftover in (path, state.pid_path(name)):
    try:
        os.unlink(leftover)
    except OSError:
        pass
'''


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.home = os.path.join(self.dir, "home")
        base.write_say(self.dir)
        self.log = os.path.join(self.dir, "say.log")
        self.env = helpers.env_for(self.dir)
        self.procs = []

    def tearDown(self):
        for proc in self.procs:
            proc.kill()
            proc.wait(timeout=5)
        subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r)\nfrom voice_companion import client\nclient.shutdown_all()" % ENGINE],
                       env=self.env, capture_output=True, timeout=30)
        helpers.stop_controllers(self.dir)

    def start_hook(self, payload):
        os.makedirs(self.home, exist_ok=True)
        open(os.path.join(self.home, "first-run"), "a").close()  # the first-run line is not what is tested
        return subprocess.run([sys.executable, START_HOOK], input=json.dumps(payload), text=True,
                              capture_output=True, env=self.env, timeout=20)

    def session_start(self, session="s1", source="startup"):
        result = self.start_hook({"hook_event_name": "SessionStart", "session_id": session, "source": source,
                                   "cwd": "/work/app"})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def shim(self, *args):
        return subprocess.run([os.path.join(self.home, "bin", "vc"), *args], env=self.env, capture_output=True,
                              text=True, timeout=30)

    def reader(self):
        """A copy of the pinned engine in the place the standalone reader keeps its own."""
        shutil.copytree(ENGINE, os.path.join(self.home, "engine"), symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "ENGINE.json"))
        return os.path.join(self.home, "engine")

    def start_other(self, name="s1", number=99, delay=0):
        script = os.path.join(self.dir, "other.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(OTHER % {"engine": ENGINE})
        out = os.path.join(self.dir, "other.log")
        proc = subprocess.Popen([sys.executable, script, name, str(number), str(delay), out], env=self.env,
                                stdin=subprocess.DEVNULL)
        self.procs.append(proc)
        self.assertTrue(self.wait(lambda: os.path.exists(out + ".ready")))
        return proc

    def wait(self, check, timeout=8.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if check():
                    return True
            except Exception:
                pass
            time.sleep(0.05)
        return False

    def received(self):
        try:
            return base.read(os.path.join(self.dir, "other.log")).split()
        except OSError:
            return []


class SharedCommandTest(Case):
    def test_the_first_session_records_the_plugin_and_writes_the_shared_command(self):
        self.session_start()
        with open(os.path.join(self.home, "plugin-root"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), ROOT)
        status = self.shim()
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("enabled=True owner=s1", status.stdout)  # the plugin's own command answers
        self.assertIn("vc more | less", self.shim("help").stdout)

    def test_the_plugin_answers_while_it_is_installed_and_the_reader_when_it_is_not(self):
        self.session_start()
        reader = self.reader()
        # The reader is installed too: the plugin's own command still answers, so a reader app sees its sessions.
        out = self.shim().stdout
        self.assertIn("enabled=True owner=s1", out)
        self.assertIn("vc more | less", self.shim("help").stdout)
        # The plugin goes, and its record names a folder that is no longer there: the reader's own copy answers.
        with open(os.path.join(self.home, "plugin-root"), "w", encoding="utf-8") as handle:
            handle.write(os.path.join(self.dir, "a-plugin-that-is-gone"))
        out = self.shim().stdout
        self.assertIn("enabled=True", out)
        self.assertNotIn("owner=", out)  # the reader has no sessions of its own
        self.assertNotIn("vc more | less", self.shim("help").stdout)  # nor the ladder
        shutil.rmtree(reader)
        self.assertEqual(self.shim().returncode, 1)  # neither is there now, and the command says so

    def test_a_hook_does_not_write_over_a_newer_shared_command(self):
        os.makedirs(os.path.join(self.home, "bin"))
        newer = "#!/bin/sh\n# vc-shim 99\necho a newer copy answers\n"
        base.write_executable(os.path.join(self.home, "bin", "vc"), newer)
        self.session_start()
        self.assertEqual(base.read(os.path.join(self.home, "bin", "vc")), newer)
        with open(os.path.join(self.home, "plugin-root"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), ROOT)  # the plugin still says where it is

    def test_the_reader_keeps_the_settings_of_the_plugin_when_it_saves_its_own(self):
        os.makedirs(self.home)
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as handle:
            json.dump({"brief": True, "ladder": "steps"}, handle)
        self.session_start()
        self.reader()
        done = self.shim("config", "rate", "230")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        with open(os.path.join(self.home, "config.json"), encoding="utf-8") as handle:
            config = json.load(handle)
        self.assertEqual((config["rate"], config["brief"], config["ladder"]), (230, True, "steps"))
        # And the plugin still reads them.
        listing = subprocess.run([sys.executable, helpers.CLI, "config"], env=self.env, capture_output=True,
                                 text=True, timeout=30).stdout
        self.assertIn("brief=on", listing)
        self.assertIn("ladder=steps", listing)
        self.assertIn("rate=230", listing)


class UpdateAndRemovalTest(Case):
    def start_controller(self, engine_root, session):
        proc = subprocess.Popen([sys.executable, os.path.join(engine_root, "voice_companion", "controller.py"),
                                 "--session", session, "--voice", "Test Voice", "--rate", "200"],
                                env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self.procs.append(proc)
        socket_path = os.path.join(self.home, "control", session + ".sock")
        self.assertTrue(self.wait(lambda: os.path.exists(socket_path)))
        return proc

    def test_an_update_retires_the_helpers_of_the_old_folder_and_leaves_the_readers_alone(self):
        os.makedirs(self.home)
        old = os.path.join(self.dir, "plugin-old")
        shutil.copytree(ENGINE, os.path.join(old, "vendor"), symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        with open(os.path.join(self.home, "plugin-root"), "w", encoding="utf-8") as handle:
            handle.write(old)
        reader = self.reader()
        before = self.start_controller(os.path.join(old, "vendor"), "old")
        beside = self.start_controller(reader, "reader")
        self.session_start("fresh", source="startup")  # the plugin has moved: this is the new folder
        self.assertEqual(before.wait(timeout=10), 0)  # it finished, being idle, and left
        self.assertIsNone(beside.poll())
        self.assertTrue(os.path.exists(os.path.join(self.home, "control", "reader.sock")))
        with open(os.path.join(self.home, "plugin-root"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), ROOT)

    def test_nothing_is_retired_when_the_plugin_did_not_move(self):
        self.session_start("one")
        proc = self.start_controller(ENGINE, "mine")
        self.session_start("two")
        time.sleep(0.8)
        self.assertIsNone(proc.poll())

    def test_the_plugin_goes_on_when_the_reader_is_removed(self):
        self.session_start()
        reader = self.reader()
        self.assertIn("owner=s1", self.shim().stdout)  # the plugin's copy answers beside the reader's
        shutil.rmtree(reader)
        # The same Quick Action and tool for chat apps call the shared command; it is the plugin's as before.
        self.assertIn("owner=s1", self.shim().stdout)
        helpers.run(self.dir, "Stop", session="s1", last_assistant_message="Still read after the reader went.",
                    prompt_id="p1")
        base.wait_for(self.log, "Still read after the reader went.")


class OtherVersionTest(Case):
    def test_a_reply_is_read_when_a_controller_of_another_version_was_in_the_way(self):
        base.write_config(self.dir)
        self.start_other(name=base.SESSION, number=99, delay=0.5)
        helpers.run(self.dir, "Stop", last_assistant_message="Read after the older controller.", prompt_id="p1")
        base.wait_for(self.log, "Read after the older controller.")
        self.assertEqual(set(self.received()), {"ping", "retire"})  # it was never sent the reply

    def test_a_reading_that_could_not_be_sent_is_not_spoken_over_the_other_controller(self):
        os.makedirs(self.home)
        code = (
            "import sys; sys.path[:0] = [%r, %r]\n"
            "from unittest import mock\n"
            "from voice_companion import client\n"
            "from vc_agents import settings\n"
            "from vc_agents.claude_code import reply_hook\n"
            "answer = {'ok': False, 'sent': False, 'error': 'another version of Voice Companion is still reading'}\n"
            "with mock.patch.object(client, 'enqueue', return_value=answer), \\\n"
            "     mock.patch.object(client, 'is_available', return_value=True), \\\n"
            "     mock.patch('subprocess.run') as run:\n"
            "    reply_hook._enqueue_text('s1', 'Not for the other copy to talk over.', 'r1', 'final', settings.load())\n"
            "    print(run.called)\n" % (ROOT, ENGINE)
        )
        out = subprocess.run([sys.executable, "-c", code], env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "False"), out.stderr)
        self.assertIn("a controller of another version is still reading", base.read(os.path.join(self.home, "voice-companion.log")))

    def test_the_status_of_a_session_whose_controller_is_of_another_version_says_so(self):
        self.session_start(base.SESSION)
        self.start_other(name=base.SESSION, number=99)
        out = subprocess.run([sys.executable, helpers.CLI, "--session", base.SESSION], env=self.env,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Another version of Voice Companion is reading", out.stdout)
        self.assertEqual(set(self.received()), {"ping"})


if __name__ == "__main__":
    unittest.main()


# The legacy fixtures above are POSIX-only; on Windows every test in this module is reported as
# skipped with its reason, rather than failing at import. Windows-specific coverage lives in
# test_windows.py and the engine's Windows suites.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
