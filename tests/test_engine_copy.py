#!/usr/bin/env python3
"""The pinned copy of the engine: written by one script, checked by the same script.

The script is run in a private copy of this plugin's layout, against a private
engine repository made on the spot, so no test touches vendor/ or the real engine.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

_WINDOWS_SKIP = "legacy release assertions inspect POSIX executable bits"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the engine's copy, which it
# checks file by file, and the script that makes it.
REACHES = ["vendor", "bin", "scripts/release_engine.py"]
SCRIPT = os.path.join(ROOT, "scripts", "release_engine.py")
GIT_ENV = {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
           "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def run(*argv, cwd=None):
    return subprocess.run([sys.executable, "-B", *argv], capture_output=True, text=True, cwd=cwd, timeout=120)


def git(folder, *args):
    env = dict(os.environ, **GIT_ENV)
    done = subprocess.run(["git", "-C", folder] + list(args), capture_output=True, text=True, env=env, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, mode)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.plugin = os.path.join(self.dir, "plugin")
        os.makedirs(os.path.join(self.plugin, "scripts"))
        shutil.copy(SCRIPT, os.path.join(self.plugin, "scripts", "release_engine.py"))
        self.script = os.path.join(self.plugin, "scripts", "release_engine.py")
        self.vendor = os.path.join(self.plugin, "vendor")

    def engine_repo(self, version="1.2.3", protocol=7):
        engine = os.path.join(self.dir, "engine")
        os.makedirs(engine, exist_ok=True)
        git(engine, "init", "-q", "-b", "main")
        write(os.path.join(engine, "voice_companion", "__init__.py"), '"""x"""\n\n__version__ = "%s"\n' % version)
        write(os.path.join(engine, "voice_companion", "protocol.py"), "CONTROL = %d\nENGINE_SERVER = 1\n" % protocol)
        write(os.path.join(engine, "voice_companion", "engines", "kokoro.py"), "x = 1\n")
        write(os.path.join(engine, "bin", "vc"), "#!/bin/sh\n", 0o755)
        write(os.path.join(engine, "bin", "vc-python"), "#!/bin/sh\n", 0o755)
        write(os.path.join(engine, "native", "App.app", "Contents", "Info.plist"), "<plist/>\n")
        write(os.path.join(engine, "LICENSE"), "MIT License\n")
        write(os.path.join(engine, "tests", "test_x.py"), "not copied\n")
        git(engine, "add", "-A")
        git(engine, "commit", "-q", "-m", "first")
        return engine

    def release(self, engine):
        return run(self.script, engine)

    def check(self, *more):
        return run(self.script, "--check", *more)

    def record(self):
        with open(os.path.join(self.vendor, "ENGINE.json"), encoding="utf-8") as handle:
            return json.load(handle)


class ReleaseTest(Case):
    def test_it_copies_what_is_committed_and_writes_the_record(self):
        engine = self.engine_repo()
        write(os.path.join(engine, "voice_companion", "uncommitted.py"), "never = 1\n")
        done = self.release(engine)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Pinned the engine 1.2.3", done.stdout)
        self.assertIn("uncommitted changes", done.stdout)
        record = self.record()
        self.assertEqual(record["commit"], git(engine, "rev-parse", "HEAD"))
        self.assertEqual((record["engine"], record["version"], record["protocol"]), ("voice-companion-engine", "1.2.3", 7))
        self.assertEqual(record["files"], 7)
        self.assertRegex(record["sha256"], r"^[0-9a-f]{64}$")
        for name in ("voice_companion/__init__.py", "voice_companion/engines/kokoro.py", "bin/vc", "bin/vc-python",
                     "native/App.app/Contents/Info.plist", "LICENSE", "ENGINE.json"):
            self.assertTrue(os.path.exists(os.path.join(self.vendor, name)), name)
        self.assertFalse(os.path.exists(os.path.join(self.vendor, "tests")))
        self.assertFalse(os.path.exists(os.path.join(self.vendor, "voice_companion", "uncommitted.py")))
        if os.name == "nt":
            # Windows has no executable bit in the file system: git's record of it is in the record.
            self.assertIn("bin/vc", record["executables"])
            self.assertIn("bin/vc-python", record["executables"])
            self.assertNotIn("LICENSE", record["executables"])
        else:
            self.assertTrue(os.access(os.path.join(self.vendor, "bin", "vc"), os.X_OK))
            self.assertFalse(os.access(os.path.join(self.vendor, "LICENSE"), os.X_OK))

    def test_a_second_release_replaces_the_copy_wholesale(self):
        engine = self.engine_repo()
        self.assertEqual(self.release(engine).returncode, 0)
        write(os.path.join(self.vendor, "stray.py"), "left behind\n")
        write(os.path.join(engine, "voice_companion", "__init__.py"), '"""x"""\n\n__version__ = "1.3.0"\n')
        git(engine, "commit", "-q", "-a", "-m", "second")
        self.assertEqual(self.release(engine).returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.vendor, "stray.py")))
        self.assertEqual(self.record()["version"], "1.3.0")
        self.assertEqual(self.check().returncode, 0)

    def test_an_engine_without_its_parts_or_numbers_is_refused(self):
        engine = self.engine_repo()
        git(engine, "rm", "-q", "-r", "native")
        git(engine, "commit", "-q", "-m", "no app")
        done = self.release(engine)
        self.assertEqual(done.returncode, 1)
        self.assertIn("native", done.stderr)
        self.assertFalse(os.path.exists(self.vendor), "nothing was replaced")
        elsewhere = os.path.join(self.dir, "not-a-repo")
        os.makedirs(elsewhere)
        self.assertEqual(self.release(elsewhere).returncode, 1)

    def test_it_asks_for_a_checkout_unless_it_is_only_checking(self):
        done = run(self.script)
        self.assertEqual(done.returncode, 2)
        self.assertIn("--check", done.stderr)


class CheckTest(Case):
    def setUp(self):
        super().setUp()
        self.engine = self.engine_repo()
        self.assertEqual(self.release(self.engine).returncode, 0)

    def test_an_untouched_copy_passes_alone_and_against_its_checkout(self):
        done = self.check()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("vendor/ matches its record: engine 1.2.3 at", done.stdout)
        done = self.check(self.engine)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("holds exactly these files", done.stdout)
        self.assertIn("0 commits further on", done.stdout)
        write(os.path.join(self.engine, "voice_companion", "newer.py"), "later = 1\n")
        git(self.engine, "add", "-A")
        git(self.engine, "commit", "-q", "-m", "moved on")
        done = self.check(self.engine)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("1 commits further on", done.stdout)

    def test_every_kind_of_edit_is_found(self):
        init = os.path.join(self.vendor, "voice_companion", "__init__.py")
        with open(init, encoding="utf-8") as handle:
            original = handle.read()
        edits = {
            "a changed byte": lambda: write(init, original + "# edited\n"),
            "a new file": lambda: write(os.path.join(self.vendor, "voice_companion", "extra.py"), "x = 1\n"),
            "a removed file": lambda: os.unlink(os.path.join(self.vendor, "LICENSE")),
            "a renamed file": lambda: os.rename(os.path.join(self.vendor, "voice_companion", "engines", "kokoro.py"),
                                                os.path.join(self.vendor, "voice_companion", "engines", "kokoro2.py")),
        }
        if os.name != "nt":  # Windows has no executable bit to change
            edits["a launcher that cannot run"] = lambda: os.chmod(os.path.join(self.vendor, "bin", "vc"), 0o644)
            edits["a file that can"] = lambda: os.chmod(os.path.join(self.vendor, "LICENSE"), 0o755)
        for what, edit in edits.items():
            self.restore()
            edit()
            done = self.check()
            self.assertEqual(done.returncode, 1, what)
            self.assertIn("vendor/ is not what vendor/ENGINE.json says", done.stderr, what)
            self.assertIn("Do not edit the copy", done.stderr, what)

    def restore(self):
        """Put the copy back as the script wrote it."""
        self.assertEqual(self.release(self.engine).returncode, 0)

    def test_what_python_leaves_behind_does_not_count(self):
        write(os.path.join(self.vendor, "voice_companion", "__pycache__", "x.cpython-39.pyc"), "bytes")
        write(os.path.join(self.vendor, "voice_companion", "y.pyc"), "bytes")
        write(os.path.join(self.vendor, ".DS_Store"), "finder")
        self.assertEqual(self.check().returncode, 0)

    def test_a_record_that_does_not_fit_its_copy_is_refused(self):
        record = self.record()
        for key, value in (("version", "9.9.9"), ("protocol", 8), ("commit", "abc"), ("files", 1)):
            with open(os.path.join(self.vendor, "ENGINE.json"), "w", encoding="utf-8") as handle:
                json.dump(dict(record, **{key: value}), handle)
            done = self.check()
            self.assertEqual(done.returncode, 1, key)
        os.unlink(os.path.join(self.vendor, "ENGINE.json"))
        done = self.check()
        self.assertEqual(done.returncode, 1)
        self.assertIn("cannot be read", done.stderr)

    def test_a_checkout_that_does_not_hold_the_commit_is_refused(self):
        other = os.path.join(self.dir, "other")
        os.makedirs(other)
        git(other, "init", "-q", "-b", "main")
        write(os.path.join(other, "f"), "x")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "unrelated")
        done = self.check(other)
        self.assertEqual(done.returncode, 1)
        self.assertIn("release_engine:", done.stderr)


class PinnedCopyTest(unittest.TestCase):
    """The copy in this repository is the engine at a commit, and says so."""

    def test_the_record_names_a_commit_a_version_and_a_protocol_the_engine_agrees_with(self):
        with open(os.path.join(ROOT, "vendor", "ENGINE.json"), encoding="utf-8") as handle:
            record = json.load(handle)
        self.assertEqual(record["engine"], "voice-companion-engine")
        self.assertRegex(record["commit"], r"^[0-9a-f]{40}$")
        self.assertRegex(record["sha256"], r"^[0-9a-f]{64}$")
        sys.path.insert(0, os.path.join(ROOT, "vendor"))
        from voice_companion import protocol
        import voice_companion
        self.assertEqual(record["version"], voice_companion.__version__)
        self.assertEqual(record["protocol"], protocol.CONTROL)


if __name__ == "__main__":
    unittest.main()


# The legacy fixtures above are POSIX-only; on Windows every test in this module is reported as
# skipped with its reason, rather than failing at import. Windows-specific coverage lives in
# test_windows.py and the engine's Windows suites.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
