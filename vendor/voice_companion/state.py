#!/usr/bin/env python3
"""Shared paths, configuration and the master switch for Voice Companion."""
import json
import os
import re
import time

from voice_companion import platforms

VC_HOME = os.environ.get("VC_HOME") or os.path.expanduser("~/.voice-companion")
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
# Where this copy of the engine lives: the folder that holds the package, the
# launchers in bin and the media helper in native. The standalone reader keeps
# its copy in STANDALONE. A program that carries a copy of its own has it in its
# own folder, which moves when that program is updated. State never goes here.
ENGINE_ROOT = os.path.dirname(PACKAGE_DIR)
STANDALONE = os.path.join(VC_HOME, "engine")
# Where a program that carries a copy of the engine says it lives (a plugin).
PLUGIN_ROOT_FILE = os.path.join(VC_HOME, "plugin-root")
CONTROL_DIR = os.path.join(VC_HOME, "control")
# A private Python environment made by `vc setup`; bin/vc-python prefers it.
VENV = os.path.join(VC_HOME, "venv")
# A `vc` command at a path that does not move when a copy is updated: a shell script on macOS and
# Linux, a .cmd batch on Windows.
CLI_SHIM = os.path.join(VC_HOME, "bin", "vc.cmd" if platforms.IS_WINDOWS else "vc")
DISABLED = os.path.join(VC_HOME, "disabled")
CURRENT = os.path.join(VC_HOME, "current")
# The session the user pinned the keys to ("vc keys --session NAME"): the media keys act on it whenever nothing
# else is being read or paused, whatever played last, until the pin is cleared (`vc keys --last`) or the key
# helper finds that the session has no controller (it ends after an hour with nothing to read).
KEYS_PIN = os.path.join(VC_HOME, "keys-session")
MEDIA_READY = os.path.join(VC_HOME, "media.ready")
MEDIA_LOCK = os.path.join(VC_HOME, "media.lock")
CONFIG = os.environ.get("VC_CONFIG") or os.path.join(VC_HOME, "config.json")
# How often each hint was said, and the last time a media key was used: numbers
# and times, never any text. See cues.py.
HINTS = os.path.join(VC_HOME, "hints.json")
KEYS_USED = os.path.join(VC_HOME, "keys-used")
LOG = os.path.join(VC_HOME, "voice-companion.log")
MAX_LOG_BYTES = 256 * 1024
MIN_RATE, MAX_RATE = 90, 400
# The speed is the normal speed `rate`, in words a minute, times a multiple, `speed`. `vc faster` and `vc slower`
# step through SPEED_STEPS; `vc speed 1.3x` may set another multiple, from MIN_SPEED to MAX_SPEED.
SPEED_STEPS = (0.5, 0.6, 0.7, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2)
MIN_SPEED, MAX_SPEED = 0.5, 4
# The voice of each language is `voices` (`vc config voice.LANG ID`), and the voice of the lines of other sessions
# (their pings, what waits in them, and the replies Play reads after a ping) is `others_voices`, per language too
# (`vc voice others ID`, `vc config others_voice.LANG ID`): a language with no entry has the main session's voice.
# An older copy kept one voice of other sessions, `others_voice`; load_config carries it over once (_carried_over).
OLD_OTHERS_VOICE = "others_voice"
DEFAULT_CONFIG = {
    "voice": "auto",
    "rate": 204,
    "speed": 1,
    "media_keys": True,
    "languages": True,
    "now_playing_title": True,
}
BOOL_KEYS = ("media_keys", "languages", "now_playing_title")
# Settings a front-end adds, kept in the same file: name -> (default, kind).
# The kind is "switch" (on or off), "phrases" (a list of phrases, typed with commas
# between them), or the smallest whole number the setting may have, or a tuple of
# words: the setting is one of those words.
EXTRA_SETTINGS = {}
PHRASES = "phrases"
# What separates the phrases of a list typed as one text: the comma, and the commas a Japanese, Chinese or Arabic
# keyboard or dictation writes (、，､﹐،), so that "はい、うん" is two phrases.
_COMMAS = re.compile("[,、，､﹐،]")
# A multiple written as 1.5x, 1.5× or x1.5 (see parse_multiple).
_MULTIPLE = re.compile(r"^(?:(\d+(?:\.\d+)?|\.\d+)[ \t]*[x\u00d7]|[x\u00d7][ \t]*(\d+(?:\.\d+)?|\.\d+))$", re.IGNORECASE)


def is_choice(kind):
    """True for a kind that is a list of words, one of which the setting is."""
    return isinstance(kind, (tuple, list))


def as_choice(value, words, default=None):
    """`value` as one of `words`, whatever its case, or `default` when it is none of them."""
    if isinstance(value, str):
        wanted = value.strip().lower()
        for word in words:
            if word.lower() == wanted:
                return word
    return default


def as_phrases(value):
    """The phrases of a setting of phrases: from a list of texts, or from one text with commas between them.

    Any comma of _COMMAS separates them. Each phrase loses the spaces around it and keeps one
    between its words. A phrase with no letter or digit in it says nothing, and is left out.
    Anything else, such as a number or a list with something other than text in it, has no
    phrases: ().
    """
    if isinstance(value, str):
        value = _COMMAS.split(value)
    if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
        return ()
    found = (" ".join(item.split()) for item in value)
    return tuple(phrase for phrase in found if any(mark.isalnum() for mark in phrase))


def add_settings(table):
    """Teach load_config the settings of a front-end: {name: (default, kind)}.

    A setting that is one of a few words is `(default, ("word", "other"))`; the
    default must be one of the words. It is checked when the file is read and in
    `vc config`, and what is stored that is none of the words reads as the default.

    A setting of phrases is `(default, "phrases")`, its default a list or a text with
    commas, or a function that gives one when the setting is read: a default that
    comes from elsewhere, such as a line of the word list. A setting that has no
    phrases, empty or broken, reads as the default.
    """
    for name, (default, kind) in table.items():
        if is_choice(kind) and (not kind or as_choice(default, kind) is None):
            raise ValueError("The default of %s must be one of %s, not %r." % (name, ", ".join(kind) or "no words", default))
    EXTRA_SETTINGS.update(table)


def ensure_dirs():
    for path, mode in ((VC_HOME, 0o700), (CONTROL_DIR, 0o700)):
        os.makedirs(path, mode=mode, exist_ok=True)
        try:
            os.chmod(path, mode)
        except OSError:
            pass


# --- which copy answers -------------------------------------------------------
# Two copies of the engine can share one home: the copy a plugin carries, and
# the standalone reader's own. The `vc` command at a stable path, the Quick
# Action and the media-key helper all go through one small script, and the rule
# is written once, there: the plugin that recorded its folder in plugin-root
# answers while that folder is there, otherwise the standalone reader. Where
# both are installed the reader app is the front of the plugin: what it shows of
# an agent's sessions needs the plugin's commands, and one copy does all the
# speaking (the owner, 2026-12-14). A Mac with only one of the two keeps its
# `vc`, and removing either leaves the other working.

def recorded_plugin_root():
    try:
        with open(PLUGIN_ROOT_FILE, "r", encoding="utf-8") as handle:
            return handle.read().strip() or None
    except OSError:
        return None


def record_plugin_root(root):
    """Record where a plugin's code lives now. Return True when that moved."""
    if recorded_plugin_root() == root:
        return False
    ensure_dirs()
    tmp = PLUGIN_ROOT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(root)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    platforms.replace_file(tmp, PLUGIN_ROOT_FILE)
    return True


def same_folder(first, second):
    """True when two paths name the same folder, whatever links lead to it."""
    if not first or not second:
        return False
    return os.path.realpath(first) == os.path.realpath(second)


def copy_launcher(root):
    """The `vc` of a copy of the engine at `root`: bin/vc on macOS and Linux, bin/vc.cmd on Windows."""
    return os.path.join(root, "bin", "vc.cmd" if platforms.IS_WINDOWS else "vc")


def answering_root():
    """The folder whose bin/vc answers the shared `vc` command now, or None.

    The script below says the same thing; a test runs both.
    """
    root = recorded_plugin_root()
    if root and os.path.isfile(copy_launcher(root)):
        return root
    if os.path.isfile(copy_launcher(STANDALONE)):
        return STANDALONE
    return None


# Raise the number when the script changes. A copy never writes over a script
# with a higher number than its own, so an older copy cannot undo a newer one.
# Number 2: the plugin's copy answers before the standalone reader's (it was the other way round).
# Number 3: on Windows the shim starts the copy's Python with its cli.py directly, so a second cmd.exe
# never reads the arguments.
# Number 4: on Windows the shim and bin/vc-python.cmd choose VC_HOME's bundled Python before
# anything on PATH, never take the Store's alias under \WindowsApps\, and name install.ps1 when
# there is no Python at all.
# Number 5: on Windows the shim runs the chosen copy's vc_agents\cli.py when it has one (the add-on
# root's layout) and its voice_companion\cli.py otherwise, with the same interpreter.
SHIM_VERSION = 5
_SHIM = """#!/bin/sh
# vc-shim %(version)d
# Voice Companion command line, at a path that stays put. The plugin that
# recorded its folder in plugin-root answers while that folder is there; the
# folder moves with every update of the plugin. Otherwise the standalone
# reader's own copy answers.
VC_HOME=${VC_HOME:-%(home)s}
export VC_HOME
VC_LAUNCH_ROOT=$(cat "$VC_HOME/plugin-root" 2>/dev/null)
if [ -z "$VC_LAUNCH_ROOT" ] || [ ! -f "$VC_LAUNCH_ROOT/bin/vc" ]; then
    VC_LAUNCH_ROOT="$VC_HOME/engine"
fi
if [ ! -f "$VC_LAUNCH_ROOT/bin/vc" ]; then
    echo "Voice Companion is not installed here: no plugin recorded in $VC_HOME/plugin-root and no standalone reader in $VC_HOME/engine." >&2
    exit 1
fi
export VC_LAUNCH_ROOT
exec sh "$VC_LAUNCH_ROOT/bin/vc" "$@"
"""


# On Windows the shim is a batch file that starts a small Python script beside it: cmd cannot read a
# UTF-8 path (plugin-root holds one) or pass Unicode arguments safely, but Python can. The home
# folder is this file's own folder's parent, so the batch file holds no path of its own.
_SHIM_WINDOWS = """@echo off
rem vc-shim {version}
rem Voice Companion command line, at a path that stays put. The plugin that
rem recorded its folder in plugin-root answers while that folder is there; the
rem folder moves with every update of the plugin. Otherwise the standalone
rem reader's own copy answers.
setlocal
if not defined VC_HOME set "VC_HOME=%~dp0.."
if exist "%VC_HOME%\\venv\\Scripts\\python.exe" goto vc_venv
if exist "%VC_HOME%\\python\\python.exe" goto vc_bundled
set "PY="
set "PYARGS="
for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY call :vc_take "%%P"
if defined PY goto vc_run
for /f "delims=" %%P in ('where py 2^>nul') do if not defined PY call :vc_take_py "%%P"
if defined PY goto vc_run
>&2 echo voice-companion: Python was not found. Run install.ps1 to install Voice Companion with its own Python.
exit /b 127
:vc_venv
"%VC_HOME%\\venv\\Scripts\\python.exe" "%~dp0vc-shim.py" %*
exit /b %ERRORLEVEL%
:vc_bundled
"%VC_HOME%\\python\\python.exe" "%~dp0vc-shim.py" %*
exit /b %ERRORLEVEL%
:vc_run
"%PY%" %PYARGS% "%~dp0vc-shim.py" %*
exit /b %ERRORLEVEL%
:vc_take
if defined PY exit /b 0
set "VC_CAND=%~1"
if /i not "%VC_CAND%"=="%VC_CAND:\\WindowsApps\\=%" exit /b 0
set "PY=%VC_CAND%"
exit /b 0
:vc_take_py
if defined PY exit /b 0
set "VC_CAND=%~1"
if /i not "%VC_CAND%"=="%VC_CAND:\\WindowsApps\\=%" exit /b 0
"%~1" -3 -c "import sys" >nul 2>nul
if errorlevel 1 exit /b 0
set "PY=%~1"
set "PYARGS=-3"
exit /b 0
"""
_SHIM_WINDOWS_PY = """# vc-shim {version}: the shared `vc` command on Windows (started by vc.cmd beside this file).
import os
import subprocess
import sys

home = os.path.abspath(os.environ.get("VC_HOME") or os.path.join(os.path.expanduser("~"), ".voice-companion"))
root = None
try:
    with open(os.path.join(home, "plugin-root"), "r", encoding="utf-8") as handle:
        root = handle.read().strip() or None
except OSError:
    pass
chosen = None
for candidate in ([root] if root else []) + [os.path.join(home, "engine")]:
    if candidate and os.path.isfile(os.path.join(candidate, "bin", "vc.cmd")):
        chosen = candidate
        break
if chosen is None:
    message = ("Voice Companion is not installed here: no plugin recorded in %s\\\\plugin-root and no "
               "standalone reader in %s\\\\engine.\\n" % (home, home))
    os.write(2, message.encode("utf-8"))
    sys.exit(1)
# Run the copy's own Python with its cli.py, as bin/vc-python.cmd would choose it (this script
# was started with that interpreter): the arguments go from this Python to that one directly, without
# a second cmd.exe, which would misread the backslash-quote escaping Python writes. An add-on root
# has vc_agents\\cli.py above its vendored engine and no voice_companion\\cli.py; an engine copy has
# the latter. The add-on's CLI is preferred when the chosen root carries both.
cli = os.path.join(chosen, "vc_agents", "cli.py")
if not os.path.isfile(cli):
    cli = os.path.join(chosen, "voice_companion", "cli.py")
env = dict(os.environ, VC_LAUNCH_ROOT=chosen, VC_LAUNCHER=os.path.join(chosen, "bin", "vc.cmd"))
sys.exit(subprocess.call([sys.executable, cli] + sys.argv[1:], env=env))
"""


def shim_version(text):
    """The version a script of ours says it has; 0 for any other text."""
    found = re.search(r"^(?:#|rem) vc-shim (\d+)$", text or "", re.M | re.I)
    return int(found.group(1)) if found else 0


def ensure_cli_shim():
    """Keep `vc` where a terminal, a keyboard shortcut or a Quick Action can find it.

    The copies of the engine live in folders that move, so this small script
    in VC_HOME looks the right one up each time it runs. Return True when it
    was written.
    """
    import shlex
    helper = None
    if platforms.IS_WINDOWS:
        content = _SHIM_WINDOWS.format(version=SHIM_VERSION)
        helper_content = _SHIM_WINDOWS_PY.format(version=SHIM_VERSION)
        helper = os.path.join(os.path.dirname(CLI_SHIM), "vc-shim.py")
    else:
        content = _SHIM % {"version": SHIM_VERSION, "home": shlex.quote(VC_HOME)}
    try:
        with open(CLI_SHIM, "r", encoding="utf-8") as handle:
            current = handle.read()
    except OSError:
        current = None
    if current is not None and shim_version(current) > SHIM_VERSION:
        return False  # a newer copy wrote it; going back would undo its work
    try:
        with open(helper, "r", encoding="utf-8") as handle:
            current_helper = handle.read()
    except (OSError, TypeError):
        current_helper = None
    if current == content and (helper is None or current_helper == helper_content):
        return False
    ensure_dirs()
    os.makedirs(os.path.dirname(CLI_SHIM), mode=0o700, exist_ok=True)
    if helper is not None:
        tmp = helper + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(helper_content)
        platforms.replace_file(tmp, helper)
    tmp = CLI_SHIM + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(content)
    if not platforms.IS_WINDOWS:
        os.chmod(tmp, 0o755)
    platforms.replace_file(tmp, CLI_SHIM)
    return True


# Names Windows keeps for devices, whatever their extension: a file called CON or NUL.txt is the device.
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
                   "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"}
# Marks that NTFS refuses in a name: none of these can be part of a file's name on Windows.
_NTFS_FORBIDDEN = set('\\/:*?"<>|')


def session_key(session_id):
    """The key a session goes by in file names: letters, digits and - _ . only, safe on every file system.

    A session id is whatever a front end gives (a UUID, a name); it becomes part of file names
    under the state folder. A name Windows would refuse (a reserved device name such as CON or
    NUL, a trailing dot or space) is given a leading underscore.
    """
    raw = str(session_id or "unknown")
    safe = "".join(c if ((c.isalnum() or c in "-_.") and c not in _NTFS_FORBIDDEN) else "_" for c in raw)
    safe = safe[:128].rstrip(" .") or "unknown"
    if safe.split(".")[0].upper() in _RESERVED_NAMES:
        safe = "_" + safe
    return safe


# A Unix socket's path must fit in 104 bytes on macOS.
MAX_SOCKET_PATH = 100


def socket_file(path):
    """A path a Unix socket can be bound to, for the place it belongs.

    A long home folder would make the path too long to bind, and the voice
    would fail for no visible reason. Such a socket lives in a private folder
    in the temporary directory instead, under a name made from its real path.
    On Windows the endpoint is a file naming a loopback port and its token,
    which has no length to mind (see platforms.bind_endpoint).
    """
    if platforms.IS_WINDOWS or len(path.encode("utf-8")) <= MAX_SOCKET_PATH:
        return path
    import hashlib
    import stat
    import tempfile
    folder = os.path.join(tempfile.gettempdir(), "vc-%d" % os.getuid())
    os.makedirs(folder, mode=0o700, exist_ok=True)
    info = os.lstat(folder)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise OSError("%s is not a private folder of this user" % folder)
    return os.path.join(folder, hashlib.sha1(path.encode("utf-8")).hexdigest()[:20] + ".sock")


def socket_path(session_id):
    return socket_file(os.path.join(CONTROL_DIR, session_key(session_id) + ".sock"))


def pid_path(session_id):
    return os.path.join(CONTROL_DIR, session_key(session_id) + ".pid")


def media_path(session_id):
    return os.path.join(CONTROL_DIR, session_key(session_id) + ".media.json")


def is_disabled():
    return os.path.exists(DISABLED)


def set_disabled(value):
    ensure_dirs()
    if value:
        with open(DISABLED, "w", encoding="utf-8") as handle:
            handle.write(str(int(time.time())))
        try:
            os.chmod(DISABLED, 0o600)
        except OSError:
            pass
    else:
        try:
            os.unlink(DISABLED)
        except FileNotFoundError:
            pass


def set_current(session_id):
    """Mark the session the media keys act on. Hooks and controllers write this at once, so each
    writes through a temporary file of its own: a name they shared made one rename fail."""
    ensure_dirs()
    fd, tmp = private_temp(CURRENT)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(session_key(session_id))
        platforms.replace_file(tmp, CURRENT)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def keys_pin():
    """The session the keys were pinned to, or None (they follow the last reading)."""
    try:
        with open(KEYS_PIN, "r", encoding="utf-8") as handle:
            return handle.read().strip() or None
    except OSError:
        return None


def set_keys_pin(session_id):
    """Pin the keys to a session ("vc keys NAME"); None clears the pin (they follow the last reading)."""
    if not session_id:
        try:
            os.unlink(KEYS_PIN)
        except FileNotFoundError:
            pass
        return
    ensure_dirs()
    fd, tmp = private_temp(KEYS_PIN)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(session_key(session_id))
        platforms.replace_file(tmp, KEYS_PIN)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def current_session():
    try:
        with open(CURRENT, "r", encoding="utf-8") as handle:
            return handle.read().strip() or None
    except OSError:
        return None


def note_keys_used(now=None):
    """Remember that a media key, or a command that does what one does, was just used.

    The file's own modification time is the record: there is nothing to read or
    to parse, and a press costs one system call. cues.hint_due reads it.
    """
    now = time.time() if now is None else now
    try:
        ensure_dirs()
        os.close(os.open(KEYS_USED, os.O_WRONLY | os.O_CREAT, 0o600))
        os.utime(KEYS_USED, (now, now))
    except OSError:
        pass  # a folder that cannot be written must not stop a key


def keys_last_used():
    """When the media keys were last used, or None when they never were."""
    try:
        return os.path.getmtime(KEYS_USED)
    except OSError:
        return None


def private_temp(path):
    """Open a new file beside `path` that only the owner can read.

    Return (file descriptor, name). The name is this process's own and O_EXCL
    refuses one that already exists, which is what tempfile.mkstemp gives,
    without loading that module on every call.
    """
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    for attempt in range(100):
        name = os.path.join(directory, ".vc-%d-%d-%d" % (os.getpid(), time.time_ns(), attempt))
        try:
            return os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), name
        except FileExistsError:
            continue
    raise OSError("no temporary file name is free in %s" % directory)


def write_json(path, data):
    fd, tmp = private_temp(path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, separators=(",", ":"))
        platforms.replace_file(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def as_bool(value, default):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "on", "true", "yes"}
    return default


def load_config():
    """The settings in the file, each one checked: one that is missing or broken reads as its default."""
    data = read_json(CONFIG)
    if OLD_OTHERS_VOICE in data:
        data = _carried_over(data)
    return _checked(data)


_CARRYING = []


def _carried_over(data):
    """The settings with the one voice of other sessions of an older copy, `others_voice`, carried over, once: it becomes
    the entry of its own voice's language in `others_voices` (where that language has none yet), and the old key goes
    from the file. A voice whose language cannot be told (one that is no longer on this machine) could read no line,
    and goes without an entry. The file is written only here, and only when it had the old key."""
    if _CARRYING:  # finding a voice's language may read the settings again: they are as they were meanwhile
        return {key: value for key, value in data.items() if key != OLD_OTHERS_VOICE}
    _CARRYING.append(True)
    try:
        old = data.get(OLD_OTHERS_VOICE)
        carried = {key: value for key, value in data.items() if key != OLD_OTHERS_VOICE}
        entries = dict(data.get("others_voices") or {}) if isinstance(data.get("others_voices"), dict) else {}
        if isinstance(old, str) and old.strip() and old.strip() != "auto":
            try:
                from voice_companion import voices
                key = voices.language_key(old.strip())
            except Exception:
                key = None
            if key and key not in entries:
                entries[key] = old.strip()
            log("SETTINGS others_voice %s carried over to others_voices.%s" % (old.strip(), key or "(none: no language)"))
        carried["others_voices"] = entries
        try:
            write_json(CONFIG, carried)
        except OSError:
            pass  # read-only: carried over again at the next reading
        return carried
    finally:
        _CARRYING.pop()


def default_config():
    """Every setting at its default, a front-end's too: what an empty file reads as."""
    return _checked({})


def parse_multiple(text):
    """The multiple of the normal speed written in `text`, or None when it is not written as one.

    A multiple is a number with an x before or after it: 1.5x, 1.5×, x1.5 (a capital X will do). Written
    as a text, a number alone is words a minute (see `vc speed`) and no multiple; a number that is one already,
    as a settings file may hold it, is a multiple. The range is not checked here: see held_multiple.
    """
    if isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        try:
            value = float(text)
        except OverflowError:  # a whole number too large for a float: JSON may hold one of any length
            return None
        return value if value == value and abs(value) != float("inf") else None
    found = _MULTIPLE.match(text.strip()) if isinstance(text, str) else None
    return float(found.group(1) or found.group(2)) if found else None


def _setting_multiple(value):
    """The multiple that the value of the setting `speed` says, or None when it says none.

    That is what parse_multiple finds, except that zero or less is no multiple: a voice cannot speak at none
    of its normal speed or less. Such a value reads as the default, as a text that is no number does, and not
    as the slowest speed there is.
    """
    multiple = parse_multiple(value)
    return multiple if multiple is not None and multiple > 0 else None


def held_multiple(value):
    """A multiple held to the range there is, and to two decimals; a whole number stays a whole number."""
    value = round(min(MAX_SPEED, max(MIN_SPEED, value)), 2)
    return int(value) if value == int(value) else value


def next_speed(current, by):
    """The step of SPEED_STEPS above (`by` 1) or below (-1) the multiple `current`, or None past either end.

    A multiple that is no step, such as 1.3 or 3, goes to the step beside it in that direction.
    """
    if by > 0:
        above = [step for step in SPEED_STEPS if step > current + 1e-9]
        return above[0] if above else None
    below = [step for step in SPEED_STEPS if step < current - 1e-9]
    return below[-1] if below else None


def speech_rate(config, rate=None):
    """The speed a voice is given, in words a minute: the normal speed times the multiple, held to the range.

    `rate` is a normal speed of its own (a language's, see voices.reading_rate); the setting's `rate` is
    the normal speed when it is left out. Every place that gives a voice the speed of the setting goes
    through here, so that `vc speed 1.5x`, `vc faster` and `vc slower` reach them all.
    """
    normal = config.get("rate") if rate is None else rate
    try:
        multiple = _setting_multiple(config.get("speed", 1))
        wanted = float(normal) * (1 if multiple is None else multiple)
        return min(MAX_RATE, max(MIN_RATE, int(round(wanted))))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_CONFIG["rate"]


def _checked(data):
    result = dict(DEFAULT_CONFIG)
    for key in BOOL_KEYS:
        result[key] = as_bool(data.get(key), DEFAULT_CONFIG[key])
    try:
        rate = int(data.get("rate", DEFAULT_CONFIG["rate"]))
        result["rate"] = min(MAX_RATE, max(MIN_RATE, rate))
    except (TypeError, ValueError, OverflowError):  # 1e999 is a number to JSON
        result["rate"] = DEFAULT_CONFIG["rate"]
    # The multiple of that speed: a number, or written as one (1.5x); one that is not, or that is zero or
    # less, reads as 1.
    multiple = _setting_multiple(data.get("speed"))
    result["speed"] = DEFAULT_CONFIG["speed"] if multiple is None else held_multiple(multiple)
    voice = data.get("voice")
    if isinstance(voice, str) and voice.strip():
        result["voice"] = voice.strip()
    for key in ("voices", "others_voices"):
        per_language = data.get(key)
        result[key] = (
            {str(k): v.strip() for k, v in per_language.items() if isinstance(v, str) and v.strip()
             and v.strip() != "auto"}
            if isinstance(per_language, dict)
            else {}
        )
    # A speed for one language (see `vc config rate.es 140`): a whole number in the range of
    # the setting; one that is not reads as no speed for that language.
    per_language = data.get("rates")
    result["rates"] = {}
    if isinstance(per_language, dict):
        for language, speed in per_language.items():
            try:
                result["rates"][str(language)] = min(MAX_RATE, max(MIN_RATE, int(speed)))
            except (TypeError, ValueError, OverflowError):
                continue
    for key, (default, kind) in EXTRA_SETTINGS.items():
        if kind == "switch":
            result[key] = as_bool(data.get(key), default)
            continue
        if is_choice(kind):
            result[key] = as_choice(data.get(key), kind, as_choice(default, kind))
            continue
        if kind == PHRASES:
            result[key] = as_phrases(data.get(key)) or as_phrases(default() if callable(default) else default)
            continue
        try:
            result[key] = max(int(kind), int(data.get(key, default)))
        except (TypeError, ValueError, OverflowError):
            result[key] = default
    return result


def save_config(updates):
    """Write settings, keeping every other key of the file.

    The file is shared by every copy of the engine and every front-end, and
    this copy may not know a setting another one wrote. Dropping it would
    quietly reset it, so only the keys named here change.
    """
    data = read_json(CONFIG)
    data.update(updates)
    write_json(CONFIG, data)
    return load_config()


def log(message):
    """Append one line to the diagnostic log. Never pass reply text here."""
    try:
        ensure_dirs()
        try:
            if os.path.getsize(LOG) > MAX_LOG_BYTES:
                platforms.replace_file(LOG, LOG + ".1")
        except OSError:
            pass
        line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
        fd = os.open(LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
    except OSError:
        pass


def _pid(value):
    """A usable process id, or None. Zero and negatives address whole groups."""
    try:
        pid = int(value or 0)
    except (TypeError, ValueError):
        return None
    return pid if pid > 1 else None


def pid_alive(value):
    pid = _pid(value)
    if pid is None:
        return False
    return platforms.pid_alive(pid)


def media_helper_pid():
    """The media-key helper's process id, or None when no helper is running.

    The helper holds a lock for as long as it lives. The number in its ready
    file proves nothing by itself: after a crash it can belong to any program,
    and that program must not be sent a signal.
    """
    if platforms.IS_WINDOWS:
        return None  # the media-key helper is the Mac's and Linux's (see keyhelper.py)
    pid = _pid(read_json(MEDIA_READY).get("pid"))
    if pid is None or not pid_alive(pid):
        return None
    try:
        handle = open(MEDIA_LOCK, "a+", encoding="utf-8")
    except OSError:
        return None
    try:
        try:
            held = not platforms.try_lock(handle)
        except OSError:
            return pid  # the lock cannot be asked: taken for held, as it always was
        if held:
            return pid  # held: a helper is alive
        platforms.unlock(handle)
        return None  # nobody holds it: the number is left over
    finally:
        handle.close()


def stop_media_helper(only_root=None, wait=0.0):
    """Ask the media-key helper to stop. Return True when one was running.

    With `only_root`, a helper that runs from another copy is left alone. With
    `wait`, wait up to that many seconds for it to be gone.
    """
    pid = media_helper_pid()
    if not pid:
        return False
    if only_root and not same_folder(read_json(MEDIA_READY).get("root"), only_root):
        return False
    stopped = terminate(pid)
    deadline = time.time() + wait
    while time.time() < deadline and pid_alive(pid):
        time.sleep(0.05)
    return stopped


def terminate(value):
    """Ask one process to stop. Never signals a process group."""
    pid = _pid(value)
    if pid is None:
        return False
    return platforms.terminate_pid(pid)
