#!/usr/bin/env python3
"""The plugin's manifests agree with each other and point at files that exist, and the engine stays a copy."""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

_WINDOWS_SKIP = "legacy manifest fixtures use POSIX shell hooks; tests.test_windows covers Windows manifests"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the whole checkout: it
# checks what the manifests and the launchers name.
REACHES = ["."]
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE]
import vc_agents  # noqa: E402


def load(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as handle:
        return json.load(handle)


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


def python_files(*folders):
    for folder in folders:
        for base, dirs, names in os.walk(os.path.join(ROOT, folder)):
            dirs[:] = [name for name in dirs if name != "__pycache__"]
            for name in sorted(names):
                if name.endswith(".py"):
                    yield os.path.relpath(os.path.join(base, name), ROOT)


def imports(source):
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
            found.update("%s.%s" % (node.module, alias.name) for alias in node.names)
    return found


class FenceTest(unittest.TestCase):
    """The engine is a copy, and nothing of the plugin may shadow it or reach into it."""

    def test_nothing_of_the_plugin_is_called_voice_companion(self):
        # The plugin's code has a name of its own, so it never shadows the engine's package.
        self.assertFalse(os.path.exists(os.path.join(ROOT, "voice_companion")))
        for name in os.listdir(os.path.join(ROOT, "vc_agents")):
            self.assertFalse(name.startswith("voice_companion"), name)
        self.assertTrue(os.path.isdir(os.path.join(ENGINE, "voice_companion")))
        import voice_companion
        self.assertEqual(os.path.dirname(os.path.dirname(os.path.abspath(voice_companion.__file__))), ENGINE)

    def test_the_engine_copy_does_not_know_the_plugin(self):
        for path in python_files("vendor"):
            source = read(path)
            self.assertNotIn("vc_agents", source, path)
            self.assertNotIn("claude_code", source, path)

    def test_the_plugin_reaches_the_rules_only_through_prepare(self):
        for path in python_files("vc_agents", "scripts", "tests"):
            if path.startswith("tests/"):
                continue  # a test may look at anything
            for imported in imports(read(path)):
                self.assertFalse(imported.endswith(".render") or imported == "voice_companion.render",
                                 "%s imports %s" % (path, imported))

    def test_the_engine_copy_is_what_its_record_says(self):
        done = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "release_engine.py"), "--check"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("vendor/ matches its record", done.stdout)


class ManifestTest(unittest.TestCase):
    def test_one_version_everywhere(self):
        plugin = load(".claude-plugin", "plugin.json")
        self.assertEqual(plugin["version"], vc_agents.__version__)
        self.assertIn("## " + plugin["version"], read("CHANGELOG.md"))
        # The marketplace entry must not carry a second version: the plugin's
        # own would win silently and the two could drift apart.
        entry = load(".claude-plugin", "marketplace.json")["plugins"][0]
        self.assertNotIn("version", entry)

    def test_marketplace_lists_this_plugin(self):
        plugin = load(".claude-plugin", "plugin.json")
        market = load(".claude-plugin", "marketplace.json")
        entry = market["plugins"][0]
        self.assertEqual(entry["name"], plugin["name"])
        self.assertEqual(entry["source"], "./")
        # The README's install line names the plugin and the repository.
        repository = plugin["repository"].split("github.com/", 1)[1]
        self.assertRegex(repository, r"^BeardBourne/[a-z-]+$")
        self.assertEqual(plugin["homepage"], plugin["repository"])
        line = "/plugin install %s --marketplace %s" % (plugin["name"], repository)
        readme = read("README.md")
        self.assertIn(line, readme)
        self.assertIn("/plugin marketplace add %s\n" % repository, readme)
        self.assertIn("/plugin install %s@%s" % (plugin["name"], market["name"]), readme)
        # The demo names the same line.
        self.assertIn("plugin.json", read("scripts", "dev", "make_demo.py"))

    def test_hooks_call_launchers_that_exist(self):
        hooks = load("hooks", "hooks.json")["hooks"]
        self.assertEqual(
            sorted(hooks),
            ["Elicitation", "Notification", "PermissionRequest", "PostToolUse", "PostToolUseFailure", "PreCompact",
             "PreToolUse", "SessionEnd", "SessionStart", "Stop", "StopFailure", "SubagentStart", "SubagentStop",
             "TaskCompleted",
             "UserPromptSubmit"],
        )
        for event, entries in hooks.items():
            for entry in entries:
                for hook in entry["hooks"]:
                    match = re.fullmatch(r'sh "\$\{CLAUDE_PLUGIN_ROOT\}/bin/vc-hook" (\w+)', hook["command"])
                    self.assertTrue(match, hook["command"])
                    module = os.path.join(ROOT, "vc_agents", "claude_code", match.group(1) + "_hook.py")
                    self.assertTrue(os.path.exists(module), module)
                    self.assertLessEqual(hook["timeout"], 10, event)
                    # The steps run in the background, so that no tool waits for them; the other hooks
                    # decide or show something, which a hook in the background cannot.
                    self.assertEqual(hook.get("async", False), match.group(1) == "step", (event, hook))

    def test_the_steps_hook_takes_the_events_it_reads(self):
        from vc_agents.claude_code import step_hook
        hooks = load("hooks", "hooks.json")["hooks"]
        stepped = sorted(event for event, entries in hooks.items()
                         if any(hook["command"].endswith(" step") for entry in entries for hook in entry["hooks"]))
        self.assertEqual(stepped, sorted(step_hook.EVENTS))
        for launcher in ("vc", "vc-hook", "vc-python"):
            self.assertTrue(os.access(os.path.join(ROOT, "bin", launcher), os.X_OK), launcher)

    def test_what_waits_for_the_user_is_said_by_one_hook_for_each_wait(self):
        # A permission and a form are said when Claude Code is about to ask, for every tool; the notification
        # of a permission stays only for what no request covers, and a form or an address has none.
        hooks = load("hooks", "hooks.json")["hooks"]
        for event in ("PermissionRequest", "Elicitation"):
            self.assertEqual([entry.get("matcher") for entry in hooks[event]], [None], event)
        self.assertEqual([entry.get("matcher") for entry in hooks["Notification"]], ["permission_prompt"])
        for event in ("PermissionRequest", "Elicitation"):
            commands = [hook["command"] for entry in hooks[event] for hook in entry["hooks"]]
            self.assertEqual(commands, ['sh "${CLAUDE_PLUGIN_ROOT}/bin/vc-hook" prompt'], event)
            self.assertLessEqual(hooks[event][0]["hooks"][0]["timeout"], 5, event)
        # The notification goes to the session hook, which hands it to the prompt hook: a session that was open
        # before an update keeps the registration it started with, and still names the session hook.
        commands = [hook["command"] for entry in hooks["Notification"] for hook in entry["hooks"]]
        self.assertEqual(commands, ['sh "${CLAUDE_PLUGIN_ROOT}/bin/vc-hook" session'])

    def test_the_speak_server_is_the_pinned_engines_vc_mcp(self):
        # Declared in the manifest, not in a .mcp.json at the root, which Claude Code would also offer as a server
        # of this repository's own project to anyone who works on it. Its test is in test_brief.py.
        self.assertFalse(os.path.exists(os.path.join(ROOT, ".mcp.json")))
        servers = load(".claude-plugin", "plugin.json")["mcpServers"]
        self.assertEqual(servers, {"voice-companion": {"command": "sh",
                                                       "args": ["${CLAUDE_PLUGIN_ROOT}/vendor/bin/vc", "mcp"]}})
        self.assertTrue(os.access(os.path.join(ROOT, "vendor", "bin", "vc"), os.X_OK))

    def test_a_hook_that_is_gone_is_silence(self):
        # A session keeps the hooks it loaded at its start, so after an update it may name one that was renamed.
        done = subprocess.run(["sh", os.path.join(ROOT, "bin", "vc-hook"), "format"], capture_output=True, text=True,
                              input=json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "hello"}),
                              timeout=10)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def copy_hook_entry(self, tmp, tools, hook_code="", name="start"):
        """A copy of bin/vc-hook, the launchers behind it and the script for a Mac without Python, with a stand-in
        for xcode-select that says whether the Command Line Tools are there; and a hook module of that name."""
        xcode_select = os.path.join(tmp, "xcode-select")
        with open(xcode_select, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nexit %d\n" % (0 if tools else 2))
        os.chmod(xcode_select, 0o755)
        root = os.path.join(tmp, "plugin")
        for part in (("bin", "vc-hook"), ("bin", "vc-python"), ("vendor", "bin", "vc-python"),
                     ("vc_agents", "claude_code", "no_python.sh")):
            os.makedirs(os.path.join(root, *part[:-1]), exist_ok=True)
            with open(os.path.join(root, *part), "w", encoding="utf-8") as handle:
                handle.write(read(*part).replace("/usr/bin/xcode-select", xcode_select))
        with open(os.path.join(root, "vc_agents", "claude_code", name + "_hook.py"), "w", encoding="utf-8") as handle:
            handle.write(hook_code)
        return os.path.join(root, "bin", "vc-hook")

    def run_hook_copy(self, tmp, tools, hook_code="", name="start", event="SessionStart"):
        """Run that copy with no other python3 on the PATH."""
        entry = self.copy_hook_entry(tmp, tools, hook_code, name)
        return subprocess.run(["sh", entry, name], capture_output=True, text=True,
                              input=json.dumps({"hook_event_name": event, "session_id": "s1"}), timeout=20,
                              env={"PATH": "/usr/bin:/bin", "HOME": tmp, "VC_HOME": os.path.join(tmp, "home")})

    @unittest.skipUnless(sys.platform == "darwin", "simulates a Mac before the Command Line Tools")
    def test_without_python_the_session_is_told_once(self):
        # Before the Command Line Tools, macOS has no Python 3; what the launcher says then, a hook's user never sees.
        with tempfile.TemporaryDirectory() as tmp:
            first = self.run_hook_copy(tmp, tools=False)
            self.assertEqual((first.returncode, first.stderr), (0, ""))
            self.assertIn("xcode-select --install", json.loads(first.stdout)["systemMessage"])
            again = self.run_hook_copy(tmp, tools=False, name="confirm", event="UserPromptSubmit")
            self.assertEqual((again.returncode, again.stdout, again.stderr), (0, "", ""))

    @unittest.skipUnless(sys.platform == "darwin", "simulates a Mac before the Command Line Tools")
    def test_without_python_a_session_that_ends_leaves_the_line_to_one_that_shows_it(self):
        # Nobody sees what the hook of a session's end prints: it must not use up the one time the line is shown.
        with tempfile.TemporaryDirectory() as tmp:
            for name, event in (("session", "SessionEnd"), ("step", "PostToolUse"), ("reply", "Stop")):
                done = self.run_hook_copy(tmp, tools=False, name=name, event=event)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), name)
            self.assertFalse(os.path.exists(os.path.join(tmp, "home", "no-python-said")))
            first = self.run_hook_copy(tmp, tools=False)
            self.assertIn("xcode-select --install", json.loads(first.stdout)["systemMessage"])

    def test_the_hook_is_one_process_so_that_its_timeout_ends_python_too(self):
        # Claude Code ends a hook that runs too long. With a shell waiting in between, Python would go on acting
        # after its answer was thrown away; each launcher hands its own process on instead.
        with tempfile.TemporaryDirectory() as tmp:
            entry = self.copy_hook_entry(tmp, tools=True)
            python = os.path.join(tmp, "home", "venv", "bin", "python3")  # the private environment comes first
            os.makedirs(os.path.dirname(python))
            with open(python, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\ncat >/dev/null\necho $$\n")
            os.chmod(python, 0o755)
            hook = subprocess.Popen(["sh", entry, "start"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True,
                                    env={"PATH": "/usr/bin:/bin", "HOME": tmp, "VC_HOME": os.path.join(tmp, "home")})
            out, err = hook.communicate("{}", timeout=20)
            self.assertEqual((hook.returncode, err), (0, ""))
            self.assertEqual(int(out), hook.pid)

    def test_a_hook_that_runs_answers_as_it_did(self):
        if not os.access("/usr/bin/python3", os.X_OK):
            self.skipTest("no /usr/bin/python3 on this machine")
        with tempfile.TemporaryDirectory() as tmp:
            done = self.run_hook_copy(tmp, tools=True, hook_code="import sys\nprint(sys.stdin.read())\nsys.exit(3)\n")
            self.assertEqual(done.returncode, 3)
            self.assertEqual(json.loads(done.stdout)["session_id"], "s1")
            self.assertFalse(os.path.exists(os.path.join(tmp, "home", "no-python-said")))

    @unittest.skipUnless(sys.platform == "darwin", "simulates a Mac before the Command Line Tools")
    def test_vc_without_python_still_says_so_in_a_terminal(self):
        # Only the hook entry names the script for a Mac without Python: `vc` keeps the launcher's line and 127.
        with tempfile.TemporaryDirectory() as tmp:
            entry = self.copy_hook_entry(tmp, tools=False)
            root = os.path.dirname(os.path.dirname(entry))
            with open(os.path.join(root, "bin", "vc"), "w", encoding="utf-8") as handle:
                handle.write(read("bin", "vc"))
            done = subprocess.run(["sh", os.path.join(root, "bin", "vc"), "help"], capture_output=True, text=True,
                                  timeout=20, env={"PATH": "/usr/bin:/bin", "HOME": tmp,
                                                   "VC_HOME": os.path.join(tmp, "home")})
            self.assertEqual((done.returncode, done.stdout), (127, ""))
            self.assertIn("xcode-select --install", done.stderr)
            self.assertFalse(os.path.exists(os.path.join(tmp, "home", "no-python-said")))

    def test_skill_and_help_name_the_same_commands(self):
        skill = read("skills", "vc", "SKILL.md")
        self.assertTrue(skill.startswith("---\nname: vc\n"))
        hint = re.search(r"^argument-hint: (.+)$", skill, re.M).group(1)
        from vc_agents import cli
        listed = set()  # the words typed in the first column of the help: "play | pause | stop" is three
        for line in cli.help_text().splitlines():
            if line.startswith("vc "):
                typed = re.sub(r"\[[^\]]*\]", "", line[3:29])  # what is in brackets is an argument: [on | off]
                listed.update(part.split()[0] for part in typed.split("|") if part.strip())
        # The help lists every command there is, and the skill's hint names each of them.
        self.assertEqual(listed, set(cli.engine.command_names(cli.PROFILE)))
        for command in listed:
            self.assertIn(command, re.findall(r"[a-z]+", hint), command)
        # The ladder and the switches reach the help through the plugin's commands, and the skill lists them all.
        for command in ("more", "less", "brief", "confirm", "hear", "stay", "follow", "on", "off", "play", "pause", "stop",
                        "previous", "next", "voice", "speed", "say", "test", "setup", "doctor", "help"):
            self.assertIn(command, hint, command)
        # What is gone is named nowhere as a command.
        readme = read("README.md")
        for gone in ("read", "ping", "status", "sessions", "move", "history", "replay", "back", "forward", "resume",
                     "interrupt", "voices", "toggle"):
            self.assertNotIn(gone, re.findall(r"[a-z]+", hint), gone)
            self.assertNotIn("`vc %s`" % gone, skill, gone)
            self.assertNotIn("/vc %s" % gone, readme, gone)

    def test_every_setting_is_documented(self):
        from voice_companion import cli as engine_cli
        from voice_companion import state
        from vc_agents import settings
        readme = read("README.md")
        settings.register()
        for key in list(engine_cli.BOOL_SETTINGS) + list(settings.SETTINGS) + ["voice", "rate"]:
            self.assertIn(key, state.DEFAULT_CONFIG if key in state.DEFAULT_CONFIG else state.EXTRA_SETTINGS, key)
            self.assertIn("| `%s` |" % key.replace("_", "-"), readme, key)
        self.assertEqual(sorted(state.EXTRA_SETTINGS), sorted(settings.SETTINGS))
        # A setting the engine defines itself is not defined a second time.
        self.assertFalse(set(settings.SETTINGS) & (set(state.DEFAULT_CONFIG) | set(state.BOOL_KEYS)))

    def test_the_readme_says_what_vc_off_does_and_no_more(self):
        # Only the hooks read VC_OFF (claude_code/context.py): `vc say`, `vc test` and the speak tool still speak.
        sentence = re.search(r"`VC_OFF=1`[^.]*\.", read("README.md")).group(0)
        self.assertIn("hooks", sentence)
        self.assertNotIn("anything", sentence)
        # And so does the module that reads it.
        from vc_agents.claude_code import context
        sentence = re.search(r"`VC_OFF=1`[^.]*\.", " ".join(context.__doc__.split())).group(0)
        self.assertIn("hooks", sentence)
        self.assertNotIn("anything", sentence)

    def test_the_readme_names_what_is_kept_of_a_turn_in_the_state_folder(self):
        # Brief holds the reply on disk until its spoken version comes, and the question a turn ends on waits there.
        readme = read("README.md")
        privacy = readme[readme.index("## Privacy"):readme.index("## Troubleshooting")]
        self.assertNotIn("Replies are not stored", privacy)
        self.assertIn("a question that waits to", privacy)
        self.assertIn("with Brief on, a reply until its spoken version comes", privacy)

    def test_license_is_named(self):
        self.assertEqual(load(".claude-plugin", "plugin.json")["license"], "MIT")
        self.assertIn("MIT License", read("LICENSE"))
        self.assertIn("MIT License", read("vendor", "LICENSE"))

    def test_the_readme_links_the_other_repository(self):
        self.assertIn("https://github.com/BeardBourne/voice-companion-engine", read("README.md"))


if __name__ == "__main__":
    unittest.main()


# The legacy fixtures above are POSIX-only; on Windows every test in this module is reported as
# skipped with its reason, rather than failing at import. Windows-specific coverage lives in
# test_windows.py and the engine's Windows suites.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
