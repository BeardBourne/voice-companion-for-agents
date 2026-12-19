#!/usr/bin/env python3
"""Where a session runs: the program the user sees it in, said in the session's name.

A ping says which session replied, and a session's name says where to go to answer it: "Fix login bug in VS
Code replied: ...", "Demo app, Codex in the terminal waits for you." The place is found once a session, by the
hook that sees the session start or its first prompt, and kept in the session's record (`place`, a field of the
plugin's own that the engine passes over); every other hook reads it there, and `named` puts it after the name.
It is the same for both agents: Claude Code and Codex run their hooks from a terminal, an editor or their own
desktop app.

It is found in a general way, not from a list of places:

  * The programs that started the hook, walked up from its parent. The agent's own program (`claude`, `codex`,
    a Node or Python that runs it) and the shells between are passed over; the first other program is the place.
    On macOS that is the nearest program that belongs to an application, called by the application's name
    ("Visual Studio Code", "Cursor", "Zed", "IntelliJ IDEA", "Claude", or "ChatGPT", which runs the Codex desktop
    app); a program that belongs to none is passed over too. On Linux it is the process name ("gnome-terminal-",
    "code", "konsole"). A multiplexer or a remote shell ends the walk with nothing: a tmux server or an SSH login
    tells nothing of where the user looks.
  * Where the walk finds nothing, as for a hook Codex runs from its background server, the environment helps:
    the agent's own word for where it runs (Claude Code's `CLAUDE_CODE_ENTRYPOINT`), the application macOS
    started the processes from (`__CFBundleIdentifier`), and the editor or terminal variables (`VSCODE_*`,
    `TERMINAL_EMULATOR`, `TERM_PROGRAM`).

FRIENDLY gives the common ones the words a person says: every terminal is "the terminal", Visual Studio Code is
"VS Code", the Claude desktop app is "the Claude app", ChatGPT and Codex are "the Codex app". Any other program is
called by its own name. Where nothing can be told the place is left out, and the name is what it was.

Only program names are read: the name of each parent's program file, and on macOS the name of the application
that file sits in. Never a program's arguments, and nothing of a path is kept.

The place is looked up only for a hook that an agent ran: Claude Code and Codex name the plugin's folder in
CLAUDE_PLUGIN_ROOT, and the launcher of Codex's hooks file sets VC_AGENT. A hook run by hand, as the tests run
them, has no place, so its names stay as they were. VC_PLACE, when it is set, is the place as it stands: empty
for none.
"""
import os
import re
import subprocess
import sys

# Programs that run the agent or stand between it and the place: passed over in the walk. Matched on the program
# file's name exactly, so that "Claude" (the desktop app) is a place and "claude" (the command line) is not.
PASS_THROUGH = frozenset((
    "sh", "bash", "zsh", "fish", "dash", "ksh", "mksh", "tcsh", "csh", "nu", "xonsh", "elvish", "pwsh",
    "powershell", "cmd",
    "login", "sudo", "su", "doas", "env", "nohup", "timeout", "script", "caffeinate", "stdbuf", "time", "nice",
    "python", "python3", "node", "bun", "deno", "npm", "npx", "pnpm", "yarn", "uv", "uvx", "pipx", "java",
    "claude", "codex", "codex-code-mode-host", "vc-hook", "vc-python", "direnv", "mise", "asdf", "rtx",
))
_INTERPRETER = re.compile(r"^(?:python|pypy|ruby|perl)\d[\d.]*$")
# Programs that end the walk with no place: what is above them says nothing of where the user looks.
ENDS = frozenset(("tmux", "screen", "zellij", "abduco", "dtach", "sshd", "sshd-session", "mosh-server", "et",
                  "launchd", "systemd", "init", "kernel_task", "containerd-shim", "docker-init", "tini"))
_ENDS_PREFIX = ("tmux: ", "sshd:", "sshd-")

THE_TERMINAL = "the terminal"
FRIENDLY = {
    name.lower(): THE_TERMINAL for name in (
        "Terminal", "iTerm", "iTerm2", "WezTerm", "wezterm-gui", "Ghostty", "Alacritty", "kitty", "Warp",
        "warp-terminal", "Hyper", "Tabby", "Rio", "gnome-terminal-", "gnome-terminal-server", "gnome-terminal",
        "kgx", "ptyxis", "konsole", "xterm", "uxterm", "tilix", "terminator", "xfce4-terminal", "foot",
        "footclient", "lxterminal", "mate-terminal", "qterminal", "terminology", "urxvt", "rxvt", "st",
        "WindowsTerminal", "OpenConsole", "conhost", "cool-retro-term", "Wave", "Tabby Terminal",
    )
}
FRIENDLY.update({name.lower(): "VS Code" for name in (
    "Visual Studio Code", "Visual Studio Code - Insiders", "Code", "Code - Insiders", "code-insiders")})
FRIENDLY.update({"claude": "the Claude app", "chatgpt": "the Codex app", "codex": "the Codex app"})

# The environment, for when the walk finds nothing. Each maps a value to a place.
ENTRYPOINTS = {"claude-desktop": "the Claude app", "claude-vscode": "VS Code"}
BUNDLES = {
    "com.apple.Terminal": THE_TERMINAL, "com.googlecode.iterm2": THE_TERMINAL, "com.github.wez.wezterm": THE_TERMINAL,
    "com.mitchellh.ghostty": THE_TERMINAL, "org.alacritty": THE_TERMINAL, "io.alacritty": THE_TERMINAL,
    "net.kovidgoyal.kitty": THE_TERMINAL, "dev.warp.Warp-Stable": THE_TERMINAL, "co.zeit.hyper": THE_TERMINAL,
    "com.microsoft.VSCode": "VS Code", "com.microsoft.VSCodeInsiders": "VS Code",
    "com.anthropic.claudefordesktop": "the Claude app", "com.openai.chat": "the Codex app",
    "com.openai.codex": "the Codex app", "dev.zed.Zed": "Zed", "com.todesktop.230313mzl4w4u92": "Cursor",
}
TERM_PROGRAMS = {
    "apple_terminal": THE_TERMINAL, "iterm.app": THE_TERMINAL, "wezterm": THE_TERMINAL, "ghostty": THE_TERMINAL,
    "warpterminal": THE_TERMINAL, "hyper": THE_TERMINAL, "tabby": THE_TERMINAL, "rio": THE_TERMINAL,
    "vscode": "VS Code", "zed": "Zed",
}
JETBRAINS = "a JetBrains editor"
# Never walk further than this: a chain of parents this long is a loop or a very odd machine.
MAX_DEPTH = 40


def _program(name):
    """The name of a program file, from what the system says of a process: its path on macOS, its name on Linux."""
    return os.path.basename((name or "").rstrip("/"))


def _application(path):
    """The name of the application a program file sits in, on macOS: the outermost `.app` of its path; else ""."""
    for part in (path or "").split("/"):
        if part.endswith(".app") and len(part) > 4:
            return part[:-4]
    return ""


# Interpreters, in any case: macOS runs a Python of its own as an application, Python.app.
INTERPRETERS = frozenset(("python", "python3", "pythonw", "node", "ruby", "perl", "java", "bun", "deno", "osascript"))


def _passed_over(program):
    return (program in PASS_THROUGH or program.lower() in INTERPRETERS
            or bool(_INTERPRETER.match(program.lower())))


def _ends(program):
    return program in ENDS or program.startswith(_ENDS_PREFIX)


def friendly(name):
    """What a person calls a program: "the terminal" for any terminal, "VS Code", or the program's own name."""
    name = " ".join((name or "").split())
    return FRIENDLY.get(name.lower(), name)


def from_chain(chain, mac=None):
    """The place the programs that started the hook tell, nearest first; "" when they tell none.

    `chain` holds what the system says of each parent: a program file's path on macOS, a process name on
    Linux. On macOS a program that belongs to no application is passed over; on Linux any program that is not
    passed over is the place.
    """
    mac = sys.platform == "darwin" if mac is None else mac
    for said in list(chain)[:MAX_DEPTH]:
        program = _program(said)
        if not program or _passed_over(program):
            continue
        if _ends(program):
            return ""
        if mac:
            application = _application(said)
            if application:
                return friendly(application)
            continue
        return friendly(program)
    return ""


def from_environment(environ):
    """The place the environment tells, for when the programs tell none; "" when it tells none either."""
    told = ENTRYPOINTS.get((environ.get("CLAUDE_CODE_ENTRYPOINT") or "").strip())
    if told:
        return told
    bundle = (environ.get("__CFBundleIdentifier") or "").strip()
    if bundle in BUNDLES:
        return BUNDLES[bundle]
    if bundle.startswith("com.jetbrains."):
        return JETBRAINS
    if any(environ.get(name) for name in ("VSCODE_PID", "VSCODE_IPC_HOOK_CLI", "VSCODE_GIT_IPC_HANDLE")):
        return "VS Code"
    if (environ.get("TERMINAL_EMULATOR") or "").startswith("JetBrains"):
        return JETBRAINS
    return TERM_PROGRAMS.get((environ.get("TERM_PROGRAM") or "").strip().lower(), "")


def chain(pid=None):
    """What the system says of each parent of process `pid` (this process's parent by default), nearest first.

    On Linux the process names under /proc; elsewhere one `ps` that lists every process with its parent and its
    program, of which only the program is kept. [] when neither can be read. Arguments are never read.
    """
    start = os.getppid() if pid is None else pid
    if os.name == "nt":
        from vc_agents import processes
        return processes.parent_names(start)
    if os.path.isdir("/proc/self"):
        return _proc_chain(start)
    try:
        listed = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,comm="], capture_output=True, text=True, timeout=3,
                                errors="replace").stdout
    except (OSError, subprocess.SubprocessError):
        return []
    parents = {}
    for line in listed.splitlines():
        found = re.match(r"^\s*(\d+)\s+(\d+)\s+(.*)$", line)
        if found:
            parents[int(found.group(1))] = (int(found.group(2)), found.group(3).strip())
    said, seen, current = [], set(), start
    while current > 1 and current in parents and current not in seen and len(said) < MAX_DEPTH:
        seen.add(current)
        parent, program = parents[current]
        said.append(program)
        current = parent
    return said


def _proc_chain(pid):
    said, seen = [], set()
    while pid > 1 and pid not in seen and len(said) < MAX_DEPTH:
        seen.add(pid)
        try:
            with open("/proc/%d/comm" % pid, encoding="utf-8", errors="replace") as handle:
                name = handle.read().strip()
            with open("/proc/%d/stat" % pid, encoding="utf-8", errors="replace") as handle:
                fields = handle.read().rsplit(")", 1)[1].split()
            parent = int(fields[1])
        except (OSError, ValueError, IndexError):
            break
        said.append(name)
        pid = parent
    return said


def by_harness(environ):
    """True when an agent ran this hook: only then is there a place to find (see the module's docstring)."""
    return bool(environ.get("CLAUDE_PLUGIN_ROOT") or environ.get("VC_AGENT"))


def find(environ=None, parents=None):
    """Where the session of this hook runs: "the terminal", "VS Code", "the Claude app", "Zed"; "" when nothing
    tells; None for a hook no agent ran, which has no place to find. Never fails.

    `parents` stands for what chain() would find, for a test.
    """
    environ = os.environ if environ is None else environ
    if "VC_PLACE" in environ:
        return " ".join(environ["VC_PLACE"].split())
    if not by_harness(environ):
        return None
    try:
        found = from_chain(chain() if parents is None else parents)
    except Exception:
        found = ""
    return found or from_environment(environ)


def named(name, place):
    """A session's name with where it runs: "Fix login bug in VS Code". With no place, the name as it was."""
    name = (name or "").strip()
    place = " ".join((place or "").split())
    if not place:
        return name
    return ("%s in %s" % (name, place)) if name else place
