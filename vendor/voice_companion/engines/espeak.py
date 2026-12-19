#!/usr/bin/env python3
"""eSpeak NG, a small robotic voice, as a Voice Companion engine.

The engine is the `espeak-ng` program (or `espeak` on older systems). It needs
no model, no Python packages and no download; each sentence is made by one
process and read back as a WAV from its standard output. That is fast enough
for the server to call it for every sentence.

A voice is named by the language code eSpeak itself uses, for example
`espeak:en-us`. The sound stays at eSpeak's 22050 Hz, the rate of every voice
in the table.
"""
import array
import io
import re
import subprocess
import sys
import wave

from voice_companion import engines

SAMPLE_RATE = 22050
_ID = re.compile(r"^[A-Za-z0-9_-]+$")
MAX_SECONDS = 120.0


def _sound(data):
    """eSpeak's WAV as the mono 32-bit float samples the server plays."""
    with wave.open(io.BytesIO(data), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise RuntimeError("eSpeak made sound that is not 16-bit mono")
        if handle.getframerate() != SAMPLE_RATE:
            raise RuntimeError("eSpeak made sound at %d Hz; only %d Hz is offered." % (
                handle.getframerate(), SAMPLE_RATE))
        frames = handle.readframes(handle.getnframes())
    samples = array.array("h")
    samples.frombytes(frames)
    if sys.byteorder == "big":
        samples.byteswap()
    floats = array.array("f", (value / 32768.0 for value in samples))
    if sys.byteorder == "big":
        floats.byteswap()
    return floats.tobytes()


class ESpeak:
    sample_rate = SAMPLE_RATE
    # The program is near instant, so its parts may be long.
    phrase_chars = 400

    def __init__(self, home):
        self.home = home
        self.binary = None

    def load(self):
        self.binary = engines.espeak_binary()
        if not self.binary:
            raise RuntimeError("the espeak-ng program was not found; install it with your package manager")

    def synthesize(self, text, voice, speed, language):
        if not _ID.match(voice or ""):
            raise ValueError("eSpeak has no voice named %r" % voice)
        binary = self.binary or engines.espeak_binary()
        if not binary:
            raise RuntimeError("the espeak-ng program was not found; install it with your package manager")
        # --stdin keeps the text off the command line: a sentence that begins
        # with a dash would otherwise be read as an option.
        argv = [binary, "--stdout", "--stdin", "-v", voice, "-s", str(int(speed))]
        if binary.lower().endswith(".py"):
            argv = [sys.executable] + argv  # a stand-in for the program in the tests (VC_ESPEAK), run as Python
        done = subprocess.run(argv, input=(text or "").encode("utf-8"), capture_output=True,
                              timeout=MAX_SECONDS)
        if done.returncode != 0:
            detail = done.stderr.decode("utf-8", "replace").strip()[:200] or "exit %d" % done.returncode
            raise RuntimeError("eSpeak failed: %s" % detail)
        return _sound(done.stdout)
