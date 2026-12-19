#!/usr/bin/env python3
"""scripts/dev/install_local.sh says the snapshot is live only when Claude Code reads the plugin from it.

Each run has a home, a state folder and a snapshot folder of its own, and a stand-in `claude` that writes down
what it is asked and answers from files: the real one is not on the PATH, so nothing of this Mac's Claude Code
is read or changed.
"""
import json
import os
import subprocess
import tempfile
import unittest

_WINDOWS_SKIP = "install_local.sh is a POSIX shell installer"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the whole checkout, which
# the script it runs installs.
REACHES = ["."]
SCRIPT = os.path.join(ROOT, "scripts", "dev", "install_local.sh")


def _a_checkout():
    """True when this copy of the plugin is a git checkout of its own, whose HEAD the script can export."""
    try:
        done = subprocess.run(["git", "-C", ROOT, "rev-parse", "--verify", "-q", "--show-toplevel", "HEAD"],
                              capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    lines = done.stdout.splitlines()
    return done.returncode == 0 and bool(lines) and os.path.realpath(lines[0]) == os.path.realpath(ROOT)


CHECKOUT = _a_checkout()
NOT_A_CHECKOUT = "this copy is not a git checkout, so the script has no HEAD to export"
CLAUDE = """#!/bin/sh
printf '%s\\n' "$*" >> "$CLAUDE_LOG"
case "$*" in
    "plugin marketplace list") cat "$CLAUDE_MARKETPLACES" 2>/dev/null ;;
    "plugin list") cat "$CLAUDE_PLUGINS" 2>/dev/null ;;
esac
exit 0
"""
NAME = "voice-companion"


class InstallLocalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        stand_ins = os.path.join(self.dir, "bin")
        os.makedirs(stand_ins)
        with open(os.path.join(stand_ins, "claude"), "w", encoding="utf-8") as handle:
            handle.write(CLAUDE)
        os.chmod(os.path.join(stand_ins, "claude"), 0o755)
        self.home = os.path.join(self.dir, "user")
        self.live = os.path.join(self.dir, "state", "live-plugin")
        self.log = os.path.join(self.dir, "claude.log")
        self.env = {
            "PATH": os.pathsep.join([stand_ins, "/usr/bin", "/bin", "/usr/sbin", "/sbin"]),
            "HOME": self.home, "VC_HOME": os.path.join(self.dir, "state"), "VC_LIVE_DIR": self.live,
            "VC_MEDIA": "0", "VC_IDLE_EXIT": "60", "CLAUDE_LOG": self.log,
            "CLAUDE_MARKETPLACES": os.path.join(self.dir, "marketplaces.txt"),
            "CLAUDE_PLUGINS": os.path.join(self.dir, "plugins.txt"),
        }

    def install(self, source=None, installed=True):
        """Run the script with Claude Code's record saying where the marketplace of this name reads from, and with
        the plugin installed from it or not."""
        if source is not None:
            record = os.path.join(self.home, ".claude", "plugins", "known_marketplaces.json")
            os.makedirs(os.path.dirname(record))
            with open(record, "w", encoding="utf-8") as handle:
                json.dump({NAME: {"source": source, "installLocation": "somewhere"}}, handle)
            listed = [("marketplaces.txt", NAME)] + ([("plugins.txt", "%s@%s" % (NAME, NAME))] if installed else [])
            for name, line in listed:
                with open(os.path.join(self.dir, name), "w", encoding="utf-8") as handle:
                    handle.write(line + "\n")
        return subprocess.run(["/bin/sh", SCRIPT], capture_output=True, text=True, env=self.env, timeout=120)

    def asked(self):
        try:
            with open(self.log, encoding="utf-8") as handle:
                return handle.read().splitlines()
        except OSError:
            return []

    @unittest.skipUnless(CHECKOUT, NOT_A_CHECKOUT)
    def test_a_marketplace_of_that_name_from_github_keeps_the_snapshot_from_being_called_live(self):
        done = self.install({"source": "github", "repo": "BeardBourne/voice-companion-for-agents"})
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertNotIn("is live", done.stdout)
        self.assertIn("reads voice-companion from github BeardBourne/voice-companion-for-agents", done.stderr)
        self.assertIn("install_local.sh --remove", done.stderr)
        self.assertNotIn("plugin marketplace add " + self.live, self.asked())

    @unittest.skipUnless(CHECKOUT, NOT_A_CHECKOUT)
    def test_nothing_is_installed_from_a_marketplace_of_that_name_elsewhere(self):
        done = self.install({"source": "github", "repo": "BeardBourne/voice-companion-for-agents"}, installed=False)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual([line for line in self.asked() if line.startswith("plugin install")], [])

    @unittest.skipUnless(CHECKOUT, NOT_A_CHECKOUT)
    def test_a_marketplace_of_that_name_in_another_folder_is_not_the_snapshot_either(self):
        done = self.install({"source": "directory", "path": os.path.join(self.dir, "elsewhere")})
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("elsewhere, not from " + self.live, done.stderr)

    @unittest.skipUnless(CHECKOUT, NOT_A_CHECKOUT)
    def test_the_snapshot_folder_is_live(self):
        done = self.install({"source": "directory", "path": self.live})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("is live from " + self.live, done.stdout)
        self.assertTrue(os.path.isfile(os.path.join(self.live, ".claude-plugin", "plugin.json")))

    def test_a_failed_export_leaves_the_snapshot_as_it_was(self):
        # In a pipe into tar, git's failure was lost, and the empty export was synced over the snapshot that sessions
        # read from, which the script then called live. A stand-in git fails as it does outside a checkout.
        git = os.path.join(self.dir, "bin", "git")
        with open(git, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\necho 'fatal: not a git repository' >&2\nexit 128\n")
        os.chmod(git, 0o755)
        kept = os.path.join(self.live, ".claude-plugin", "plugin.json")
        os.makedirs(os.path.dirname(kept))
        with open(kept, "w", encoding="utf-8") as handle:
            handle.write("{}\n")
        done = self.install({"source": "directory", "path": self.live})
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertNotIn("is live", done.stdout)
        self.assertIn("The snapshot is left as it was.", done.stderr)
        self.assertTrue(os.path.isfile(kept))
        self.assertEqual(self.asked(), [])  # nothing was added to Claude Code or installed

    @unittest.skipUnless(CHECKOUT, NOT_A_CHECKOUT)
    def test_a_first_install_adds_the_snapshot_and_installs_from_it(self):
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("is live from " + self.live, done.stdout)
        self.assertIn("plugin marketplace add " + self.live, self.asked())
        self.assertIn("plugin install %s@%s" % (NAME, NAME), self.asked())


if __name__ == "__main__":
    unittest.main()


# The legacy fixtures above are POSIX-only; on Windows every test in this module is reported as
# skipped with its reason, rather than failing at import. Windows-specific coverage lives in
# test_windows.py and the engine's Windows suites.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
