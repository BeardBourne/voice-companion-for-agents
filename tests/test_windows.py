#!/usr/bin/env python3
"""The add-on's Windows launchers and installers, on a Windows PC (skipped elsewhere).

`bin\\vc-hook.cmd` without the engine's own Python says so once in a session's start and does nothing else;
`vc codex install` writes the PowerShell hook commands and the stable batch launcher beside their Python helper;
`vc dsh install` writes its stable batch launcher and names it in the harness's patch file; the helpers find the
add-on through the UTF-8 records and pass the event's stdin on.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]
WINDOWS = os.name == "nt"
CLI = os.path.join(ROOT, "vc_agents", "cli.py")
HOOK_CMD = os.path.join(ROOT, "bin", "vc-hook.cmd")
CMD = os.environ.get("ComSpec") or "cmd.exe"


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class RecogniseTest(unittest.TestCase):
    """The hooks file finds ours in both spellings, so a reinstall or a removal sees what it wrote."""

    def setUp(self):
        from vc_agents.codex import install
        self.install = install

    def test_the_sh_form_and_the_powershell_form_are_both_ours(self):
        posix = {"hooks": [{"type": "command", "command": "sh '/home/a/.voice-companion/codex/vc-hook' start"}]}
        windows = {"hooks": [{"type": "command", "command": self.install.windows_command("reply")}]}
        quoted = {"hooks": [{"type": "command",
                             "command": '& "C:\\Users\\A B\\.voice-companion\\codex\\vc-hook.cmd" session'}]}
        self.assertTrue(self.install._ours(posix))
        self.assertTrue(self.install._ours(windows))
        self.assertTrue(self.install._ours({"hooks": [{"type": "command", "commandWindows": windows["hooks"][0]["command"]}]}))
        self.assertTrue(self.install._ours(quoted))
        self.assertFalse(self.install._ours({"hooks": [{"type": "command", "command": "/usr/local/bin/other start"}]}))

    def test_the_powershell_command_quotes_the_launcher_path(self):
        command = self.install.windows_command("start")
        self.assertTrue(command.startswith("& '"))
        self.assertTrue(command.endswith("' start"))
        self.assertIn("vc-hook.cmd", command)


@unittest.skipUnless(WINDOWS, "the Windows batch launchers, run by cmd.exe")
class WindowsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.home = os.path.join(self.dir, "home with space 日本語")
        self.env = dict(os.environ, VC_HOME=self.home, VC_MEDIA="0")
        for name in ("CODEX_HOME", "DSH_HOME", "DSH_PROFILE", "DSH_PROFILE_DIR", "CLAUDE_CODE_SESSION_ID"):
            self.env.pop(name, None)

    def vc(self, *args):
        return subprocess.run([sys.executable, CLI] + list(args), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=self.env, timeout=60)

    def hook(self, payload, home=None, name="start"):
        env = dict(self.env, VC_HOME=home or self.home)
        command = '"%s" /d /s /c ""%s" %s"' % (CMD, HOOK_CMD, name)
        return subprocess.run(command, input=json.dumps(payload), capture_output=True,
                              text=True, encoding="utf-8", errors="replace", env=env, timeout=30)

    def test_the_python_entry_runs_the_plugins_vc_commands_under_the_engine_python(self):
        done = subprocess.run([sys.executable, os.path.join(ROOT, "bin", "vc.py"), "hear"],
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env=self.env, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("You hear", done.stdout)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "vendor", "voice_companion", "cli.py")))

    def test_without_the_engine_python_a_start_says_so_once_and_does_nothing(self):
        payload = {"hook_event_name": "SessionStart", "session_id": "s1", "cwd": self.dir}
        first = self.hook(payload)
        self.assertEqual(first.returncode, 0, first.stderr)
        message = json.loads(first.stdout.strip())
        self.assertIn("install.ps1", message["systemMessage"])
        self.assertTrue(os.path.exists(os.path.join(self.home, "no-python-said")))
        self.assertEqual(sorted(os.listdir(self.home)), ["no-python-said"])  # no state, no owner, no sound
        second = self.hook(payload)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout.strip(), "")
        other = self.hook({"hook_event_name": "PreToolUse", "session_id": "s1"}, home=os.path.join(self.dir, "other"),
                          name="reply")
        self.assertEqual((other.returncode, other.stdout.strip()), (0, ""))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "other", "no-python-said")))

    def test_codex_install_writes_the_powershell_forms_and_the_batch_launcher(self):
        from vc_agents.codex import install
        codex = os.path.join(self.dir, "codex")
        os.makedirs(codex)
        done = self.vc("codex", "install", "--codex-home", codex)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        hooks = json.loads(read(os.path.join(codex, "hooks.json")))["hooks"]
        launcher = os.path.join(self.home, "codex", "vc-hook.cmd")
        helper = os.path.join(self.home, "codex", "vc-hook.py")
        self.assertTrue(os.path.isfile(launcher))
        self.assertTrue(os.path.isfile(helper))
        self.assertFalse(os.path.exists(os.path.join(self.home, "codex", "vc-hook")))
        self.assertEqual(sorted(hooks), sorted(event for event, _name in install.EVENTS))
        for event, name in install.EVENTS:
            handler = hooks[event][0]["hooks"][0]
            self.assertEqual(handler["commandWindows"], "& '%s' %s" % (launcher, name))
            self.assertIn("codex/vc-hook", handler["command"].replace("\\", "/"))
            self.assertTrue(handler["command"].endswith(" " + name))
            self.assertTrue(install._ours(hooks[event][0]))
        before = read(os.path.join(codex, "hooks.json"))
        self.assertEqual(self.vc("codex", "install", "--codex-home", codex).returncode, 0)
        self.assertEqual(read(os.path.join(codex, "hooks.json")), before)
        self.assertEqual(self.vc("codex", "remove", "--codex-home", codex).returncode, 0)
        for leftover in (os.path.join(codex, "hooks.json"), launcher, helper):
            self.assertFalse(os.path.exists(leftover), leftover)

    def test_a_removal_finds_the_hook_written_in_the_other_form(self):
        from vc_agents.codex import install
        codex = os.path.join(self.dir, "codex")
        os.makedirs(codex)
        own = {"type": "command", "command": "/usr/local/bin/my-hook", "timeout": 5}
        written = {"hooks": {"Stop": [{"hooks": [own]}, {"hooks": [{"type": "command",
                   "command": "sh '/home/a/.voice-companion/codex/vc-hook' reply", "timeout": 10}]}]}}
        write(os.path.join(codex, "hooks.json"), json.dumps(written))
        done = self.vc("codex", "remove", "--codex-home", codex)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        left = json.loads(read(os.path.join(codex, "hooks.json")))
        self.assertEqual(left, {"hooks": {"Stop": [{"hooks": [own]}]}})
        self.assertTrue(install._ours({"hooks": [{"command": "sh '/a/codex/vc-hook' start"}]}))

    def test_dsh_install_names_the_batch_launcher_and_takes_it_out_again(self):
        from vc_agents.dsh import install
        dsh = os.path.join(self.dir, "dsh")
        os.makedirs(dsh)
        done = self.vc("dsh", "install", "--dsh-home", dsh)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        patch = read(os.path.join(dsh, install.PATCH))
        launcher = os.path.join(self.home, "dsh", "vc-hook.cmd")
        helper = os.path.join(self.home, "dsh", "vc-hook.py")
        self.assertIn(json.dumps(launcher), patch)
        self.assertTrue(os.path.isfile(launcher))
        self.assertTrue(os.path.isfile(helper))
        self.assertFalse(os.path.exists(os.path.join(self.home, "dsh", "vc-hook")))
        self.assertTrue(os.path.isfile(os.path.join(self.home, "dsh", "plugin", "index.js")))
        self.assertIn("windowsHide: true", read(os.path.join(self.home, "dsh", "plugin", "index.js")))
        before = read(os.path.join(dsh, install.PATCH))
        self.assertEqual(self.vc("dsh", "install", "--dsh-home", dsh).returncode, 0)
        self.assertEqual(read(os.path.join(dsh, install.PATCH)), before)
        self.assertEqual(self.vc("dsh", "remove", "--dsh-home", dsh).returncode, 0)
        for leftover in (os.path.join(dsh, install.PATCH), launcher, helper,
                         os.path.join(self.home, "dsh", "plugin", "index.js")):
            self.assertFalse(os.path.exists(leftover), leftover)

    def _fake_addon(self):
        addon = os.path.join(self.dir, "fake add-on 日本語")
        os.makedirs(os.path.join(addon, "bin"))
        write(os.path.join(addon, "bin", "vc-hook.cmd"), "@echo off\r\n")
        os.makedirs(os.path.join(addon, "vc_agents", "claude_code"))
        write(os.path.join(addon, "vc_agents", "claude_code", "start_hook.py"), "\n".join([
            "import json, os, sys",
            "data = sys.stdin.read()",
            'print(json.dumps({"agent": os.environ.get("VC_AGENT"), "home": os.environ.get("VC_HOME"), "in": data}))',
            "",
        ]))
        return addon

    def test_a_stable_launcher_helper_finds_the_addon_through_a_utf8_record_and_passes_stdin(self):
        from vc_agents.codex import install as codex_install
        from vc_agents.dsh import install as dsh_install
        codex = os.path.join(self.dir, "codex")
        dsh = os.path.join(self.dir, "dsh")
        os.makedirs(codex)
        os.makedirs(dsh)
        self.assertEqual(self.vc("codex", "install", "--codex-home", codex).returncode, 0)
        self.assertEqual(self.vc("dsh", "install", "--dsh-home", dsh).returncode, 0)
        addon = self._fake_addon()
        write(os.path.join(self.home, "codex", "add-on"), addon)
        write(os.path.join(self.home, "dsh", "add-on"), addon)
        for helper, agent in ((os.path.join(self.home, "codex", "vc-hook.py"), "codex"),
                              (os.path.join(self.home, "dsh", "vc-hook.py"), "dsh")):
            done = subprocess.run([sys.executable, helper, "start"], input='{"hook_event_name":"SessionStart"}',
                                  capture_output=True, text=True, encoding="utf-8", env=self.env, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            answered = json.loads(done.stdout)
            self.assertEqual(answered["agent"], agent)
            self.assertEqual(os.path.normcase(os.path.abspath(answered["home"])),
                             os.path.normcase(os.path.abspath(self.home)))
            self.assertEqual(answered["in"], '{"hook_event_name":"SessionStart"}')
        self.assertTrue(codex_install._ours({"hooks": [{"commandWindows":
                          "& '%s' start" % os.path.join(self.home, "codex", "vc-hook.cmd")}]}))
        self.assertTrue(dsh_install.has_row(read(os.path.join(dsh, dsh_install.PATCH))))


if __name__ == "__main__":
    unittest.main()
