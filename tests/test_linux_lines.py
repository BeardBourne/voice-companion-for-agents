#!/usr/bin/env python3
"""What a session says on Linux: the lines are chosen by the platform, and say what is missing and what to do.

A stranger on a plain Ubuntu machine met the Mac's words (Siri, xcode-select) and no word about the voice that was
missing. The platform is set in a child process after the imports, with a private VC_HOME: nothing here touches the
real home folder, and nothing speaks.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

_WINDOWS_SKIP = "Linux-only diagnostic wording and no-Python launcher tests"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the launchers, the script
# that runs without Python, and the manifest.
REACHES = [".claude-plugin/plugin.json", "bin", "vc_agents/claude_code/no_python.sh"]
ENGINE = os.path.join(ROOT, "vendor")
NO_PYTHON = os.path.join(ROOT, "vc_agents", "claude_code", "no_python.sh")
CLI = os.path.join(ROOT, "vc_agents", "cli.py")
STUB_SAY = "#!/bin/sh\ncat >/dev/null\n"


class Private(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.home = os.path.join(self.dir, "home")
        stub = os.path.join(self.dir, "say-stub")
        with open(stub, "w", encoding="utf-8") as handle:
            handle.write(STUB_SAY)
        os.chmod(stub, 0o755)
        self.env = dict(os.environ, VC_HOME=self.home, VC_SAY=stub, VC_MEDIA="0")
        for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_SESSION_ATTENDED", "VC_OFF"):
            self.env.pop(name, None)

    def child(self, code, **extra):
        prelude = "import json, os, sys\nsys.path[:0] = [%r, %r]\n" % (ENGINE, ROOT)
        done = subprocess.run([sys.executable, "-c", prelude + code], env=dict(self.env, **extra), capture_output=True,
                              text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)


class FirstSessionTest(Private):
    def test_on_linux_with_no_voice_the_session_is_told_so_once_and_the_first_run_line_waits(self):
        out = self.child('''
from vc_agents.claude_code import start_hook
sys.platform = "linux"
out = {}
out["has_voice"] = start_hook._has_voice()
out["first"] = start_hook._first_run("s1", {})
out["again"] = start_hook._first_run("s1", {})
out["next_session"] = start_hook._first_run("s2", {})
out["kept_for_later"] = not os.path.exists(start_hook.FIRST_RUN)
print(json.dumps(out))
''')
        line = ("Voice Companion reads replies aloud, but no voice is installed yet, so nothing is heard. "
                "Type /vc setup piper to install one.")
        self.assertEqual(out["has_voice"], False)
        self.assertEqual(out["first"], line)
        self.assertIsNone(out["again"])  # once in a session, not at every prompt
        self.assertEqual(out["next_session"], line)  # a new session says it again, until a voice is there
        self.assertTrue(out["kept_for_later"], "the first-run line is said when the first voice is there")
        self.assertNotIn("Siri", line)
        self.assertNotIn("xcode", line)

    def test_on_linux_the_first_run_line_does_not_send_anyone_to_siri_voices(self):
        out = self.child('''
from vc_agents.claude_code import start_hook
from voice_companion import engines, state
os.environ["VC_ESPEAK"] = sys.executable
os.makedirs(engines.home("espeak"))
state.write_json(engines.manifest_path("espeak"), {"engine": "espeak"})
sys.platform = "linux"
print(json.dumps([start_hook._has_voice(), start_hook.first_line(False, True), start_hook.first_line(False, True, mac=True)]))
''')
        voice, linux, mac = out
        self.assertTrue(voice)  # an engine is installed: the line is said, as on a Mac
        self.assertEqual(linux[0], "Voice Companion reads replies aloud. Type /vc stop to stop a reading, and /vc to "
                                   "change what is read.")
        self.assertNotIn("Siri", linux[0])
        self.assertNotIn("setup", linux[1])
        self.assertTrue(mac[0].endswith("For Siri voices and the media keys, run /vc setup once."))

    def test_on_a_mac_a_voice_is_always_there(self):
        out = self.child('''
from vc_agents.claude_code import start_hook
sys.platform = "darwin"
print(json.dumps(start_hook._has_voice()))
''')
        self.assertTrue(out)


class NoPythonTest(Private):
    def said(self, system):
        stubs = os.path.join(self.dir, "stubs-" + system)
        os.makedirs(stubs)
        uname = os.path.join(stubs, "uname")
        with open(uname, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\necho %s\n" % system)
        os.chmod(uname, 0o755)
        shutil.rmtree(self.home, ignore_errors=True)
        done = subprocess.run(["sh", NO_PYTHON, "somewhere/start_hook.py"], input="{}", capture_output=True, text=True,
                              env={"PATH": stubs + ":/usr/bin:/bin", "VC_HOME": self.home, "HOME": self.dir}, timeout=20)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return json.loads(done.stdout)["systemMessage"]

    def test_without_python_the_words_are_the_machines(self):
        self.assertEqual(self.said("Linux"),
                         "Voice Companion needs Python 3. Install it with your package manager, for example: "
                         "sudo apt install python3")
        self.assertEqual(self.said("Darwin"),
                         "Voice Companion needs Python 3, which comes with the Command Line Tools. "
                         "Run xcode-select --install in a terminal.")


class DoctorTest(Private):
    def test_doctor_says_which_version_is_the_plugins(self):
        done = subprocess.run([sys.executable, CLI, "doctor"], env=self.env, capture_output=True, text=True, timeout=60)
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
            version = json.load(handle)["version"]
        self.assertIn("info     plugin: version %s, in %s" % (version, ROOT), done.stdout)

    def test_the_launcher_says_where_it_is_so_that_a_message_can_name_the_command_in_full(self):
        root = os.path.join(self.dir, "plugin")
        os.makedirs(os.path.join(root, "bin"))
        shutil.copy(os.path.join(ROOT, "bin", "vc"), os.path.join(root, "bin", "vc"))
        with open(os.path.join(root, "bin", "vc-python"), "w", encoding="utf-8") as handle:
            handle.write('#!/bin/sh\necho "$VC_LAUNCHER"\n')
        done = subprocess.run(["sh", os.path.join(root, "bin", "vc")], env=self.env, capture_output=True, text=True,
                              timeout=20)
        self.assertEqual(os.path.realpath(done.stdout.strip()), os.path.realpath(os.path.join(root, "bin", "vc")))


if __name__ == "__main__":
    unittest.main()


# The legacy fixtures above are POSIX-only; on Windows every test in this module is reported as
# skipped with its reason, rather than failing at import. Windows-specific coverage lives in
# test_windows.py and the engine's Windows suites.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
