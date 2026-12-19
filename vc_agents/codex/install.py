#!/usr/bin/env python3
"""`vc codex`: Voice Companion's hooks in Codex's own hooks file, where they outlive the add-on's updates.

  vc codex install   writes the hooks into Codex's hooks file, $CODEX_HOME/hooks.json (~/.codex/hooks.json)
  vc codex remove    takes them out again, and nothing else
  vc codex           says what is installed, and where Codex has run it (and so does `vc doctor`)

Codex runs a hook only once the user trusts it, and keeps that trust as a hash of the hook: of its command, for a
hook in the hooks file; of the whole plugin, for a plugin's hooks, so that every update of a plugin asks for trust
again. So each hook written here names one launcher that stays where it is, LAUNCHER in the voice's folder, and
the launcher finds the add-on (the folder `vc codex install` ran from, else the plugin folder Claude Code's hooks
record) and hands the event to its hook entry, `bin/vc-hook`. An update of the add-on changes no command, and asks
for no new trust. The hooks file of the user's own hooks is merged with, never replaced: an entry of ours is found
by the launcher in its command, and is put back where it was, since Codex's trust is also kept by its place in the
file. While the hooks file has ours, the hooks of the plugin, if Codex has it installed too, stand down
(hooks.stands_down), so that nothing is said twice.

Codex keeps trust in the settings file it ran with: a session started with `--profile NAME` keeps it in that
profile's file, which the desktop app and VS Code do not read. The words the user is shown say so.

Whether Codex trusts the hooks cannot be read from its settings: an entry there may be another hook's, trusted at
the same place in the file before, whose hash no longer fits. So nothing here says that Codex trusts them. What is
known is what ran: each hook of ours that Codex runs notes, in RUNS, when it ran and where (the place of its
session, places.py), at most once a minute for each place (note_run). A run counts only when it came after the
hooks file was last written here. `vc codex`, `vc doctor` and the end of `vc codex install` say where Codex ran
them and where it was not seen yet (proof_lines); a run in one place says nothing of another, since a profile keeps
its own trust. Until one runs, they say how to trust them, and that nothing can be seen before.
"""
import json
import os
import re
import shlex
import time

from voice_companion import platforms
from voice_companion import state as vc_state

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FOLDER = os.path.join(vc_state.VC_HOME, "codex")
LAUNCHER = os.path.join(FOLDER, "vc-hook")
LAUNCHER_WINDOWS = os.path.join(FOLDER, "vc-hook.cmd")
LAUNCHER_HELPER = os.path.join(FOLDER, "vc-hook.py")
# What the hooks of this machine run: the POSIX launcher on macOS and Linux, the batch launcher on Windows.
ACTIVE_LAUNCHER = LAUNCHER_WINDOWS if platforms.IS_WINDOWS else LAUNCHER
ACTIVE_ENTRY = "vc-hook.cmd" if platforms.IS_WINDOWS else "vc-hook"
ADDON = os.path.join(FOLDER, "add-on")
RECORD = os.path.join(FOLDER, "installed.json")
RUNS = os.path.join(FOLDER, "runs.json")
# A place's run is noted at most this often, so that a busy session costs one small read a hook.
NOTE_EVERY = 60.0
# The places a reader looks for, said as not seen yet until a hook ran there.
PLACES = ("the terminal", "the Codex app", "VS Code")
# The route of a hook: the hooks file this command writes, or a Codex plugin of this add-on at one version.
HOOKS_FILE = "hooks-file"
LAUNCHER_VERSION = 1
WINDOWS_LAUNCHER_VERSION = 1
# The events and the hook script each one runs (codex/hooks.py). Codex keeps the trust of each by its event and its
# place in the file: change this list and every user is asked to trust the hooks again.
EVENTS = (("SessionStart", "start"), ("UserPromptSubmit", "start"), ("PreToolUse", "reply"),
          ("PermissionRequest", "prompt"), ("PostToolUse", "step"), ("Stop", "reply"), ("Interrupt", "session"),
          ("SessionEnd", "session"))
TIMEOUT = 10

_LAUNCHER = """#!/bin/sh
# vc-codex-hook %(version)d
# Voice Companion's hook for Codex: Codex runs it for the events `vc codex install` put in its hooks file. Codex
# trusts a hook by its command, which names this file, so this file stays here while the add-on moves on with its
# updates: it finds the add-on and hands the event to the add-on's own hook entry. No add-on, no sound.
VC_HOME=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VC_AGENT=codex
export VC_HOME VC_AGENT
for record in "$VC_HOME/codex/add-on" "$VC_HOME/plugin-root"; do
    root=$(cat "$record" 2>/dev/null)
    if [ -n "$root" ] && [ -f "$root/bin/vc-hook" ]; then
        exec sh "$root/bin/vc-hook" "$@"
    fi
done
cat >/dev/null
exit 0
"""

_LAUNCHER_WINDOWS = """@echo off
rem vc-codex-hook {version}
rem Voice Companion's hook for Codex on Windows: Codex runs it for the events `vc codex install` put in its
rem hooks file (the commandWindows field). Codex trusts a hook by its command, which names this file, so this
rem file stays here while the add-on moves on with its updates: it finds the add-on through the records in
rem the voice's folder and hands the event to its own hook entry. No add-on, no sound.
setlocal
for %%I in ("%~dp0..") do set "VC_HOME=%%~fI"
set "VC_AGENT=codex"
if exist "%VC_HOME%\\venv\\Scripts\\python.exe" goto vc_venv
if exist "%VC_HOME%\\python\\python.exe" goto vc_bundled
rem Without the engine's own Python the hook does nothing; the add-on's SessionStart says so once.
more >nul 2>nul
exit /b 0
:vc_venv
"%VC_HOME%\\venv\\Scripts\\python.exe" "%~dp0vc-hook.py" %*
exit /b %ERRORLEVEL%
:vc_bundled
"%VC_HOME%\\python\\python.exe" "%~dp0vc-hook.py" %*
exit /b %ERRORLEVEL%
"""

# The batch file cannot read a UTF-8 path (the add-on's folder is one) or pass Unicode arguments safely, so it
# runs this small Python helper with the engine's interpreter. The helper finds the add-on through the records
# in the voice's folder and runs the add-on's own hook with the same interpreter.
_LAUNCHER_HELPER = """# vc-codex-hook {version}: the stable launcher's Python helper (started by vc-hook.cmd beside this file).
import os
import subprocess
import sys

AGENT = "codex"
home = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
root = None
for record in (os.path.join(home, AGENT, "add-on"), os.path.join(home, "plugin-root")):
    try:
        with open(record, "r", encoding="utf-8") as handle:
            candidate = handle.read().strip()
    except OSError:
        continue
    if candidate and os.path.isfile(os.path.join(candidate, "bin", "vc-hook.cmd")):
        root = candidate
        break
if root is None:
    sys.exit(0)  # no add-on: no sound
name = sys.argv[1] if len(sys.argv) > 1 else "start"
hook = os.path.join(root, "vc_agents", "claude_code", name + "_hook.py")
if os.path.isfile(hook):
    env = dict(os.environ, VC_HOME=home, VC_AGENT=AGENT)
    sys.exit(subprocess.call([sys.executable, hook] + sys.argv[2:], env=env))
sys.exit(0)
"""

TRUST_HOW = ("Codex runs them only once you trust them: start codex in a terminal, with no --profile, and choose "
             "Trust all when it says the hooks need review; then once more in each profile you use, since a profile "
             "keeps its own trust. This cannot see whether Codex trusts them until one of them has run.")
NOT_RUN = "Codex has not run them since they were written."


def codex_home(given=None):
    """Codex's folder: `given`, else CODEX_HOME, else ~/.codex."""
    return os.path.abspath(os.path.expanduser(given or os.environ.get("CODEX_HOME") or "~/.codex"))


def command(name):
    """The command of one hook: the launcher, and the script it hands the event to."""
    return "sh %s %s" % (shlex.quote(LAUNCHER), name)


def windows_command(name):
    """The command of one hook on Windows: the batch launcher, called by PowerShell's call operator."""
    return "& %s %s" % ("'" + LAUNCHER_WINDOWS.replace("'", "''") + "'", name)


# A command of ours, wherever the voice's folder was when it was written: the launcher, then a script's name.
# Both forms are recognised: the sh command of macOS and Linux (`sh '.../codex/vc-hook' start`) and the
# PowerShell command of Windows (`& 'C:\\...\\codex\\vc-hook.cmd' start`).
_OURS = re.compile(r"(?:^|[/\\])codex[/\\]vc-hook(?:\.cmd)?['\"]?\s+(?:start|reply|prompt|step|session)\s*$", re.I)


def _ours(group):
    """True for an entry of a hooks file that runs Voice Companion's launcher."""
    handlers = group.get("hooks") if isinstance(group, dict) else None
    return isinstance(handlers, list) and any(
        isinstance(handler, dict) and any(_OURS.search(str(handler.get(field) or ""))
                                          for field in ("command", "commandWindows", "command_windows"))
        for handler in handlers)


def _entry(name):
    handler = {"type": "command", "command": command(name), "timeout": TIMEOUT}
    if platforms.IS_WINDOWS:
        handler["commandWindows"] = windows_command(name)
    return {"hooks": [handler]}


def _read_hooks(path):
    """The hooks file as data: {} when there is none; None when it cannot be read as JSON (it is left alone)."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _write_json(path, data):
    tmp = path + ".vc-tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, path)


def merged(data):
    """The hooks file with Voice Companion's hooks in it: each in the place one of ours had, else after the others."""
    data = dict(data)
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    hooks = dict(hooks)
    for event, name in EVENTS:
        groups = [group for group in hooks.get(event, []) if group] if isinstance(hooks.get(event), list) else []
        places = [index for index, group in enumerate(groups) if _ours(group)]
        if places:
            groups[places[0]] = _entry(name)
            groups = [group for index, group in enumerate(groups) if index not in places[1:]]
        else:
            groups.append(_entry(name))
        hooks[event] = groups
    data["hooks"] = hooks
    return data


def without(data):
    """The hooks file with every entry of Voice Companion's taken out, and nothing else changed."""
    data = dict(data)
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else None
    if hooks is None:
        return data
    kept = {}
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            kept[event] = groups
            continue
        left = [group for group in groups if not _ours(group)]
        if left:
            kept[event] = left
    data["hooks"] = kept
    return data


def write_launcher():
    """Write the launcher, and the record of the add-on it runs: this one. Return True when the launcher changed."""
    os.makedirs(FOLDER, mode=0o700, exist_ok=True)
    changed = False
    if platforms.IS_WINDOWS:
        content = _LAUNCHER_WINDOWS.format(version=WINDOWS_LAUNCHER_VERSION)
        changed = _write_stable(LAUNCHER_WINDOWS, content)
        changed = _write_stable(LAUNCHER_HELPER, _LAUNCHER_HELPER.format(version=WINDOWS_LAUNCHER_VERSION)) or changed
    else:
        content = _LAUNCHER % {"version": LAUNCHER_VERSION}
        changed = _write_stable(LAUNCHER, content, 0o755)
    with open(ADDON + ".tmp", "w", encoding="utf-8") as handle:
        handle.write(ROOT)
    os.replace(ADDON + ".tmp", ADDON)
    return changed


def _write_stable(path, content, mode=None):
    """Write a launcher file when its content changed. Return True when it did."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            current = handle.read()
    except OSError:
        current = None
    if current == content:
        return False
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\r\n" if path.endswith(".cmd") else None) as handle:
        handle.write(content)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)
    return True


def install(given_home=None):
    """Write the hooks into Codex's hooks file. Return (exit code, what to tell the user)."""
    home = codex_home(given_home)
    if not os.path.isdir(home):
        return 1, ("Codex's folder %s was not found. Install Codex and start it once, or name its folder with "
                   "--codex-home." % home)
    path = os.path.join(home, "hooks.json")
    data = _read_hooks(path)
    if data is None:
        return 1, "%s is not a JSON object, so it was left as it is. Mend it, then type this again." % path
    write_launcher()
    after = merged(data)
    changed = after != data
    now = time.time()
    before = vc_state.read_json(RECORD)
    if changed:
        _write_json(path, after)
    written = now if changed or before.get("hooks_file") != path else _written(before)
    vc_state.write_json(RECORD, {"hooks_file": path, "codex_home": home, "at": now, "written": written})
    head = ("Voice Companion's hooks are in %s, for %d events." % (path, len(EVENTS)) if changed else
            "Voice Companion's hooks were in %s already." % path)
    lines = [head,
             "They name a launcher that stays where it is, %s, so an update of the add-on asks for no new trust." %
             ACTIVE_LAUNCHER]
    lines += proof_lines(HOOKS_FILE, written) or [NOT_RUN, TRUST_HOW]
    lines.append("Take them out with: vc codex remove")
    return 0, "\n".join(lines)


def _written(record):
    """When `vc codex install` last wrote the hooks file, as its record says; 0 when it says nothing."""
    for field in ("written", "at"):
        value = record.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return 0.0


# --- what ran ------------------------------------------------------------------------------------------------------

def note_run(route, place, now=None):
    """A hook of ours ran under Codex, by `route`, in a session at `place`: note when. Return True when noted.

    At most once a minute for each place, so that it costs a hook one small read. Never fails.
    """
    now = time.time() if now is None else now
    try:
        runs = vc_state.read_json(RUNS)
        runs = runs if isinstance(runs, dict) else {}
        seen = runs.get(route) if isinstance(runs.get(route), dict) else {}
        last = seen.get(place or "")
        if isinstance(last, (int, float)) and 0 <= now - last < NOTE_EVERY:
            return False
        seen[place or ""] = now
        runs[route] = seen
        os.makedirs(FOLDER, mode=0o700, exist_ok=True)
        vc_state.write_json(RUNS, runs)
        return True
    except (OSError, ValueError, TypeError):
        return False


def plugin_route(version=None):
    """The route of the hooks of a Codex plugin of this add-on: each version is trusted anew, so it is one of its own."""
    return "plugin " + (version or _version())


def _version():
    try:
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
            return str(json.load(handle).get("version") or "unknown")
    except (OSError, ValueError, AttributeError):
        return "unknown"


def runs_since(route, since):
    """Where Codex ran the hooks of `route` after `since`, and when last: {place: time}."""
    runs = vc_state.read_json(RUNS)
    seen = runs.get(route) if isinstance(runs, dict) and isinstance(runs.get(route), dict) else {}
    return {place: float(at) for place, at in seen.items()
            if isinstance(at, (int, float)) and not isinstance(at, bool) and at > since}


def _when(stamp, now=None):
    """A time as a person says it: "today 00:12", "yesterday 23:40", "Dec 15 10:02"."""
    now = time.time() if now is None else now
    day, today = time.localtime(stamp), time.localtime(now)
    clock = time.strftime("%H:%M", day)
    if day[:3] == today[:3]:
        return "today " + clock
    if day[:3] == time.localtime(now - 86400)[:3]:
        return "yesterday " + clock
    return "%s %d %s" % (time.strftime("%b", day), day.tm_mday, clock)


def _place(place):
    return place or "a place it could not tell"


def proof_lines(route, since, now=None, what="them"):
    """Where Codex ran the hooks after `since`: "Codex ran them in the terminal (today 00:12)." and the places not
    seen yet. [] when nothing ran since."""
    seen = runs_since(route, since)
    if not seen:
        return []
    ran = ", ".join("%s (%s)" % (_place(place), _when(at, now))
                    for place, at in sorted(seen.items(), key=lambda item: -item[1]))
    lines = ["Codex ran %s in %s." % (what, ran)]
    missing = [place for place in PLACES if place not in seen]
    if missing:
        lines.append("Not seen yet: %s." % ", ".join(missing))
    return lines


def remove(given_home=None):
    """Take Voice Companion's hooks out of Codex's hooks file, and the launcher with them."""
    record = vc_state.read_json(RECORD)
    home = codex_home(given_home or record.get("codex_home"))
    path = os.path.join(home, "hooks.json")
    data = _read_hooks(path)
    said = []
    if data is None:
        return 1, "%s is not a JSON object, so it was left as it is." % path
    after = without(data)
    if after != data:
        if after.get("hooks") or set(after) - {"hooks"}:
            _write_json(path, after)
        else:
            os.unlink(path)
        said.append("Voice Companion's hooks are out of %s." % path)
    else:
        said.append("%s has no hooks of Voice Companion's." % path)
    for leftover in (RECORD, ADDON, LAUNCHER, LAUNCHER_WINDOWS, LAUNCHER_HELPER, RUNS):
        try:
            os.unlink(leftover)
        except OSError:
            pass
    said.append("Codex keeps its note that you trusted them, which does nothing without the hooks.")
    return 0, "\n".join(said)


def installed_hooks_file():
    """The hooks file that has Voice Companion's hooks, as `vc codex install` recorded it; None when none has."""
    path = vc_state.read_json(RECORD).get("hooks_file")
    if not isinstance(path, str) or not os.path.isfile(ACTIVE_LAUNCHER):
        return None
    data = _read_hooks(path)
    hooks = data.get("hooks") if isinstance(data, dict) and isinstance(data.get("hooks"), dict) else {}
    found = any(_ours(group) for groups in hooks.values() if isinstance(groups, list) for group in groups)
    return path if found else None


# --- Codex's settings ----------------------------------------------------------------------------------------------

def _config(home):
    try:
        with open(os.path.join(home, "config.toml"), "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


def plugin_ids(home):
    """The Codex plugins of this add-on that Codex's settings turn on: ["voice-companion@<marketplace>"]."""
    return re.findall(r'^\s*\[\s*plugins\.\"(voice-companion@[^"]+)\"\s*\]\s*\n\s*enabled\s*=\s*true', _config(home),
                      re.M)


def doctor_lines():
    """What `vc doctor` says of Codex: (passed, line, what to do), with passed None for a plain fact. [] without Codex."""
    record = vc_state.read_json(RECORD)
    home = codex_home(record.get("codex_home"))
    found = []
    path = installed_hooks_file()
    plugins = plugin_ids(home) if os.path.isdir(home) else []
    if path:
        found.append((None, "Codex: hooks in %s, through %s" % (path, ACTIVE_LAUNCHER), None))
        proof = proof_lines(HOOKS_FILE, _written(record))
        if proof:
            found.append((True, proof[0].rstrip("."), None))
            found.extend((None, line.rstrip("."), None) for line in proof[1:])
        else:
            found.append((False, NOT_RUN.rstrip("."), TRUST_HOW))
        root = (open(ADDON, encoding="utf-8").read().strip() if os.path.isfile(ADDON) else "")
        found.append((os.path.isfile(os.path.join(root, "bin", ACTIVE_ENTRY)), "the launcher finds the add-on in %s" %
                      (root or "no folder"), "Type vc codex install again from the add-on's folder."))
        if plugins:
            found.append((None, "Codex plugin %s: its hooks stand down while the hooks file has these" %
                          ", ".join(plugins), None))
    elif plugins:
        found.append((None, "Codex plugin %s, version %s" % (", ".join(plugins), _version()), None))
        proof = proof_lines(plugin_route(), 0, what="its hooks")
        if proof:
            found.append((True, proof[0].rstrip("."), None))
            found.extend((None, line.rstrip("."), None) for line in proof[1:])
        else:
            found.append((False, "Codex has not run its hooks at this version",
                          "Start codex in a terminal, with no --profile, and choose Trust all when it says the hooks "
                          "need review; then once more in each profile you use. This cannot see whether Codex trusts "
                          "them until one has run, and every update of the plugin asks again; vc codex install "
                          "avoids that."))
    elif os.path.isdir(home):
        found.append((None, "Codex: Voice Companion is not set up there; type vc codex install", None))
    return found


def command_line(args):
    """`vc codex [install | remove]`: do it, or say what is installed."""
    action = getattr(args, "action", None)
    given = getattr(args, "codex_home", None)
    if action == "install":
        code, said = install(given)
    elif action == "remove":
        code, said = remove(given)
    else:
        lines = doctor_lines() or [(None, "Codex was not found here.", None)]
        said = "\n".join(line + ("" if ok in (None, True) or not fix else "\n  " + fix) for ok, line, fix in lines)
        code = 0
    print(said)
    return code
