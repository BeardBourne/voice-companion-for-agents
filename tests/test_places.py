#!/usr/bin/env python3
"""Where a session runs (vc_agents/places.py): the finder, with made-up chains of parent programs and environments."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing: it names the
# checkout only to import the engine's copy.
REACHES = []
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]

from vc_agents import places  # noqa: E402

HARNESS = {"CLAUDE_PLUGIN_ROOT": "/plugins/voice-companion"}
CLAUDE_CLI = "/Users/someone/Library/Application Support/Claude/claude-code/2.1.0/claude.app/Contents/MacOS/claude"
CODE_HELPER = ("/Applications/Visual Studio Code.app/Contents/Frameworks/Code Helper (Plugin).app/Contents/MacOS/"
               "Code Helper (Plugin)")


class MacChainTest(unittest.TestCase):
    def place(self, *chain):
        return places.from_chain(["/usr/bin/python3", "/bin/sh"] + list(chain), mac=True)

    def test_the_nearest_application_names_the_place(self):
        self.assertEqual(self.place("/usr/local/bin/claude", "-zsh", "/usr/bin/login",
                                    "/System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal"),
                         "the terminal")
        self.assertEqual(self.place("/opt/homebrew/bin/codex", "/bin/zsh",
                                    "/Applications/iTerm.app/Contents/MacOS/iTerm2"), "the terminal")
        self.assertEqual(self.place("/Users/someone/.vscode/extensions/openai.chatgpt-1.0/bin/codex", CODE_HELPER),
                         "VS Code")
        self.assertEqual(self.place("/usr/local/bin/claude", "/bin/zsh",
                                    "/Applications/IntelliJ IDEA.app/Contents/MacOS/idea"), "IntelliJ IDEA")
        self.assertEqual(self.place("/usr/local/bin/claude", "/Applications/Zed.app/Contents/MacOS/zed"), "Zed")

    def test_the_agents_own_programs_are_passed_over_even_inside_an_application(self):
        # Claude Code's command line sits in a bundle of its own; the desktop app above it is the place.
        self.assertEqual(self.place(CLAUDE_CLI, "/Applications/Claude.app/Contents/MacOS/Claude"), "the Claude app")
        self.assertEqual(self.place("/Applications/ChatGPT.app/Contents/Resources/codex",
                                    "/Applications/ChatGPT.app/Contents/MacOS/ChatGPT"), "the Codex app")

    def test_any_other_application_is_called_by_its_own_name(self):
        self.assertEqual(self.place("/usr/local/bin/codex", "/Applications/Nova.app/Contents/MacOS/Nova"), "Nova")

    def test_a_multiplexer_or_a_remote_shell_tells_nothing(self):
        self.assertEqual(self.place("/usr/local/bin/claude", "/bin/zsh", "/opt/homebrew/bin/tmux"), "")
        self.assertEqual(self.place("/usr/local/bin/codex", "/bin/bash", "/usr/sbin/sshd"), "")
        self.assertEqual(self.place("/usr/local/bin/codex", "/usr/local/bin/some-daemon"), "")
        self.assertEqual(places.from_chain([], mac=True), "")


class LinuxChainTest(unittest.TestCase):
    def place(self, *chain):
        return places.from_chain(["python3", "sh"] + list(chain), mac=False)

    def test_the_first_program_past_the_shells_is_the_place(self):
        self.assertEqual(self.place("claude", "bash", "gnome-terminal-"), "the terminal")
        self.assertEqual(self.place("node", "codex", "zsh", "konsole"), "the terminal")
        self.assertEqual(self.place("codex", "code"), "VS Code")
        self.assertEqual(self.place("claude", "zsh", "cursor"), "cursor")
        self.assertEqual(self.place("python3.12", "codex", "fish", "wezterm-gui"), "the terminal")

    def test_a_multiplexer_or_a_remote_shell_tells_nothing(self):
        self.assertEqual(self.place("claude", "bash", "tmux: server"), "")
        self.assertEqual(self.place("codex", "bash", "sshd"), "")


class EnvironmentTest(unittest.TestCase):
    def test_hints_for_when_the_programs_tell_nothing(self):
        self.assertEqual(places.from_environment({"CLAUDE_CODE_ENTRYPOINT": "claude-desktop"}), "the Claude app")
        self.assertEqual(places.from_environment({"CLAUDE_CODE_ENTRYPOINT": "claude-vscode"}), "VS Code")
        self.assertEqual(places.from_environment({"CLAUDE_CODE_ENTRYPOINT": "cli"}), "")
        self.assertEqual(places.from_environment({"__CFBundleIdentifier": "com.apple.Terminal"}), "the terminal")
        self.assertEqual(places.from_environment({"__CFBundleIdentifier": "com.openai.chat"}), "the Codex app")
        self.assertEqual(places.from_environment({"__CFBundleIdentifier": "com.jetbrains.pycharm"}),
                         "a JetBrains editor")
        self.assertEqual(places.from_environment({"VSCODE_PID": "1234"}), "VS Code")
        self.assertEqual(places.from_environment({"TERMINAL_EMULATOR": "JetBrains-JediTerm"}), "a JetBrains editor")
        self.assertEqual(places.from_environment({"TERM_PROGRAM": "Apple_Terminal"}), "the terminal")
        self.assertEqual(places.from_environment({"TERM_PROGRAM": "tmux"}), "")
        self.assertEqual(places.from_environment({}), "")


class FindTest(unittest.TestCase):
    def test_only_a_hook_an_agent_ran_has_a_place(self):
        self.assertIsNone(places.find({"TERM_PROGRAM": "Apple_Terminal"}, parents=[]))
        self.assertEqual(places.find(dict(HARNESS, TERM_PROGRAM="Apple_Terminal"), parents=[]), "the terminal")
        self.assertEqual(places.find({"VC_AGENT": "codex", "__CFBundleIdentifier": "com.openai.chat"},
                                     parents=["/sbin/launchd"]), "the Codex app")

    def test_the_programs_come_before_the_environment(self):
        chain = ["/bin/sh", CLAUDE_CLI, "/Applications/Claude.app/Contents/MacOS/Claude"]
        if sys.platform == "darwin":
            self.assertEqual(places.find(dict(HARNESS, TERM_PROGRAM="vscode"), parents=chain), "the Claude app")
        self.assertEqual(places.find(dict(HARNESS, TERM_PROGRAM="vscode"), parents=[]), "VS Code")

    def test_vc_place_says_it_as_it_stands(self):
        self.assertEqual(places.find({"VC_PLACE": " Emacs "}), "Emacs")
        self.assertEqual(places.find(dict(HARNESS, VC_PLACE="")), "")

    def test_the_chain_of_this_process_is_program_names_and_never_fails(self):
        found = places.chain()
        self.assertIsInstance(found, list)
        self.assertTrue(all(isinstance(name, str) for name in found))


class NamedTest(unittest.TestCase):
    def test_the_place_follows_the_name(self):
        self.assertEqual(places.named("Fix login bug", "VS Code"), "Fix login bug in VS Code")
        self.assertEqual(places.named("Fix login bug", ""), "Fix login bug")
        self.assertEqual(places.named("", "the terminal"), "the terminal")


if __name__ == "__main__":
    unittest.main()
