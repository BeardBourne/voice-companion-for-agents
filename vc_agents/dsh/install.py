#!/usr/bin/env python3
"""`vc dsh`: Voice Companion's plug-in in DeepSeek Harness.

  vc dsh install   puts the plug-in in a place that stays, and names it in the harness's list of plug-ins
  vc dsh remove    takes it out again, and nothing else
  vc dsh           says what is installed, and where the harness has run it (and so does `vc doctor`)

DeepSeek Harness loads the plug-ins that the rows of its patch files name. `$DSH_HOME/cordis.patch.yml`
(~/.dsh/cordis.patch.yml) is the user's own patch for every profile of the harness: its desktop app, its web
screen and its one-shot mode. Voice Companion's row goes there, between two marker lines, so that it is found
again and taken out again; whatever else the file has stays as it is. The file is YAML and is edited as text,
never parsed and written back, so the user's comments and layout are kept. A file that is not a plain list (one
entry a line, each beginning with "- ") is left alone, and the user is shown the row to add by hand. A file this
makes is for the user alone; one that was there keeps its mode, and one that is a link is written where it points.

The row names two files that stay where they are while the add-on moves on with its updates, both in the voice's
folder: a copy of the plug-in (PLUGIN, from plugin/index.js) and a launcher (LAUNCHER) that finds the add-on (the
folder `vc dsh install` ran from, else the plugin folder Claude Code's hooks record) and hands each event to the
add-on's hook entry, `bin/vc-hook dsh`. The plug-in does little, so an update of the add-on seldom changes it;
when it does, `vc doctor` says to type `vc dsh install` again.

DeepSeek Harness asks for no trust before it loads a plug-in a row names: the plug-in runs inside the harness
with the user's rights. The harness's web screen and desktop app load a row a few seconds after the file changes;
its one-shot mode reads the file when it starts.

Whether the harness loaded the plug-in cannot be read from the file. What is known is what ran: each event that
reaches the hook notes when it ran and where (hooks.PLACES), at most once a minute for each place (note_run). A
run counts only when it came after the row was last written here.
"""
import json
import os
import stat
import time

from voice_companion import platforms
from voice_companion import state as vc_state

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin")
FILES = ("index.js", "package.json")
FOLDER = os.path.join(vc_state.VC_HOME, "dsh")
LAUNCHER = os.path.join(FOLDER, "vc-hook")
LAUNCHER_WINDOWS = os.path.join(FOLDER, "vc-hook.cmd")
LAUNCHER_HELPER = os.path.join(FOLDER, "vc-hook.py")
# What the harness runs on this machine: the POSIX launcher on macOS and Linux, the batch launcher on Windows.
ACTIVE_LAUNCHER = LAUNCHER_WINDOWS if platforms.IS_WINDOWS else LAUNCHER
ADDON = os.path.join(FOLDER, "add-on")
PLUGIN = os.path.join(FOLDER, "plugin")
RECORD = os.path.join(FOLDER, "installed.json")
RUNS = os.path.join(FOLDER, "runs.json")
PATCH = "cordis.patch.yml"
ROW_ID = "voice-companion"
BEGIN = "# >>> Voice Companion: this entry loads its plug-in; `vc dsh remove` takes it out >>>"
END = "# <<< Voice Companion <<<"
_BEGINS, _ENDS = "# >>> Voice Companion", "# <<< Voice Companion"
HEAD = "# The user's own patch for every profile of DeepSeek Harness: a list of patch entries.\n"
# A place's run is noted at most this often, so that a busy session costs one small read a hook.
NOTE_EVERY = 60.0
# The places a reader looks for, said as not seen yet until an event came from there.
PLACES = ("the DeepSeek Harness app", "the browser")
LAUNCHER_VERSION = 1
WINDOWS_LAUNCHER_VERSION = 1

_LAUNCHER = """#!/bin/sh
# vc-dsh-hook %(version)d
# Voice Companion's hook for DeepSeek Harness: the plug-in that `vc dsh install` named in the harness's list runs
# it for each event. This file stays here while the add-on moves on with its updates: it finds the add-on and hands
# the event to the add-on's own hook entry. No add-on, no sound.
VC_HOME=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VC_AGENT=dsh
export VC_HOME VC_AGENT
for record in "$VC_HOME/dsh/add-on" "$VC_HOME/plugin-root"; do
    root=$(cat "$record" 2>/dev/null)
    if [ -n "$root" ] && [ -f "$root/bin/vc-hook" ] && [ -f "$root/vc_agents/claude_code/dsh_hook.py" ]; then
        exec sh "$root/bin/vc-hook" dsh
    fi
done
cat >/dev/null
exit 0
"""

_LAUNCHER_WINDOWS = """@echo off
rem vc-dsh-hook {version}
rem Voice Companion's hook for DeepSeek Harness on Windows: the plug-in that `vc dsh install` named in the
rem harness's list runs it for each event. This file stays here while the add-on moves on with its updates:
rem it finds the add-on through the records in the voice's folder and hands the event to its own hook entry.
rem No add-on, no sound.
setlocal
for %%I in ("%~dp0..") do set "VC_HOME=%%~fI"
set "VC_AGENT=dsh"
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
_LAUNCHER_HELPER = """# vc-dsh-hook {version}: the stable launcher's Python helper (started by vc-hook.cmd beside this file).
import os
import subprocess
import sys

AGENT = "dsh"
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
name = sys.argv[1] if len(sys.argv) > 1 else "dsh"
hook = os.path.join(root, "vc_agents", "claude_code", name + "_hook.py")
if os.path.isfile(hook):
    env = dict(os.environ, VC_HOME=home, VC_AGENT=AGENT)
    sys.exit(subprocess.call([sys.executable, hook] + sys.argv[2:], env=env))
sys.exit(0)
"""

RUN_HOW = ("Send a prompt in DeepSeek Harness. Its desktop app and its web screen load the plug-in by themselves "
           "a few seconds after this; if nothing is heard, quit DeepSeek Harness and open it again.")
NOT_RUN = "DeepSeek Harness has not run it since it was written."


def dsh_home(given=None):
    """DeepSeek Harness's folder: `given`, else DSH_HOME, else ~/.dsh."""
    return os.path.abspath(os.path.expanduser(given or os.environ.get("DSH_HOME") or "~/.dsh"))


def row(indent=""):
    """The entry of the patch file that loads the plug-in, with its marker lines: text that ends with a newline."""
    lines = [BEGIN,
             "- insert:",
             "    - id: %s" % ROW_ID,
             "      name: %s" % json.dumps(os.path.join(PLUGIN, "index.js")),
             "      config:",
             "        hook: %s" % json.dumps(ACTIVE_LAUNCHER),
             END]
    return "".join(indent + line + "\n" for line in lines)


def _marks(lines):
    """Where Voice Companion's entry stands in the lines of a patch file: (first, last), or None."""
    begin = next((at for at, line in enumerate(lines) if line.strip().startswith(_BEGINS)), None)
    if begin is None:
        return None
    end = next((at for at in range(begin + 1, len(lines)) if lines[at].strip().startswith(_ENDS)), None)
    return (begin, end) if end is not None else None


def _content(lines):
    """The lines of a patch file that say something: not blank, not a comment."""
    return [line for line in lines if line.strip() and not line.lstrip().startswith("#")]


def with_row(text):
    """The patch file's text with Voice Companion's entry in it; None when the file is no list this can add to."""
    lines = text.splitlines()
    found = _marks(lines)
    if found:
        begin, end = found
        indent = lines[begin][:len(lines[begin]) - len(lines[begin].lstrip())]
        return "\n".join(lines[:begin] + row(indent).splitlines() + lines[end + 1:]) + "\n"
    content = _content(lines)
    if not content:
        return (text if not text or text.endswith("\n") else text + "\n") + row()
    if [line.strip() for line in content] == ["[]"]:
        at = next(index for index, line in enumerate(lines) if line.strip() == "[]")
        return "\n".join(lines[:at] + row().splitlines() + lines[at + 1:]) + "\n"
    first = content[0]
    if first.lstrip().startswith("- ") or first.strip() == "-":
        indent = first[:len(first) - len(first.lstrip())]
        gap = "" if not lines[-1].strip() else "\n"
        return text + ("" if text.endswith("\n") else "\n") + gap + row(indent)
    return None


def without_row(text):
    """The patch file's text with Voice Companion's entry taken out; None when it has no marked entry."""
    lines = text.splitlines()
    found = _marks(lines)
    if not found:
        return None
    begin, end = found
    rest = lines[:begin] + lines[end + 1:]
    while rest and not rest[-1].strip():
        rest.pop()
    if not _content(rest):
        rest.append("[]")  # the file stays a list: an empty one
    return "\n".join(rest) + "\n"


def has_row(text):
    """True when the text names Voice Companion's plug-in, with the marker lines or without them."""
    return _marks(text.splitlines()) is not None or (("id: %s" % ROW_ID) in text and "/dsh/plugin/index.js" in text)


def _read(path):
    """A file's text: "" when there is none; None when it cannot be read."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError):
        return None


def _write(path, text, mode=None):
    tmp = path + ".vc-tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def _write_patch(path, text):
    """Write the harness's patch file: a new one for the user alone, one that was there with the mode it had, and
    one that is a link where it points, as a file of settings that is kept in another folder is."""
    target = os.path.realpath(path)
    try:
        mode = stat.S_IMODE(os.stat(target).st_mode)
    except OSError:
        mode = 0o600
    _write(target, text, mode)


def _source(name):
    with open(os.path.join(SOURCE, name), "r", encoding="utf-8") as handle:
        return handle.read()


def copy_current():
    """True when the plug-in in the voice's folder is this add-on's."""
    try:
        return all(_read(os.path.join(PLUGIN, name)) == _source(name) for name in FILES)
    except OSError:
        return False


def write_files():
    """Write the launcher, the record of the add-on it runs (this one) and the copy of the plug-in.

    Return True when the plug-in's copy changed: a harness that runs has the old one loaded."""
    os.makedirs(PLUGIN, mode=0o700, exist_ok=True)
    if platforms.IS_WINDOWS:
        launcher = _LAUNCHER_WINDOWS.format(version=WINDOWS_LAUNCHER_VERSION)
        if _read(LAUNCHER_WINDOWS) != launcher:
            _write(LAUNCHER_WINDOWS, launcher)
        helper = _LAUNCHER_HELPER.format(version=WINDOWS_LAUNCHER_VERSION)
        if _read(LAUNCHER_HELPER) != helper:
            _write(LAUNCHER_HELPER, helper)
    else:
        launcher = _LAUNCHER % {"version": LAUNCHER_VERSION}
        if _read(LAUNCHER) != launcher:
            _write(LAUNCHER, launcher, 0o755)
    _write(ADDON, ROOT)
    changed = False
    for name in FILES:
        content = _source(name)
        target = os.path.join(PLUGIN, name)
        if _read(target) != content:
            had = os.path.exists(target)
            _write(target, content)
            changed = changed or had
    return changed


def install(given_home=None):
    """Name the plug-in in DeepSeek Harness's patch file. Return (exit code, what to tell the user)."""
    home = dsh_home(given_home)
    if not os.path.isdir(home):
        return 1, ("DeepSeek Harness's folder %s was not found. Install DeepSeek Harness and start it once, or name "
                   "its folder with --dsh-home." % home)
    path = os.path.join(home, PATCH)
    before = _read(path)
    if before is None:
        return 1, "%s cannot be read, so it was left as it is." % path
    after = with_row(before)
    if after is None:
        return 1, ("%s is not a plain list of entries, so it was left as it is. Add these lines to it yourself, then "
                   "type this again:\n%s" % (path, row()))
    updated = write_files()
    record = vc_state.read_json(RECORD)
    now = time.time()
    changed = after != before
    if changed:
        try:
            _write_patch(path, (HEAD if not before.strip() else "") + after)
        except OSError as error:
            return 1, "%s cannot be written (%s), so it was left as it is." % (path, error.strerror or error)
    created = (not before and changed) or (bool(record.get("created")) and record.get("patch_file") == path)
    written = now if changed or record.get("patch_file") != path else _written(record)
    vc_state.write_json(RECORD, {"patch_file": path, "dsh_home": home, "at": now, "written": written,
                                 "created": bool(created)})
    lines = ["Voice Companion's plug-in is named in %s." % path if changed else
             "Voice Companion's plug-in was named in %s already." % path,
             "It is %s, and it hands each event to %s: both stay where they are when the add-on updates." %
             (os.path.join(PLUGIN, "index.js"), ACTIVE_LAUNCHER)]
    if updated:
        lines.append("The plug-in itself changed: quit DeepSeek Harness and open it again to load the new one.")
    lines += proof_lines(written) or [NOT_RUN, RUN_HOW]
    lines.append("It runs inside DeepSeek Harness, with your rights.")
    lines.append("Take it out with: vc dsh remove")
    return 0, "\n".join(lines)


def _written(record):
    """When `vc dsh install` last wrote the patch file, as its record says; 0 when it says nothing."""
    for field in ("written", "at"):
        value = record.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return 0.0


def remove(given_home=None):
    """Take the plug-in's entry out of DeepSeek Harness's patch file, and the files in the voice's folder."""
    record = vc_state.read_json(RECORD)
    home = dsh_home(given_home or record.get("dsh_home"))
    path = os.path.join(home, PATCH)
    before = _read(path)
    said = []
    code = 0
    if before is None:
        return 1, "%s cannot be read, so it was left as it is." % path
    after = without_row(before)
    if after is not None:
        ours_alone = record.get("created") and record.get("patch_file") == path and after.strip() in ("[]", HEAD.strip() +
                                                                                                    "\n[]")
        try:
            if ours_alone:
                os.unlink(path)
            else:
                _write_patch(path, after)
        except OSError as error:
            return 1, "%s cannot be written (%s), so it was left as it is." % (path, error.strerror or error)
        said.append("Voice Companion's plug-in is out of %s." % path)
    elif has_row(before):
        code = 1
        said.append("%s names Voice Companion's plug-in, but its marker lines are gone, so it was left as it is. "
                    "Take the entry with id %s out of it by hand." % (path, ROW_ID))
    else:
        said.append("%s names no plug-in of Voice Companion's." % path)
    if code == 0:
        for leftover in (RECORD, ADDON, LAUNCHER, LAUNCHER_WINDOWS, LAUNCHER_HELPER, RUNS) + tuple(
                os.path.join(PLUGIN, name) for name in FILES):
            try:
                os.unlink(leftover)
            except OSError:
                pass
        try:
            os.rmdir(PLUGIN)
        except OSError:
            pass
        said.append("A DeepSeek Harness that runs keeps the plug-in until it loads its list again, which its "
                    "desktop app and web screen do within seconds; with the launcher gone it says nothing.")
    return code, "\n".join(said)


def installed_patch_file():
    """The patch file that names Voice Companion's plug-in, as `vc dsh install` recorded it; None when none does."""
    path = vc_state.read_json(RECORD).get("patch_file")
    if not isinstance(path, str) or not os.path.isfile(ACTIVE_LAUNCHER):
        return None
    text = _read(path)
    return path if text and has_row(text) else None


# --- what ran ------------------------------------------------------------------------------------------------------

def note_run(place, now=None):
    """An event of DeepSeek Harness reached the hook, from a session at `place`: note when. Return True when noted.

    At most once a minute for each place, so that it costs a hook one small read. Never fails.
    """
    now = time.time() if now is None else now
    try:
        runs = vc_state.read_json(RUNS)
        runs = runs if isinstance(runs, dict) else {}
        last = runs.get(place or "")
        if isinstance(last, (int, float)) and 0 <= now - last < NOTE_EVERY:
            return False
        runs[place or ""] = now
        os.makedirs(FOLDER, mode=0o700, exist_ok=True)
        vc_state.write_json(RUNS, runs)
        return True
    except (OSError, ValueError, TypeError):
        return False


def runs_since(since):
    """Where DeepSeek Harness ran the plug-in after `since`, and when last: {place: time}."""
    runs = vc_state.read_json(RUNS)
    runs = runs if isinstance(runs, dict) else {}
    return {place: float(at) for place, at in runs.items()
            if isinstance(at, (int, float)) and not isinstance(at, bool) and at > since}


def proof_lines(since, now=None):
    """Where the harness ran the plug-in after `since`: "DeepSeek Harness ran it in the browser (today 00:12)."
    and the places not seen yet. [] when nothing ran since."""
    from vc_agents.codex import install as codex_install
    seen = runs_since(since)
    if not seen:
        return []
    ran = ", ".join("%s (%s)" % (place or "a place it could not tell", codex_install._when(at, now))
                    for place, at in sorted(seen.items(), key=lambda item: -item[1]))
    lines = ["DeepSeek Harness ran it in %s." % ran]
    missing = [place for place in PLACES if place not in seen]
    if missing:
        lines.append("Not seen yet: %s." % ", ".join(missing))
    return lines


def doctor_lines():
    """What `vc doctor` says of DeepSeek Harness: (passed, line, what to do), with passed None for a plain fact.
    [] without DeepSeek Harness."""
    record = vc_state.read_json(RECORD)
    home = dsh_home(record.get("dsh_home"))
    found = []
    path = installed_patch_file()
    if path:
        found.append((None, "DeepSeek Harness: plug-in named in %s, through %s" % (path, ACTIVE_LAUNCHER), None))
        proof = proof_lines(_written(record))
        if proof:
            found.append((True, proof[0].rstrip("."), None))
            found.extend((None, line.rstrip("."), None) for line in proof[1:])
        else:
            found.append((False, NOT_RUN.rstrip("."), RUN_HOW))
        root = (_read(ADDON) or "").strip()
        found.append((os.path.isfile(os.path.join(root, "vc_agents", "claude_code", "dsh_hook.py")),
                      "the launcher finds the add-on in %s" % (root or "no folder"),
                      "Type vc dsh install again from the add-on's folder."))
        found.append((copy_current(), "the plug-in in %s is this add-on's" % PLUGIN,
                      "Type vc dsh install again, then quit DeepSeek Harness and open it again."))
    elif os.path.isdir(home):
        found.append((None, "DeepSeek Harness: Voice Companion is not set up there; type vc dsh install", None))
    return found


def command_line(args):
    """`vc dsh [install | remove]`: do it, or say what is installed."""
    action = getattr(args, "action", None)
    given = getattr(args, "dsh_home", None)
    if action == "install":
        code, said = install(given)
    elif action == "remove":
        code, said = remove(given)
    else:
        lines = doctor_lines() or [(None, "DeepSeek Harness was not found here.", None)]
        said = "\n".join(line + ("" if ok in (None, True) or not fix else "\n  " + fix) for ok, line, fix in lines)
        code = 0
    print(said)
    return code
