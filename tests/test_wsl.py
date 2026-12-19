#!/usr/bin/env python3
"""The WSL bridge: the translator's paths and encoding, and the launcher's choice of side.

These tests do not need WSL. A stand-in `wslpath` (and, for the launcher test, a stand-in cmd.exe and a
Windows home with a `python/python.exe`) lets them exercise the POSIX code that runs inside WSL: the hook JSON
and the path-valued options are converted, text is not touched, UTF-8 and invalid bytes survive, a missing or
disabled WSLInterop entry falls back to the Linux add-on, and the bridge passes the WSL variables it needs.
"""
import base64
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REACHES = ["bin/vc-wsl", "bin/vc-wsl.py", "bin/vc-python", "vendor/bin/vc-python"]
TRANSLATOR = os.path.join(ROOT, "bin", "vc-wsl.py")
LAUNCHER = os.path.join(ROOT, "bin", "vc-python")
POSIX = os.name != "nt"
NO_POSIX = "the WSL side of the add-on is POSIX (macOS and Linux); Windows Python does not run it"

FAKE_WSLPATH = """#!{python}
import json, os, sys
args = sys.argv[1:]
path = args[-1] if args else ""
log = os.environ.get("VC_TEST_FAKE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"argv": args}}, ensure_ascii=False) + "\\n")
if path.startswith("/home/"):
    out = "\\\\\\\\wsl.localhost\\\\Ubuntu" + path.replace("/", "\\\\")
elif path.startswith("/mnt/c/"):
    out = "C:" + path[len("/mnt/c"):].replace("/", "\\\\")
else:
    sys.exit(2)
sys.stdout.buffer.write(out.encode("utf-8") + b"\\n")
"""

ECHO_TARGET = """#!{python}
import base64, json, os, sys
def env(name):
    return os.environ.get(name)
out = {{"argv": sys.argv[1:], "stdin_b64": base64.b64encode(sys.stdin.buffer.read()).decode("ascii"),
       "cwd": os.getcwd(), "env": {{name: env(name) for name in
       ("VC_HOME", "VC_WSL_BRIDGE", "VC_WSL_DISTRO", "VC_LAUNCHER", "VC_AGENT", "VC_PLACE",
        "CLAUDE_PLUGIN_ROOT", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_SESSION_ID", "WSLENV", "PATH")}}}}
sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
"""

FAKE_CMD = """#!{python}
import os, sys
sys.stdin.buffer.read()  # as the real cmd.exe does: it would steal a hook's JSON if it inherited the pipe
line = " ".join(sys.argv[1:])
if line.endswith("echo %USERPROFILE%"):
    value = os.environ["VC_TEST_PROFILE"]
elif line.endswith("echo %VC_HOME%"):
    value = os.environ.get("VC_TEST_WINHOME", "%VC_HOME%")
else:
    sys.exit(9)
with open(os.environ["VC_TEST_CMD_LOG"], "a", encoding="utf-8") as handle:
    handle.write(line + "\\n")
sys.stdout.buffer.write((value + "\\r\\n").encode("utf-16-le"))
"""

FAKE_WSLPATH_LAUNCHER = """#!{python}
import os, sys
args = sys.argv[1:]
path = args[-1]
if "-u" in args:
    out = os.environ["VC_TEST_HOME_LINUX"]
elif "-w" in args:
    out = "//" + path.lstrip("/")
else:
    sys.exit(9)
sys.stdout.buffer.write(out.encode("utf-8") + b"\\n")
"""


def write_script(path, text, python=None):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text.replace("{python}", python or sys.executable).replace("{{", "{").replace("}}", "}"))
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


@unittest.skipUnless(POSIX, NO_POSIX)
class TranslatorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.target = write_script(os.path.join(self.dir, "echo_target.py"), ECHO_TARGET)
        self.fake = write_script(os.path.join(self.dir, "wslpath"), FAKE_WSLPATH)
        self.log = os.path.join(self.dir, "wslpath.log")
        self.env = dict(os.environ)
        self.env.update({"VC_WSL_PY": sys.executable, "VC_WSL_SCRIPT": self.target, "VC_WSL_WSLPATH": self.fake,
                         "VC_TEST_FAKE_LOG": self.log})

    def run_translator(self, mode, args=(), stdin=b""):
        env = dict(self.env, VC_WSL_MODE=mode)
        done = subprocess.run([sys.executable, TRANSLATOR, *args], input=stdin, capture_output=True, env=env,
                              timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        return json.loads(done.stdout.decode("utf-8"))

    def test_hook_path_fields_are_converted_and_text_is_not(self):
        event = {
            "hook_event_name": "Stop", "session_id": "s-1",
            "cwd": "/home/u/プロジェクト folder",
            "transcript_path": "/home/u/.claude/projects/x/日本語.jsonl",
            "agent_transcript_path": "/mnt/c/agents/a.jsonl",
            "last_assistant_message": "日本語 /home/u/これは文です",
            "tool_input": {"file_path": "/home/u/a b.txt", "notebook_path": "/home/u/n.ipynb",
                           "path": "/mnt/c/work dir", "cwd": "/home/u/sub",
                           "command": "cat /home/u/a b.txt", "content": "see /home/u/x",
                           "old_string": "/mnt/c/keep", "prompt": "/home/u/not a path"},
            "other": "/home/u/untouched",
        }
        out = self.run_translator("hook", stdin=json.dumps(event, ensure_ascii=False).encode("utf-8"))
        self.assertEqual(out["argv"], [])
        got = json.loads(base64.b64decode(out["stdin_b64"]).decode("utf-8"))
        self.assertEqual(got["cwd"], "\\\\wsl.localhost\\Ubuntu\\home\\u\\プロジェクト folder")
        self.assertEqual(got["transcript_path"],
                         "\\\\wsl.localhost\\Ubuntu\\home\\u\\.claude\\projects\\x\\日本語.jsonl")
        self.assertEqual(got["agent_transcript_path"], "C:\\agents\\a.jsonl")
        self.assertEqual(got["last_assistant_message"], event["last_assistant_message"])
        self.assertEqual(got["tool_input"]["file_path"], "\\\\wsl.localhost\\Ubuntu\\home\\u\\a b.txt")
        self.assertEqual(got["tool_input"]["notebook_path"], "\\\\wsl.localhost\\Ubuntu\\home\\u\\n.ipynb")
        self.assertEqual(got["tool_input"]["path"], "C:\\work dir")
        self.assertEqual(got["tool_input"]["cwd"], "\\\\wsl.localhost\\Ubuntu\\home\\u\\sub")
        for name in ("command", "content", "old_string", "prompt"):
            self.assertEqual(got["tool_input"][name], event["tool_input"][name])
        self.assertEqual(got["other"], "/home/u/untouched")

    def test_relative_and_windows_paths_are_left_alone(self):
        event = {"cwd": "/home/u/w", "transcript_path": "relative/a.jsonl",
                 "tool_input": {"file_path": "src/a.py", "path": "C:\\already\\win"},
                 "last_assistant_message": "ok"}
        out = self.run_translator("hook", stdin=json.dumps(event).encode("utf-8"))
        got = json.loads(base64.b64decode(out["stdin_b64"]).decode("utf-8"))
        self.assertEqual(got["transcript_path"], "relative/a.jsonl")
        self.assertEqual(got["tool_input"]["file_path"], "src/a.py")
        self.assertEqual(got["tool_input"]["path"], "C:\\already\\win")
        with open(self.log, encoding="utf-8") as handle:
            calls = [json.loads(line) for line in handle if line.strip()]
        self.assertEqual([call["argv"][-1] for call in calls], ["/home/u/w"])

    def test_bad_json_and_invalid_utf8_pass_through_unchanged(self):
        for raw in (b"not json at all\n", b"\xff\xfe\x00bad", b"", b'["a", "/home/u/x"]'):
            out = self.run_translator("hook", stdin=raw)
            self.assertEqual(base64.b64decode(out["stdin_b64"]), raw)

    def test_a_failing_wslpath_leaves_the_path_as_it_was(self):
        event = {"cwd": "/unknown/place", "transcript_path": "/unknown/t.jsonl", "tool_input": {}}
        out = self.run_translator("hook", stdin=json.dumps(event).encode("utf-8"))
        got = json.loads(base64.b64decode(out["stdin_b64"]).decode("utf-8"))
        self.assertEqual(got["cwd"], "/unknown/place")
        self.assertEqual(got["transcript_path"], "/unknown/t.jsonl")

    def test_cli_translates_only_the_path_options(self):
        args = ["--session", "s", "say", "/mnt/c/this is text", "日本語",
                "--codex-home", "/home/u/codex", "--dsh-home=/mnt/c/dsh home",
                "--app-dir", "/mnt/c/app", "--root", "/home/u/root", "--codex-home=relative/dir",
                "--root=/unknown/root"]
        stdin = b"stdin for say is text, not JSON: /home/u/x \xe6\x97\xa5"
        env = dict(self.env, VC_WSL_MODE="cli")
        done = subprocess.run([sys.executable, TRANSLATOR, *args], input=stdin, capture_output=True, env=env,
                              timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        out = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual(out["argv"], [
            "--session", "s", "say", "/mnt/c/this is text", "日本語",
            "--codex-home", "\\\\wsl.localhost\\Ubuntu\\home\\u\\codex", "--dsh-home=C:\\dsh home",
            "--app-dir", "C:\\app", "--root", "\\\\wsl.localhost\\Ubuntu\\home\\u\\root",
            "--codex-home=relative/dir", "--root=/unknown/root"])
        self.assertEqual(base64.b64decode(out["stdin_b64"]), stdin)

    def test_missing_windows_python_or_script_is_an_error_not_a_crash(self):
        env = dict(self.env, VC_WSL_MODE="cli", VC_WSL_PY="")
        done = subprocess.run([sys.executable, TRANSLATOR, "help"], capture_output=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 127)
        self.assertIn(b"WSL bridge", done.stderr)


@unittest.skipUnless(POSIX, NO_POSIX)
class LauncherFallbackTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.target = write_script(os.path.join(self.dir, "echo_target.py"), ECHO_TARGET)
        self.env = dict(os.environ)
        for name in ("WSL_DISTRO_NAME", "WSLENV", "VC_WSL_BRIDGE", "VC_WSL_INTEROP", "VC_WSL_CMD",
                     "VC_PLUGIN_ROOT", "VC_LAUNCHER"):
            self.env.pop(name, None)
        self.env["VC_HOME"] = os.path.join(self.dir, "linux-home")

    def run_launcher(self, env, args=("日本語 arg",)):
        done = subprocess.run(["sh", LAUNCHER, self.target, *args], input=b"", capture_output=True, env=env,
                              timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        return json.loads(done.stdout.decode("utf-8"))

    def test_not_in_wsl_runs_the_linux_addon(self):
        out = self.run_launcher(self.env)
        self.assertEqual(out["argv"], ["日本語 arg"])
        self.assertEqual(out["env"]["VC_WSL_BRIDGE"], None)

    def test_wsl_without_the_interop_entry_falls_back(self):
        env = dict(self.env, WSL_DISTRO_NAME="Ubuntu", VC_WSL_INTEROP=os.path.join(self.dir, "missing"))
        out = self.run_launcher(env)
        self.assertEqual(out["argv"], ["日本語 arg"])
        self.assertEqual(out["env"]["VC_WSL_BRIDGE"], "off")

    def test_wsl_with_interop_disabled_falls_back(self):
        entry = os.path.join(self.dir, "WSLInterop")
        with open(entry, "w", encoding="utf-8") as handle:
            handle.write("disabled\ninterpreter /init\n")
        env = dict(self.env, WSL_DISTRO_NAME="Ubuntu", VC_WSL_INTEROP=entry)
        out = self.run_launcher(env)
        self.assertEqual(out["argv"], ["日本語 arg"])
        self.assertEqual(out["env"]["VC_WSL_BRIDGE"], "off")

    def test_no_cmd_exe_falls_back(self):
        entry = os.path.join(self.dir, "WSLInterop")
        with open(entry, "w", encoding="utf-8") as handle:
            handle.write("enabled\ninterpreter /init\n")
        env = dict(self.env, WSL_DISTRO_NAME="Ubuntu", VC_WSL_INTEROP=entry,
                   VC_WSL_CMD=os.path.join(self.dir, "no-cmd.exe"), PATH=os.pathsep.join(
                       [os.path.dirname(sys.executable), "/usr/bin", "/bin"]))
        out = self.run_launcher(env)
        self.assertEqual(out["argv"], ["日本語 arg"])
        self.assertEqual(out["env"]["VC_WSL_BRIDGE"], "off")


@unittest.skipUnless(POSIX, NO_POSIX)
class LauncherBridgeTest(unittest.TestCase):
    """A complete crossing with stand-ins for cmd.exe, wslpath and the Windows python.exe.

    The stand-in Windows python is a link to this test's Python, and the stand-in wslpath writes a `//` path,
    which is both something a real wslpath could return for a WSL path and a path POSIX opens as it is.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.target = write_script(os.path.join(self.dir, "cli.py"), ECHO_TARGET)
        self.fake_bin = os.path.join(self.dir, "bin")
        os.makedirs(self.fake_bin)
        self.cmd = write_script(os.path.join(self.fake_bin, "cmd.exe"), FAKE_CMD)
        self.wslpath = write_script(os.path.join(self.fake_bin, "wslpath"), FAKE_WSLPATH_LAUNCHER)
        self.home_linux = os.path.join(self.dir, "Windows Home 日本語")
        os.makedirs(os.path.join(self.home_linux, "python"))
        self.python_exe = os.path.join(self.home_linux, "python", "python.exe")
        os.symlink(sys.executable, self.python_exe)
        self.win_home = "C:\\Users\\someone\\Windows Home 日本語"
        self.entry = os.path.join(self.dir, "WSLInterop")
        with open(self.entry, "w", encoding="utf-8") as handle:
            handle.write("enabled\ninterpreter /init\n")
        self.cmd_log = os.path.join(self.dir, "cmd.log")
        self.env = dict(os.environ)
        for name in ("WSL_DISTRO_NAME", "WSLENV", "VC_WSL_BRIDGE", "VC_WSL_INTEROP", "VC_WSL_CMD",
                     "VC_WSL_CACHE_DIR", "VC_PLUGIN_ROOT", "VC_LAUNCHER", "VC_AGENT"):
            self.env.pop(name, None)
        self.env.update({
            "WSL_DISTRO_NAME": "Ubuntu", "WSLENV": "KEEP_ME/u:CLAUDE_CODE_SESSION_ID/p:VC_HOME/u",
            "VC_WSL_INTEROP": self.entry, "VC_WSL_CMD": self.cmd,
            "VC_WSL_CACHE_DIR": os.path.join(self.dir, "cache"),
            "VC_TEST_PROFILE": "C:\\Users\\someone", "VC_TEST_WINHOME": self.win_home,
            "VC_TEST_HOME_LINUX": self.home_linux, "VC_TEST_CMD_LOG": self.cmd_log,
            "PATH": os.pathsep.join([self.fake_bin, os.path.dirname(sys.executable), "/usr/bin", "/bin"]),
            "CLAUDE_PLUGIN_ROOT": "/home/u/.claude/plugins/voice-companion",
            "CLAUDE_CODE_SESSION_ID": "session-日本語",
            "VC_LAUNCHER": "/home/u/.claude/plugins/voice-companion/bin/vc",
            "VC_AGENT": "codex",
        })
        self.env.pop("VC_HOME", None)

    def run_launcher(self, args):
        done = subprocess.run(["sh", LAUNCHER, self.target, *args], input=b"", capture_output=True, env=self.env,
                              timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        return json.loads(done.stdout.decode("utf-8"))

    def test_bridge_crosses_with_paths_text_and_variables(self):
        out = self.run_launcher(["say", "/mnt/c/this is text 日本語", "--root", "/home/u/root dir"])
        self.assertEqual(out["argv"], ["say", "/mnt/c/this is text 日本語", "--root",
                                       "//home/u/root dir"])
        self.assertEqual(out["env"]["VC_HOME"], self.win_home)
        self.assertEqual(out["env"]["VC_WSL_BRIDGE"], "1")
        self.assertEqual(out["env"]["VC_WSL_DISTRO"], "Ubuntu")
        entries = out["env"]["WSLENV"].split(":")
        self.assertIn("KEEP_ME/u", entries)
        for entry in ("VC_HOME/w", "CLAUDE_CODE_SESSION_ID/w", "CLAUDE_PLUGIN_ROOT/wp", "VC_LAUNCHER/w",
                      "VC_AGENT/w", "VC_WSL_BRIDGE/w", "VC_WSL_DISTRO/w"):
            self.assertIn(entry, entries)
        self.assertNotIn("CLAUDE_CODE_SESSION_ID/p", entries)
        self.assertNotIn("VC_HOME/u", entries)
        with open(self.cmd_log, encoding="utf-8") as handle:
            cmds = handle.read().splitlines()
        self.assertEqual(len(cmds), 2)  # USERPROFILE and VC_HOME, once

    def test_bridge_translates_hook_json(self):
        event = {"hook_event_name": "UserPromptSubmit", "session_id": "s", "cwd": "/home/u/project 日本語",
                 "transcript_path": "/home/u/.claude/projects/p/s.jsonl", "prompt": "hi /home/u/x"}
        env = dict(self.env)
        # bin/vc-hook runs bin/vc-python with the hook script and the event on stdin; run vc-wsl.py through the
        # same launcher path by changing the target name in a temporary copy of the launcher's world.
        hook = os.path.join(self.dir, "start_hook.py")
        write_script(hook, ECHO_TARGET)
        # A target other than cli.py is a hook: the launcher reads no stdin itself, the translator does.
        done = subprocess.run(["sh", LAUNCHER, hook], input=json.dumps(event, ensure_ascii=False).encode("utf-8"),
                              capture_output=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        out = json.loads(done.stdout.decode("utf-8"))
        got = json.loads(base64.b64decode(out["stdin_b64"]).decode("utf-8"))
        self.assertEqual(got["cwd"], "//home/u/project 日本語")
        self.assertEqual(got["transcript_path"], "//home/u/.claude/projects/p/s.jsonl")
        self.assertEqual(got["prompt"], "hi /home/u/x")
        self.assertEqual(out["argv"], [])

    def test_the_cache_saves_the_cmd_calls_and_expires_with_its_dir(self):
        self.run_launcher(["state"])
        self.run_launcher(["state"])
        with open(self.cmd_log, encoding="utf-8") as handle:
            self.assertEqual(len(handle.read().splitlines()), 2)
        # A different Windows home with a different cache dir is learned again.
        other = os.path.join(self.dir, "other home")
        os.makedirs(os.path.join(other, "python"))
        os.symlink(sys.executable, os.path.join(other, "python", "python.exe"))
        env = dict(self.env, VC_TEST_WINHOME="C:\\Users\\someone\\other home", VC_TEST_HOME_LINUX=other,
                   VC_WSL_CACHE_DIR=os.path.join(self.dir, "cache2"))
        done = subprocess.run(["sh", LAUNCHER, self.target, "state"], input=b"", capture_output=True, env=env,
                              timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        self.assertEqual(json.loads(done.stdout.decode("utf-8"))["env"]["VC_HOME"], "C:\\Users\\someone\\other home")
        with open(self.cmd_log, encoding="utf-8") as handle:
            self.assertEqual(len(handle.read().splitlines()), 4)

    def test_without_python_in_the_windows_home_it_falls_back(self):
        shutil.rmtree(os.path.join(self.home_linux, "python"))
        self.env["VC_HOME"] = os.path.join(self.dir, "linux-home")
        out = self.run_launcher(["state"])
        self.assertEqual(out["argv"], ["state"])
        self.assertEqual(out["env"]["VC_WSL_BRIDGE"], "off")

    def test_harness_commands_stay_on_the_linux_side(self):
        for args in (["codex"], ["codex", "install"], ["--session", "s", "codex", "remove", "--codex-home", "/home/u/x"],
                     ["dsh"], ["dsh", "install", "--dsh-home", "/home/u/.dsh"], ["--session=s", "dsh", "remove"]):
            self.env["VC_HOME"] = os.path.join(self.dir, "linux-home")
            out = self.run_launcher(args)
            self.assertEqual(out["argv"], args)  # run by the Linux Python of the add-on, not the bridge
            self.assertEqual(out["env"]["VC_WSL_BRIDGE"], "off")
        for args in (["say", "codex", "install"], ["say", "dsh", "install"]):
            out = self.run_launcher(args)
            self.assertEqual(out["argv"], args)
            self.assertEqual(out["env"]["VC_WSL_BRIDGE"], "1")


if __name__ == "__main__":
    unittest.main()
