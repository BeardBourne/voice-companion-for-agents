#!/usr/bin/env python3
"""Whether this machine can play sound, and what to do when it cannot.

An engine plays through PortAudio when its library and an output device are there, and
otherwise through the desktop's player, `paplay` (PulseAudio) or `pw-play` (PipeWire).
`check` tries the same two ways. Setup asks it before it downloads anything, `vc doctor`
asks it, and a reading that cannot start says why in these words. A Mac always has an
output. On Windows PortAudio comes inside the sounddevice package an engine's own
environment carries, and the check asks that environment (see _windows_sound). With no
engine installed there is no such environment yet, and the check is no blocker: the
engine's first test after it is installed proves the output.

This module needs nothing but the standard library, and runs before any engine is installed.
"""
import os
import shutil
import subprocess
import sys

CHECK_SECONDS = 10
SILENCE = b"\x00" * 2400  # 50 ms of 16-bit mono sound at 24000 samples a second
# Exit 2: no PortAudio library. 3: it does not start. 4: it has no output device. 0: it has one.
PORTAUDIO_CHECK = (
    "import ctypes, ctypes.util, sys\n"
    "name = ctypes.util.find_library('portaudio')\n"
    "if not name: sys.exit(2)\n"
    "lib = ctypes.CDLL(name)\n"
    "if lib.Pa_Initialize() != 0: sys.exit(3)\n"
    "sys.exit(0 if lib.Pa_GetDefaultOutputDevice() >= 0 else 4)\n"
)


def player():
    """The desktop's raw sound player, or None when this machine has neither."""
    return shutil.which("paplay") or shutil.which("pw-play")


def tool_name(tool):
    """The player's name as people read it: its file name, without the `.py` of a stand-in."""
    name = os.path.basename(tool)
    return name[:-3] if name.lower().endswith(".py") else name


def pipe_argv(tool, sample_rate):
    """The command that plays 16-bit mono sound that arrives on its standard input.

    A player written in Python (a stand-in named *.py) runs through the interpreter.
    """
    prefix = [sys.executable] if tool.lower().endswith(".py") else []
    if os.path.basename(tool).startswith("pw-play"):
        # PipeWire's player has no --raw, and wants a file name: - is its standard input (tried on PipeWire 1.0.5).
        return prefix + [tool, "--rate", str(sample_rate), "--channels", "1", "--format", "s16", "-"]
    return prefix + [tool, "--raw", "--format=s16le", "--rate=%d" % sample_rate, "--channels=1"]


def _plays(tool):
    """True when the player takes a moment of silence: a sound system answered it."""
    try:
        done = subprocess.run(pipe_argv(tool, 24000), input=SILENCE, capture_output=True, timeout=CHECK_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _portaudio_has_output():
    """True when PortAudio is installed and has a sound output. Asked in a process of its own: it prints on its own."""
    try:
        done = subprocess.run([sys.executable, "-c", PORTAUDIO_CHECK], capture_output=True, timeout=CHECK_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _debian_like():
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as handle:
            rows = handle.read().lower().splitlines()
    except OSError:
        return False
    names = set()
    for row in rows:
        if row.startswith(("id=", "id_like=")):
            names.update(row.split("=", 1)[1].strip("\"' ").split())
    return bool(names & {"debian", "ubuntu"})


def _fix(tool):
    if tool:
        return "Start your desktop's sound server (PulseAudio or PipeWire), then run this again."
    if _debian_like():
        return ("On Ubuntu or Debian, `sudo apt install pulseaudio-utils` gives paplay, which plays to a running "
                "sound server (PulseAudio or PipeWire). Then run this again.")
    return "Install paplay (PulseAudio) or pw-play (PipeWire) and start its sound server, then run this again."


# Run in the Python of an engine's environment (or ours): 0 an output device, 2 no sounddevice, 4 none.
WINDOWS_SOUND_CHECK = (
    "import sys\n"
    "try:\n"
    "    import sounddevice\n"
    "except Exception:\n"
    "    sys.exit(2)\n"
    "try:\n"
    "    device = sounddevice.query_devices(kind='output')\n"
    "except Exception:\n"
    "    sys.exit(4)\n"
    "sys.exit(0 if device else 4)\n"
)


def _windows_sound():
    """(ok, what, fix) on Windows, asking an engine's Python for sounddevice and an output device.

    PortAudio is not a system library here: it travels inside the sounddevice wheel that an
    engine's own environment has. eSpeak NG runs on this Python, so that one is asked last.
    Before any engine is installed there is nothing to ask; setup is not stopped, since the
    engine's own first test, after the download, proves the output.
    """
    from voice_companion import engines
    pythons = []
    have_engine = False
    for name in engines.AUTO_ENGINES + ("espeak",):
        if name == "fake" or not engines.installed(name):
            continue
        have_engine = True
        path = engines.python(name)
        if path not in pythons:
            pythons.append(path)
    if sys.executable not in pythons:
        pythons.append(sys.executable)
    missing = True
    for python in pythons:
        try:
            done = subprocess.run([python, "-c", WINDOWS_SOUND_CHECK], capture_output=True, timeout=CHECK_SECONDS)
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0:
            return True, "through PortAudio", ""
        if done.returncode == 4:
            missing = False
    if not missing:
        return (False, "No sound output was found on this machine: PortAudio has no sound output.",
                "Connect a speaker or headphones, or choose another output device, then run this again.")
    if not have_engine:
        # sounddevice arrives with an engine, so no engine means no environment whose output can be asked.
        # Setup goes on; the engine's first test after the download proves the output, as it always has.
        return True, "", ""
    return (False, "No sound output can be checked yet: sounddevice is not installed in any engine's environment.",
            "Install an engine first, then run this again.")


def check(portaudio=True):
    """(ok, what, fix): whether this machine can play sound now.

    When it can, `what` says how ("through paplay"). When it cannot, `what` says what is missing and
    `fix` what to do. `portaudio` False asks only about the desktop's player, as an engine that runs
    on the system Python must (the packages of the others bring their own way to PortAudio).
    """
    if os.environ.get("VC_ENGINE_SINK") == "null":
        return True, "", ""  # a test's sink plays nowhere
    if sys.platform == "win32":
        return _windows_sound()
    if sys.platform != "linux":
        return True, "", ""  # a Mac always has an output
    tool = player()
    if tool and _plays(tool):
        return True, "through " + tool_name(tool), ""
    if portaudio and _portaudio_has_output():
        return True, "through PortAudio", ""
    found = ("%s is installed, but no sound server answered it" % tool_name(tool) if tool
             else "there is no sound player (paplay or pw-play)")
    if portaudio:
        found += ", and PortAudio has no sound output"
    return False, "No sound output was found on this machine: %s." % found, _fix(tool)


def words(error):
    """A failure to open the sound output, in words: what a log or a user reads."""
    return "no sound output (%s: %s)" % (type(error).__name__, str(error).strip() or "no detail")
