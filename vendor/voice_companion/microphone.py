#!/usr/bin/env python3
"""Is a microphone in use? The controller holds its speech back while one is.

A voice that talks while its listener dictates, joins a call or records talks
over them, and the microphone can pick it up. So the controller asks the audio
system, a few times a second and only while something is playing, waiting or
held. It asks; it never opens a microphone, needs no permission and records
nothing. There is nothing to install: on the Mac this reads properties of
CoreAudio and libproc through ctypes, on Linux it asks PulseAudio or PipeWire
through `pactl`, and on Windows it reads the user's microphone privacy records
with the standard library's `winreg` (see WindowsReader).

Three signals say that a microphone is in use. They were measured on one Mac
(macOS 26), each with a silent watcher that logged them next to our own playback.

1. A program records: the default input device is running ('gone' on it). The
   microphone's device was running while the Claude app's dictation recorded and
   never during our own playback. Any program that opens the microphone the
   normal way, a call or a browser, shows here.

2. One device for input and output, as a headset can be: then the device runs
   whenever we speak, and the signal means nothing. The programs that record are
   listed by their own input flag instead ('prs#' and 'piri'), without the speech
   service below and without any process of ours.

3. The Mac's built-in dictation. It does not run the microphone's device. The
   service behind it, com.apple.CoreSpeech, has its input flag on, and its
   process (corespeechd) is busy: in a capture of 27 seconds it used at least
   0.03 s of CPU in every half second and none outside it.

The input flag of com.apple.CoreSpeech alone never counts. It is on for the whole
of every reading by a voice of ours (a capture of 105 seconds, and others), and
it stays on a second or two after the sound stops. A controller that took it for
a microphone would pause itself the moment it began to speak.

What cannot be told apart is a program that is only listening for a spoken wake
word, or any program that has the microphone open all the time. The first
programs found when the controller first looks are treated as background and
ignored until they have stopped once, and no hold lasts longer than HOLD_CEILING.

On Windows one signal takes the place of the three: the app records Windows keeps
for the Microphone privacy setting. An app has the microphone while the record's
LastUsedTimeStop is 0 and its LastUsedTimeStart is set; there is no process id in
a record, and any app that records counts, whatever device it opens. A record with
no start, a missing or non-numeric time, or a stop other than 0 is not in use.
"""
import collections
import ctypes
import ctypes.util
import ntpath
import os
import re
import shutil
import struct
import subprocess
import sys
import time

# How often the controller looks, while it has reason to.
POLL_SECONDS = 0.2
# A device or a program that has not been seen to record for this long has stopped.
FREE_SECONDS = 1.0
# The built-in dictation pauses between phrases, so it is over only after this long without work.
DICTATION_FREE_SECONDS = 1.5
# The service behind the built-in dictation.
DICTATION_BUNDLE = "com.apple.CoreSpeech"
# Its CPU use is read as a share of one core over stretches of at least this many
# seconds, the way the capture read it: a reading every half second. In the capture
# of a dictation the process used at least 0.03 s in every one of them, that is 0.06
# of a core, and none outside it; the threshold is half of the least seen.
DICTATION_WINDOW = 0.5
DICTATION_BUSY_SHARE = 0.03
# Busy in this many readings in a row, so that one burst of work is not a dictation.
DICTATION_POLLS = 2
# What is in use when the controller first looks is background (see Watch). The first
# look lasts this long, because the built-in dictation takes two readings of the CPU,
# a little over a second, to be recognised.
FIRST_LOOK_SECONDS = float(os.environ.get("VC_MIC_FIRST_LOOK") or "2.0")
# The first look is counted in time spent looking. When the controller stood still between two looks, busy with
# something else while looks were wanted, as one is while it prepares its first reading (three seconds on a busy
# machine), that time counts as this long at most: it used the first look up, the dictation's readings began again
# after it, and a dictation in use from the first look was taken for a person. A pause in which nothing was to be
# looked at (nothing played, waited or was held) counts whole, as before.
LOOK_STEP = 2 * POLL_SECONDS
# A microphone that is still in use after this long, with nothing about it changed, is
# background listening and not a person: Apple's speech service stayed listed for two
# minutes after one dictation, and a program such as a noise filter keeps the
# microphone open for hours. The held readings are released, the program is ignored
# until it has stopped once, and the log says so.
HOLD_CEILING = float(os.environ.get("VC_MIC_CEILING") or "600")
# Not looked at for this long, because nothing was playing or the Mac slept: what was seen before says
# nothing now.
GAP_SECONDS = 3.0
# A hold that such a gap outlived is over once nothing has been found for this long after it. The built-in
# dictation, which on a headset is the only signal, can be found again only after DICTATION_POLLS readings
# of its CPU, a second; from then on it counts as it always does, until DICTATION_FREE_SECONDS after it was
# last seen.
LAPSED_SECONDS = DICTATION_POLLS * DICTATION_WINDOW + DICTATION_FREE_SECONDS

SYSTEM_OBJECT = 1  # kAudioObjectSystemObject


def settle(key):
    """How long after it was last seen a key still counts as in use."""
    return DICTATION_FREE_SECONDS if key[0] == "dictation" else FREE_SECONDS


def describe(key):
    """A key as a short phrase for the state `vc` shows, and the log."""
    kind, name, pid = key
    if kind == "app":
        return name
    if kind == "dictation":
        return "the Mac's built-in dictation"
    if kind == "program":
        return "%s (process %d)" % (name, pid)
    return name


# What one look at the audio system found. `programs` are the (process id, bundle id)
# of the programs whose input flag is on, or None when it was not asked for. `apps` are
# the names of the apps Windows's privacy records report as using the microphone now.
Snapshot = collections.namedtuple(
    "Snapshot", "input_running same_device programs dictation_flag dictation_pid dictation_cpu apps",
    defaults=(None,))
EMPTY = Snapshot(False, False, (), False, None, None, ())


# --- the audio system ---------------------------------------------------------------

class _Address(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


class _TaskInfo(ctypes.Structure):
    """struct proc_taskinfo of libproc: the CPU times are in Mach time units."""
    _fields_ = [("virtual_size", ctypes.c_uint64), ("resident_size", ctypes.c_uint64),
                ("total_user", ctypes.c_uint64), ("total_system", ctypes.c_uint64),
                ("threads_user", ctypes.c_uint64), ("threads_system", ctypes.c_uint64),
                ("policy", ctypes.c_int32), ("faults", ctypes.c_int32), ("pageins", ctypes.c_int32),
                ("cow_faults", ctypes.c_int32), ("messages_sent", ctypes.c_int32),
                ("messages_received", ctypes.c_int32), ("syscalls_mach", ctypes.c_int32),
                ("syscalls_unix", ctypes.c_int32), ("csw", ctypes.c_int32), ("threadnum", ctypes.c_int32),
                ("numrunning", ctypes.c_int32), ("priority", ctypes.c_int32)]


class _Timebase(ctypes.Structure):
    _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]


PROC_PIDTASKINFO = 4
CF_UTF8 = 0x08000100


def _code(text):
    return struct.unpack(">I", text.encode("ascii"))[0]


class CoreAudioReader:
    """Asks CoreAudio and libproc. Every failure is "cannot tell", never an exception."""

    def __init__(self):
        self._loaded = None
        self._objects = {}  # process object -> (process id, bundle id): they do not change
        self._speech = None

    def _load(self):
        if self._loaded is not None:
            return self._loaded
        self._loaded = False
        try:
            audio = ctypes.util.find_library("CoreAudio")
            foundation = ctypes.util.find_library("CoreFoundation")
            if not audio or not foundation:
                return False
            self._audio = ctypes.CDLL(audio)
            self._foundation = ctypes.CDLL(foundation)
            self._libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
            pointer = ctypes.POINTER(_Address)
            self._audio.AudioObjectGetPropertyData.argtypes = [
                ctypes.c_uint32, pointer, ctypes.c_uint32, ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
            self._audio.AudioObjectGetPropertyData.restype = ctypes.c_int32
            self._audio.AudioObjectGetPropertyDataSize.argtypes = [
                ctypes.c_uint32, pointer, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            self._audio.AudioObjectGetPropertyDataSize.restype = ctypes.c_int32
            self._foundation.CFStringGetCString.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
            self._foundation.CFRelease.argtypes = [ctypes.c_void_p]
            self._libc.proc_pidinfo.argtypes = [
                ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
            base = _Timebase()
            self._libc.mach_timebase_info(ctypes.byref(base))
            self._nanoseconds_per_tick = base.numer / float(base.denom) if base.denom else 1.0
            self._loaded = True
        except (OSError, AttributeError, TypeError):
            self._loaded = False
        return self._loaded

    # properties of an audio object
    def _number(self, obj, selector):
        address = _Address(_code(selector), _code("glob"), 0)
        value, size = ctypes.c_uint32(0), ctypes.c_uint32(4)
        status = self._audio.AudioObjectGetPropertyData(obj, ctypes.byref(address), 0, None,
                                                        ctypes.byref(size), ctypes.byref(value))
        return value.value if status == 0 else None

    def _objects_of(self, obj, selector):
        address = _Address(_code(selector), _code("glob"), 0)
        size = ctypes.c_uint32(0)
        if self._audio.AudioObjectGetPropertyDataSize(obj, ctypes.byref(address), 0, None, ctypes.byref(size)) \
                or not size.value:
            return []
        count = size.value // 4
        found = (ctypes.c_uint32 * count)()
        if self._audio.AudioObjectGetPropertyData(obj, ctypes.byref(address), 0, None, ctypes.byref(size), found):
            return []
        return list(found)[:count]

    def _text(self, obj, selector):
        address = _Address(_code(selector), _code("glob"), 0)
        reference, size = ctypes.c_void_p(), ctypes.c_uint32(ctypes.sizeof(ctypes.c_void_p))
        if self._audio.AudioObjectGetPropertyData(obj, ctypes.byref(address), 0, None, ctypes.byref(size),
                                                  ctypes.byref(reference)) or not reference.value:
            return None
        buffer = ctypes.create_string_buffer(300)
        self._foundation.CFStringGetCString(reference, buffer, 300, CF_UTF8)
        self._foundation.CFRelease(reference)
        return buffer.value.decode("utf-8", "replace")

    def default_output(self):
        """The Mac's default sound output: its device number, or None when that cannot be read."""
        if not self._load():
            return None
        return self._number(SYSTEM_OBJECT, "dOut")

    def device_uid(self, device):
        """An audio device's UID, the same while it is the same hardware, or None when unread."""
        if not self._load() or not device:
            return None
        return self._text(device, "uid ")

    def cpu_seconds(self, pid):
        """CPU seconds a process of this user has used so far, or None when that cannot be read."""
        if not self._load():
            return None
        try:
            info = _TaskInfo()
            got = self._libc.proc_pidinfo(int(pid), PROC_PIDTASKINFO, 0, ctypes.byref(info), ctypes.sizeof(info))
        except (OSError, TypeError, ValueError, ctypes.ArgumentError):
            return None
        if got != ctypes.sizeof(info):
            return None  # another user's process, or one that is gone: no signal
        return (info.total_user + info.total_system) * self._nanoseconds_per_tick / 1e9

    def _processes(self):
        """[(object, process id, bundle id)] of the programs the audio system knows."""
        found, known = [], {}
        for obj in self._objects_of(SYSTEM_OBJECT, "prs#"):
            entry = self._objects.get(obj)
            if entry is None:
                pid, bundle = self._number(obj, "ppid"), self._text(obj, "pbid")
                entry = (pid, bundle or "")
            known[obj] = entry
            found.append((obj, entry[0], entry[1]))
        self._objects = known
        return found

    def programs(self):
        """[(process id, bundle id)] of every program whose input flag is on."""
        if not self._load():
            return []
        try:
            return [(pid, bundle) for obj, pid, bundle in self._processes()
                    if pid and self._number(obj, "piri")]
        except Exception:
            return []

    def snapshot(self, want_programs=False):
        """What the audio system says now, or None when it cannot be asked."""
        if not self._load():
            return None
        try:
            default_in = self._number(SYSTEM_OBJECT, "dIn ") or 0
            default_out = self._number(SYSTEM_OBJECT, "dOut") or 0
            running = bool(default_in and self._number(default_in, "gone"))
            same = bool(default_in and default_in == default_out)
            programs = tuple(self.programs()) if (same or want_programs) else None
            flag, pid, cpu = False, None, None
            for obj, process, bundle in self._processes():
                if bundle == DICTATION_BUNDLE and process and self._number(obj, "piri"):
                    flag = True
                    seconds = self.cpu_seconds(process)
                    if seconds is not None:
                        pid, cpu = process, seconds
                        break
                    pid = pid or process
            return Snapshot(running, same, programs, flag, pid, cpu)
        except Exception:
            return None


class NullReader:
    """Reads nothing: no microphone is ever in use. What a test gets unless it asks for more."""

    def snapshot(self, want_programs=False):
        return EMPTY

    def programs(self):
        return []


class StandInReader:
    """A microphone that is whatever a file says, for the tests (VC_MIC names the file).

    One word or phrase per line; a missing file is a quiet Mac.

        input running                    the default input device is running
        same device                      input and output are one device
        program 900 com.example.Rec      a program whose input flag is on
        app chrome.exe                   an app in Windows's microphone privacy records
        dictation flag                   the input flag of com.apple.CoreSpeech is on
        dictation busy                   and its process is using CPU (half a core)
    """

    def __init__(self, path):
        self.path = path
        self._cpu = 100.0
        self._at = None

    def _lines(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                return [line.split("#")[0].strip() for line in handle]
        except OSError:
            return []

    def programs(self):
        found = []
        for line in self._lines():
            words = line.split()
            if len(words) == 3 and words[0] == "program" and words[1].isdigit():
                found.append((int(words[1]), words[2]))
        return found

    def apps(self):
        """The names of the apps the stand-in says Windows's privacy records report as using the microphone."""
        found = []
        for line in self._lines():
            if line.lower().startswith("app "):
                name = line[4:].strip()
                if name and name not in found:
                    found.append(name)
        return found

    def snapshot(self, want_programs=False):
        lines = set(self._lines())
        now = time.time()
        busy = "dictation busy" in lines
        if self._at is not None and busy:
            self._cpu += (now - self._at) * 0.5
        self._at = now
        flag = "dictation flag" in lines or busy
        same = "same device" in lines
        return Snapshot("input running" in lines, same, tuple(self.programs()) if (same or want_programs) else None,
                        flag, 826 if flag else None, self._cpu if flag else None, tuple(self.apps()))


_PACTL_PID = re.compile(r'application\.process\.id\s*=\s*"(\d+)"')
_PACTL_NAME = re.compile(r'application\.name\s*=\s*"([^"]*)"')
_PACTL_BINARY = re.compile(r'application\.process\.binary\s*=\s*"([^"]*)"')
_PACTL_STATE = re.compile(r"^\s*State:\s*RUNNING\b", re.M)
_PACTL_CORKED = re.compile(r"^\s*Corked:\s*(yes|no)\b", re.M)
_PACTL_SOURCE = re.compile(r"^\s*Source:\s*(\d+)\s*$", re.M)


def _recording(block):
    """True for a source-output block that is recording.

    PulseAudio prints `State: RUNNING`; PipeWire's pactl prints `Corked: no`
    instead. A corked stream is open but paused, so it is not recording.
    """
    if _PACTL_STATE.search(block):
        return True
    corked = _PACTL_CORKED.search(block)
    return bool(corked and corked.group(1) == "no")


def _parse_source_outputs(text):
    """[(process id, name, source)] of the source outputs that are recording.

    `pactl list source-outputs` prints one block for each stream a program has
    open for recording, on a microphone or on any other source. `source` is the
    index of the source it records from (`Source: N`), or None when the block
    does not say. Playback streams are sink inputs and never appear here.
    """
    rows = []
    block = []
    for line in text.splitlines() + ["Source Output #end"]:
        if line.startswith("Source Output #"):
            joined = "\n".join(block)
            if block and _recording(joined):
                pid = _PACTL_PID.search(joined)
                name = _PACTL_NAME.search(joined) or _PACTL_BINARY.search(joined)
                source = _PACTL_SOURCE.search(joined)
                rows.append((int(pid.group(1)) if pid else 0,
                             name.group(1) if name else "a program",
                             int(source.group(1)) if source else None))
            block = []
        else:
            block.append(line)
    return rows


def _parse_monitors(text):
    """The indices of the sources that are the monitor of a sink, from `pactl list short sources`.

    One line for each source: its index, a tab, its name. A sink's monitor is
    named after the sink with ".monitor" at the end, by PulseAudio and by
    PipeWire's pulse server alike.
    """
    found = set()
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) >= 2 and fields[0].strip().isdigit() and fields[1].strip().endswith(".monitor"):
            found.add(int(fields[0]))
    return found


class PulseReader:
    """A microphone in use, asked of PulseAudio or PipeWire through pactl.

    A program that records from an input source (a microphone, or a virtual
    source) has a microphone in use. One that records the monitor of a sink,
    which is what the speakers play (a screen recorder that takes the system's
    sound), has not: it would otherwise silence the voice the moment it starts.
    So when something records, the sources are asked for as well, in the same
    look, to tell a monitor from an input.

    The controller looks a few times a second, and only while something is
    playing, waiting or held, so one short `pactl` call per look is what this
    costs, and a second one while a program records. A look that fails, the
    second call included, says "cannot tell", never an exception.
    """

    def __init__(self, tool=None):
        self.tool = tool or shutil.which("pactl")

    @staticmethod
    def available():
        return shutil.which("pactl") is not None

    def _ask(self, *words):
        """What `pactl WORDS...` prints, or None when it cannot be had."""
        try:
            done = subprocess.run([self.tool, *words], stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=2)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout if done.returncode == 0 else None

    def _rows(self):
        """[(process id, name)] of the programs that record from an input, or None when that cannot be told."""
        if not self.tool:
            return None
        text = self._ask("list", "source-outputs")
        if text is None:
            return None
        rows = _parse_source_outputs(text)
        if not rows:
            return []
        sources = self._ask("list", "short", "sources")
        if sources is None:
            return None
        monitors = _parse_monitors(sources)
        return [(pid, name) for pid, name, source in rows if source not in monitors]

    def programs(self):
        rows = self._rows()
        return list(rows) if rows is not None else []

    def snapshot(self, want_programs=False):
        rows = self._rows()
        if rows is None:
            return EMPTY
        return Snapshot(bool(rows), False, tuple(rows) if want_programs else None, False, None, None)


# --- Windows: what the privacy records say ------------------------------------------

# Where Windows keeps, for this user, one record for each app that has used the microphone.
# It is the store behind Settings > Privacy & security > Microphone.
CONSENT_STORE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"


def _record_int(value):
    """A registry time as a whole number, or None when it is missing or not a whole number."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _read_consent_key(key, winreg):
    """One key of the store as (times, children): its two time values and its subkeys, read the same way."""
    times = {}
    for name in ("LastUsedTimeStart", "LastUsedTimeStop"):
        try:
            times[name] = winreg.QueryValueEx(key, name)[0]
        except OSError:
            pass
    children = {}
    index = 0
    while True:
        try:
            name = winreg.EnumKey(key, index)
        except OSError:
            break
        index += 1
        try:
            child = winreg.OpenKey(key, name)
        except OSError:
            continue  # it went between the listing and now
        try:
            children[name] = _read_consent_key(child, winreg)
        finally:
            winreg.CloseKey(child)
    return times, children


def _consent_tree():
    """The microphone store as nested (times, children), or None when it cannot be read."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, CONSENT_STORE)
    except OSError:
        return None
    try:
        return _read_consent_key(key, winreg)
    except OSError:
        return None
    finally:
        winreg.CloseKey(key)


def _app_name(key_name, nonpackaged):
    """The name `vc` shows for one app of the store.

    A packaged app is known by its package family name, for example
    Microsoft.WindowsSoundRecorder_8wekyb3d8bbwe. A desktop app's key under NonPackaged is the
    path of its executable with each backslash written as '#'. It is shown by the file name:
    the key C:#Program Files#Google#Chrome#Application#chrome.exe becomes chrome.exe.
    """
    if not nonpackaged:
        return key_name
    decoded = key_name.replace("#", "\\").rstrip("\\")
    return ntpath.basename(decoded) or key_name


def _consent_rows(tree):
    """[(key name, start, stop, nonpackaged)] for every app record in a consent-store tree.

    Direct children of the store other than NonPackaged are packaged apps. Under NonPackaged a
    top-level child names the executable, and any key deeper under it belongs to that same app:
    its values may sit at the top or below.
    """
    rows = []
    _times, children = tree
    for name, node in children.items():
        if name.lower() == "nonpackaged":
            _nonpackaged_rows(node, None, rows)
        else:
            times, _children = node
            rows.append((name, _record_int(times.get("LastUsedTimeStart")),
                         _record_int(times.get("LastUsedTimeStop")), False))
    return rows


def _nonpackaged_rows(node, owner, rows):
    """Add the records of one desktop app (its top-level key names it) and of the keys below it."""
    times, children = node
    if owner is not None:
        rows.append((owner, _record_int(times.get("LastUsedTimeStart")),
                     _record_int(times.get("LastUsedTimeStop")), True))
    for name, child in children.items():
        _nonpackaged_rows(child, owner or name, rows)


class WindowsReader:
    """A microphone in use, read from Windows's own microphone privacy records.

    Windows keeps one CapabilityAccessManager record for each app of this user that has asked
    for the microphone (see CONSENT_STORE). An app has the microphone while its LastUsedTimeStop
    is 0 and its LastUsedTimeStart is set: Windows writes the stop time when the app lets the
    microphone go, and leaves it at 0 until then. The same record is what Settings > Privacy &
    security > Microphone shows as in use. A record that does not carry both times as numbers,
    with a non-zero start and a zero stop, is not in use: it could not be read.

    A packaged app's record is named by its package family name; a desktop app's by the path of
    its executable, with '#' for '\\'. There is no process id in a record, so an app is named
    without one. Only this user's session can be asked; a Windows that keeps no such store says
    "cannot tell", and then no microphone is ever reported in use.
    """

    def __init__(self, source=None):
        self.source = source or _consent_tree

    def _apps(self):
        """The names of the apps using the microphone now, or None when the store cannot be read."""
        try:
            tree = self.source()
        except Exception:
            return None
        if tree is None:
            return None
        try:
            rows = _consent_rows(tree)
        except (AttributeError, TypeError, ValueError):
            return None
        found = []
        for key_name, start, stop, nonpackaged in rows:
            if start and stop == 0:
                name = _app_name(key_name, nonpackaged)
                if name and name not in found:
                    found.append(name)
        return found

    def programs(self):
        """Windows's records name apps, not process ids: they are in `snapshot().apps`."""
        return []

    def snapshot(self, want_programs=False):
        """What the privacy records say now, or None when they cannot be read."""
        apps = self._apps()
        if apps is None:
            return None
        return Snapshot(False, False, None, False, None, None, tuple(apps))


def default_reader():
    """The real audio system; the stand-in file when VC_MIC names one; nothing under a stand-in voice."""
    path = os.environ.get("VC_MIC")
    if path:
        return StandInReader(path)
    if os.environ.get("VC_SAY"):
        return NullReader()  # a test, which must never depend on what this Mac's microphone is doing
    if sys.platform == "win32":
        return WindowsReader()
    if sys.platform != "darwin":
        # CoreAudio is macOS's; PulseAudio and PipeWire expose their streams
        # through pactl, which a desktop already has.
        return PulseReader() if PulseReader.available() else NullReader()
    return CoreAudioReader()


# --- the built-in dictation ----------------------------------------------------------

class Dictation:
    """Is the Mac's built-in dictation in progress?

    Yes when the input flag of com.apple.CoreSpeech is on and its process is busy, in
    DICTATION_POLLS readings in a row. A reading is the share of one core the process
    used since the one before, taken once DICTATION_WINDOW seconds have passed; busy
    is a share of DICTATION_BUSY_SHARE or more. The flag alone never counts, and a
    process that cannot be read is no signal. How long after it stops it still counts
    is for the Watch (DICTATION_FREE_SECONDS).
    """

    def __init__(self):
        self.mark = None  # (time, CPU seconds) of the last reading
        self.polls = 0
        self.pid = None
        self.share = 0.0

    def reset(self):
        self.mark = None
        self.polls = 0
        self.share = 0.0

    def update(self, flag, pid, cpu, now):
        if not flag or cpu is None or pid is None:
            self.reset()
            self.pid = None
            return False
        if pid != self.pid or (self.mark is not None and now - self.mark[0] > 4 * DICTATION_WINDOW):
            self.reset()  # another process, or too long since the last reading to mean anything
        self.pid = pid
        if self.mark is None:
            self.mark = (now, cpu)
        elif now - self.mark[0] >= DICTATION_WINDOW:
            self.share = (cpu - self.mark[1]) / (now - self.mark[0])
            self.mark = (now, cpu)
            self.polls = self.polls + 1 if self.share >= DICTATION_BUSY_SHARE else 0
        return self.polls >= DICTATION_POLLS


class Microphone:
    """Everything that says a microphone is in use, with what it has to remember between looks."""

    def __init__(self, reader=None, clock=time.time):
        self.reader = reader or default_reader()
        self.clock = clock
        self.dictation = Dictation()
        self.details = {}

    def look(self, own=None):
        """The keys that say a microphone is in use now: a set of (kind, name, process id).

        `own` is the set of our own process ids, or a function that gives it when it is
        needed: the programs of a device that input and output share are listed without them.
        A Windows app has no process id in its privacy record, so its key ends in 0.
        """
        now = self.clock()
        snapshot = self.reader.snapshot()
        if snapshot is None:
            return frozenset()
        keys = set()
        self.details = {"input_running": snapshot.input_running, "same_device": snapshot.same_device,
                        "dictation_flag": snapshot.dictation_flag, "apps": tuple(snapshot.apps or ())}
        for name in snapshot.apps or ():
            keys.add(("app", name, 0))
        if snapshot.same_device:
            mine = own() if callable(own) else (own or ())
            for pid, bundle in snapshot.programs or ():
                if bundle != DICTATION_BUNDLE and pid not in mine:
                    keys.add(("program", bundle or "a program", pid))
        elif snapshot.input_running:
            keys.add(("device", "a program that records", 0))
        if self.dictation.update(snapshot.dictation_flag, snapshot.dictation_pid, snapshot.dictation_cpu, now):
            keys.add(("dictation", "dictation", snapshot.dictation_pid or 0))
        self.details["dictation_share"] = round(self.dictation.share, 3)
        return frozenset(keys)

    def names(self, keys, own=None):
        """Phrases that say who has the microphone, for the state `vc` shows: the programs are asked for when needed."""
        named = []
        mine = own() if callable(own) else (own or ())
        for key in sorted(keys):
            if key[0] != "device":
                named.append(describe(key))
                continue
            programs = [(pid, bundle) for pid, bundle in self.reader.programs()
                        if bundle != DICTATION_BUNDLE and pid not in mine]
            named.extend(describe(("program", bundle or "a program", pid)) for pid, bundle in programs)
            if not programs:
                named.append("a program (Windows does not say which)" if sys.platform == "win32"
                             else "a program (macOS does not say which)")
        return named

    def reason(self, keys):
        """What to write in the log with a hold: the signals that made it, as numbers and names."""
        parts = []
        for key in sorted(keys):
            if key[0] == "app":
                parts.append("%s is using the microphone (Windows privacy records)" % describe(key))
            elif key[0] == "dictation":
                parts.append("dictation: input flag of %s on, process %d busy at %.3f of a core"
                             % (DICTATION_BUNDLE, key[2], self.dictation.share))
            elif key[0] == "program":
                parts.append("%s records (one device for input and output)" % describe(key))
            else:
                parts.append("the default input device is running")
        return "; ".join(parts)


# --- what to do with the looks ---------------------------------------------------------

class Watch:
    """Turns one look after another into holds and releases of speech.

    A key (see Microphone.look) counts as in use from the moment it is seen and
    until `settle` seconds after it was last seen, so that a flicker in the audio
    system is no release. Speech is held while any key counts. It is released when
    none does, or when the same keys have held it for HOLD_CEILING.

    What is already in use when the controller first looks (in the first
    FIRST_LOOK_SECONDS, where a standing still counts as LOOK_STEP at most) is
    background: a wake word, a filter that keeps the microphone open. It is ignored
    until it has stopped once.

    After a gap in the looks (GAP_SECONDS), what was seen before is forgotten. A
    hold that was on then ends once nothing has been seen for LAPSED_SECONDS from
    the first look after the gap, unless a look finds a microphone in use.
    """

    def __init__(self, ceiling=None, gap=GAP_SECONDS):
        self.ceiling = HOLD_CEILING if ceiling is None else ceiling
        self.gap = gap
        self.began = None
        self.looked = 0.0  # the time spent looking since the first look (see LOOK_STEP)
        self.ignored = set()
        self.seen = {}
        self.members = frozenset()
        self.holding = False
        self.changed = 0.0
        self.last = None
        self.lapsed = None  # the first look after a gap that outlived a hold, until the hold is found or over
        self.let_go = None  # the same, for such a hold the listener overrode: what is found then is that use

    def update(self, users, now, stood_still=False):
        """Take one look. Return "hold", "free", "ceiling" or None. `stood_still`: looks were wanted since the last
        one, and the controller was busy with something else (see LOOK_STEP)."""
        users = set(users)
        if self.last is not None and now - self.last > self.gap:
            # Nothing was playing, waiting or held, so nobody looked, or the Mac slept: what was seen then
            # says nothing now. A hold that was on is not over at once, though: the built-in dictation is
            # found again only after a second of looks (Dictation starts its readings again after a gap),
            # and on a headset it is the only signal. The hold ends once nothing has been seen for
            # LAPSED_SECONDS from here, and another gap before then starts that wait again.
            if self.holding or self.lapsed is not None:
                self.lapsed = now
            self.seen.clear()
            self.holding = False
            self.members = frozenset()
        if self.last is not None:
            step = max(0.0, now - self.last)
            self.looked += min(step, LOOK_STEP) if stood_still else step
        self.last = now
        if self.began is None:
            self.began = now
        if self.looked < FIRST_LOOK_SECONDS:
            self.ignored |= users
        else:
            self.ignored &= users  # one that is not there has stopped once, and counts again
        if self.let_go is not None:
            if now - self.let_go < LAPSED_SECONDS:
                self.ignored |= users  # found again after the gap: the use the listener overrode (see override)
            else:
                self.let_go = None
        for key in users - self.ignored:
            self.seen[key] = now
        for key in [key for key, at in self.seen.items() if now - at >= settle(key)]:
            del self.seen[key]
        active = frozenset(self.seen)
        if active:
            self.lapsed = None
            if not self.holding:
                self.holding, self.members, self.changed = True, active, now
                return "hold"
            if active != self.members:
                self.members, self.changed = active, now
            elif now - self.changed >= self.ceiling:
                self.ignored |= set(active)
                self.seen.clear()
                self.holding, self.members = False, frozenset()
                return "ceiling"
            return None
        if self.holding:
            self.holding, self.members = False, frozenset()
            return "free"
        if self.lapsed is not None and now - self.lapsed >= LAPSED_SECONDS:
            self.lapsed = None  # nothing was found for that long after the gap: the hold it outlived is over
            return "free"
        return None

    def override(self):
        """The listener started speech over a hold: what is using the microphone now is let go, as the ceiling lets it go.

        The keys in use are ignored until they have stopped once (see `update`): they do not hold again while the
        same use goes on, however long the controller goes without a look, and a use that comes after they have
        stopped is held as ever.
        """
        self.ignored |= set(self.members)
        self.seen.clear()
        self.holding = False
        self.members = frozenset()
        if self.lapsed is not None:
            # The hold had outlived a gap in the looks, and its use is not found again yet (the built-in
            # dictation takes a second): what the looks find while it is waited for is that use, let go the same way.
            self.let_go, self.lapsed = self.lapsed, None
