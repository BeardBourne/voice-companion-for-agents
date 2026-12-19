#!/usr/bin/env python3
"""A speech engine's server: it keeps the model in memory and plays what it is told.

One server per engine. A client connects over a Unix socket, sends one request
as a line of JSON and waits for one line back. For `speak`, the answer comes
when the sound has finished. If the client goes away first, the sound stops at
once: that is how the playback controller pauses and interrupts.

The text may carry the sentence that comes next. It is synthesized while the
current one plays, so sentences follow each other without a gap. Nothing is
written to disk: text and sound live in memory, and a small cache keeps the
last few sentences so that resuming after a pause is instant.

Run with `--engine NAME`. `--selftest` loads the model, synthesizes one
sentence without playing it and exits.
"""
import argparse
import array
import collections
import json
import os
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

# Run as a file, Python puts this file's folder first on its path, ahead of the packages a model needs, so a module
# here was taken for a package of the same name: spaCy, which Kokoro's English needs, asked for `catalogue` and was
# given catalogue.py, and no Kokoro voice loaded. The folder leaves the path; only the engine's root goes on it.
_HERE = os.path.dirname(os.path.realpath(__file__))
sys.path[:] = [entry for entry in sys.path
               if not isinstance(entry, str) or os.path.realpath(entry or os.curdir) != _HERE]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from voice_companion import __version__  # noqa: E402
from voice_companion import engines  # noqa: E402
from voice_companion import microphone  # noqa: E402
from voice_companion.engines import sound  # noqa: E402
from voice_companion import platforms  # noqa: E402
from voice_companion import protocol  # noqa: E402
from voice_companion import state  # noqa: E402

PAUSE = re.compile(r"\[\[slnc (\d+)\]\]")
# The renderer marks short pauses around inline code for the system voices,
# which read flatly without them. A neural voice phrases a sentence by itself,
# and cutting the phrase there sounds chopped. So a short pause never cuts the
# phrase: where no mark stands next to it, a comma takes its place, and the
# voice's own break at the comma is the pause (about a fifth of a second; where
# it already pauses the silence is not lengthened). The placeholder's pause,
# the only audible mark of what was left out, is kept this way too.
MIN_PAUSE_MS = 400
# Marks that already give a voice its own break: a comma standing next to the
# pause needs no second one.
_ALREADY = ",;:.!?\u2026、，；：。！？"
MAX_PAUSE_MS = 5000  # whatever the text says, never stay silent longer than this
# A neural voice hurries over a dash: it leaves next to no gap where a reader
# expects a clear break, and the Mac's own voices make one. So a dash between
# two parts of a sentence ends a phrase here, with a pause of its own. The
# sound of a phrase already ends in a short silence; together they make about
# a third of a second. A dash with a figure in the word on each side of it is
# a range or a subtraction (3 -- 5), which the renderer leaves as it is: no break.
DASH = re.compile(r"\s+(?:[\u2014\u2013]|--)\s+|(?<=[^\W\d_])\u2014(?=[^\W\d_])")
DASH_PAUSE_MS = 220
FIGURE = re.compile(r"\d")
# One long sentence would be made in one go: nothing is heard until all of it
# exists, and nothing newer can be made meanwhile. Past this length a sentence
# is made part by part, cut where a clause ends. An engine that makes speech
# faster than it plays says when a longer part is still quick (see the
# backends' phrase_chars): the fewer cuts, the fewer audible joins.
LONG_PHRASE = 220
# A part shorter than this rides with its neighbour rather than being made on
# its own: a two-word fragment costs a synthesis as much as a full clause.
MIN_PART = 40
# A clause ends at a comma, a semicolon or a colon with white space after it, so
# that 12,500 and 3,5 stay whole, and at a full-width one (、，；：), which
# Japanese and Chinese write with none.
CLAUSE = re.compile(r"(?<=[,;:])\s+|(?<=[\u3001\uff0c\uff1b\uff1a])\s*")
# A Japanese, Chinese or Korean character (kana, han, hangul, the full-width
# forms) takes about as long to say as three Latin ones, so it counts three
# against LONG_PHRASE: the limit means about the same time in every script.
WIDE = re.compile(r"[\u1100-\u11ff\u2e80-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff\ufe30-\ufe4f"
                  r"\uff00-\uffef\U00020000-\U0003ffff]")
IDLE_EXIT = float(os.environ.get("VC_ENGINE_IDLE") or "900")
# A server asked to retire leaves when nothing has happened for this long. The
# gap between two sentences of one reading is far shorter.
RETIRE_QUIET = float(os.environ.get("VC_ENGINE_RETIRE_QUIET") or "3")
# An output stays open from one sentence of a reading to the next: a device
# opened and closed for every sentence ticks between them. It is closed once
# nothing has been played for this long.
PLAYER_IDLE_SECONDS = float(os.environ.get("VC_ENGINE_PLAYER_IDLE") or "5")
BLOCK_SECONDS = 0.05
MAX_CACHED = 24
MAX_ERRORS = 50
BYTES_PER_SAMPLE = 4  # mono float32
TONE = struct.pack("<f", 0.5)  # one sample of the fake engine's sound
# How often the list of sound devices is read again, so that the voice follows
# the user to the headphones they have just connected.
DEVICE_REFRESH_SECONDS = 3.0
OUTPUT_POLL_SECONDS = 0.25  # Windows: how often an open output checks for a moved default
# The latency asked of the sound output on macOS. It sets the size of the ring
# PortAudio keeps the sound in: 8192 frames at the voices' rates, about a third
# of a second. The longest the feeding thread was seen kept waiting is 20 ms
# while Piper or Kokoro made a sentence and 100 ms while Piper loaded a voice;
# a larger ring would also hold back the start of every reading. See _stream_settings.
MAC_LATENCY_SECONDS = 0.1


def _spoken_length(text):
    """The length of text as LONG_PHRASE counts it: a wide character is three."""
    return len(text) + 2 * len(WIDE.findall(text))


def _parts(phrase, limit=LONG_PHRASE):
    """Cut a long phrase where its clauses end into pieces that are quick to make.

    Each piece is the phrase as it was written; the white space at a cut is no
    piece's, and none is added where there was none. A piece under MIN_PART
    rides with the one before it (or the one after, when it stands first).
    """
    if _spoken_length(phrase) <= limit:
        return [phrase]
    spans = []
    start = end = 0  # the piece being made is phrase[start:end]
    clause = 0  # where the next clause starts
    for cut in list(CLAUSE.finditer(phrase)) + [None]:
        stop, after = (cut.start(), cut.end()) if cut else (len(phrase), len(phrase))
        if end > start and _spoken_length(phrase[start:stop]) > limit:
            spans.append([start, end])
            start = clause
        end, clause = stop, after
    if end > start:
        spans.append([start, end])
    merged = []
    for span in spans:
        if merged and _spoken_length(phrase[span[0]:span[1]].strip()) < MIN_PART:
            merged[-1][1] = span[1]
        else:
            merged.append(span)
    while len(merged) > 1 and _spoken_length(phrase[merged[0][0]:merged[0][1]].strip()) < MIN_PART:
        merged[0][1] = merged[1][1]
        del merged[1]
    return [phrase[first:last].strip() for first, last in merged]


def _halves(phrase):
    """The phrase cut at each dash between two parts of it; one between two figures is no cut.

    The phrase has single spaces only, so a word runs from one space to the next.
    """
    halves, start = [], 0
    for match in DASH.finditer(phrase):
        before = phrase[phrase.rfind(" ", 0, match.start()) + 1:match.start()]
        end = phrase.find(" ", match.end())
        after = phrase[match.end():end if end >= 0 else len(phrase)]
        if FIGURE.search(before) and FIGURE.search(after):
            continue
        halves.append(phrase[start:match.start()])
        start = match.end()
    halves.append(phrase[start:])
    return halves


def plan(text, limit=LONG_PHRASE):
    """Split rendered text into [("say", text), ("pause", milliseconds), ...]."""
    steps = []
    words = []

    def flush():
        phrase = re.sub(r"\s+", " ", " ".join(words)).strip()
        del words[:]
        halves = [half.strip() for half in _halves(phrase)]
        halves = [half for half in halves if re.search(r"\w", half)]
        for index, half in enumerate(halves):
            if index:
                steps.append(("pause", DASH_PAUSE_MS))
            if index < len(halves) - 1 and half[-1] not in ",;:.!?\u2026":
                half += ","  # more is coming: the voice keeps its tone up
            steps.extend(("say", part) for part in _parts(half, limit))

    position = 0
    for match in PAUSE.finditer(text or ""):
        words.append(text[position:match.start()])
        position = match.end()
        length = min(MAX_PAUSE_MS, int(match.group(1)))
        if length >= MIN_PAUSE_MS:
            flush()
            if steps and steps[-1][0] == "pause":
                steps[-1] = ("pause", max(steps[-1][1], length))
            else:
                steps.append(("pause", length))
        elif "".join(words).strip() and "".join(words).rstrip()[-1:] not in _ALREADY:
            # A short pause with no mark next to it: a comma stands for it, and the voice
            # breaks at the comma of its own accord.
            if words:
                words[-1] = words[-1].rstrip() + ","
            else:
                words.append(",")
    words.append((text or "")[position:])
    flush()
    while steps and steps[-1][0] == "pause":
        steps.pop()  # the next sentence brings its own pause
    return steps


def scaled(pcm, volume):
    """The sound at `volume` of its level, from 0 to 1: mono 32-bit float samples, each times it.

    Done when the sound is played, not when it is made, so that what is kept
    for a sentence serves a quiet cue and a loud sentence alike.
    """
    if volume >= 1.0 or not pcm:
        return pcm
    samples = array.array("f")
    samples.frombytes(pcm[:len(pcm) - len(pcm) % BYTES_PER_SAMPLE])
    if sys.byteorder == "big":
        samples.byteswap()  # the sound is little-endian, whatever this machine is
    factor = max(0.0, volume)
    samples = array.array("f", (value * factor + 0.0 for value in samples))  # + 0.0: no negative zero
    if sys.byteorder == "big":
        samples.byteswap()
    return samples.tobytes()


FADE_SECONDS = 0.004  # a piece joined at full amplitude ticks; four milliseconds of ramp removes it


def faded(pcm, rate):
    """The same sound with a short linear ramp at both ends, so no seam can click."""
    samples = array.array("f")
    samples.frombytes(pcm[:len(pcm) - len(pcm) % BYTES_PER_SAMPLE])
    if sys.byteorder == "big":
        samples.byteswap()  # the sound is little-endian, whatever this machine is
    edge = min(int(rate * FADE_SECONDS), len(samples) // 2)
    for i in range(edge):
        ramp = i / float(edge)
        samples[i] *= ramp
        samples[-1 - i] *= ramp
    if sys.byteorder == "big":
        samples.byteswap()
    return samples.tobytes()


# --- backends ------------------------------------------------------------------

class FakeBackend:
    """Stands in for a model in tests: a steady half-scale tone as long as the text asks for.

    Its sink plays nothing, so it is never heard; the tone lets a test see how
    loud the sound was when it reached the sink (a quiet cue is scaled down).
    """

    sample_rate = 24000

    def __init__(self):
        self.seconds_per_character = float(os.environ.get("VC_FAKE_ENGINE_CPS") or "0.01")
        self.delay = float(os.environ.get("VC_FAKE_ENGINE_DELAY") or "0")

    def load(self):
        pass

    def synthesize(self, text, voice, speed, language):
        if "BROKENENGINE" in text:
            raise RuntimeError("the test engine was asked to fail")
        if self.delay:
            time.sleep(self.delay)
        try:  # the order phrases were made in, for the tests
            path = os.path.join(engines.ENGINES_DIR, "fake.made")
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(("|" if os.path.getsize(path) else "") + text)
        except OSError:
            pass
        frames = int(self.sample_rate * len(text) * self.seconds_per_character / max(speed, 0.1))
        return TONE * frames


def make_backend(name):
    if name == "fake":
        return FakeBackend()
    if name == "kokoro":
        from voice_companion.engines import kokoro
        return kokoro.Kokoro(engines.home(name))
    if name == "piper":
        from voice_companion.engines import piper_engine
        return piper_engine.Piper(engines.home(name))
    if name == "espeak":
        from voice_companion.engines import espeak
        return espeak.ESpeak(engines.home(name))
    raise SystemExit("unknown engine: %s" % name)


# --- sound output ----------------------------------------------------------------

class _NullPlayer:
    """Plays nothing, in real time."""

    def __init__(self, sample_rate):
        self.sample_rate = sample_rate
        self.peak = 0.0  # the loudest sample it was given, for the tests

    def begin(self):
        self.peak = 0.0

    def _wait(self, seconds, stopped):
        end = time.time() + seconds
        while True:
            if stopped():
                return False
            left = end - time.time()
            if left <= 0:
                return True
            time.sleep(min(0.02, left))

    def write(self, pcm, stopped):
        samples = array.array("f")
        samples.frombytes(pcm[:len(pcm) - len(pcm) % BYTES_PER_SAMPLE])
        if samples:
            self.peak = max(self.peak, abs(max(samples, key=abs)))
        return self._wait(len(pcm) / BYTES_PER_SAMPLE / float(self.sample_rate), stopped)

    def silence(self, milliseconds, stopped):
        return self._wait(milliseconds / 1000.0, stopped)

    def finish(self, stopped=None):
        return True

    def moved(self):
        return False  # it plays nowhere, so nowhere can change

    def abort(self):
        pass

    def close(self):
        pass


class NullSink:
    """For tests and for a machine without a sound device."""

    def open(self, sample_rate, refresh=False):
        return _NullPlayer(sample_rate)


def _stream_settings(sample_rate, platform=sys.platform):
    """The blocksize and the suggested latency of a blocking output stream here.

    On macOS PortAudio keeps the sound of a blocking stream in a ring of its
    own, and the device takes it from there one bite per callback: a whole
    blocksize when one is set, else what the device asks for. When the ring
    holds less than a bite, the rest of that bite is silence. The ring's size
    comes from the latency (twice it, at least three device buffers, rounded up
    to a power of two), not from the blocksize. A half-second blocksize once met
    a ring of 8192 frames on Bluetooth headphones, and every half second the
    voice stopped for an eighth of one. So the device chooses the bite, which is
    never more than a third of the ring, and the latency sets the ring.

    Elsewhere PortAudio writes straight into the sound system's own buffer,
    with no ring of its own in between, and the settings stay as they were.
    """
    if platform == "darwin":
        return 0, MAC_LATENCY_SECONDS
    if platform == "win32":
        return 0, None  # WASAPI chooses the bite; Windows converts the rate (see _DevicePlayer)
    return int(sample_rate * 0.5), None


_core_audio = None  # the CoreAudio reader, made once when the Mac's output must be known


def _default_output_uid(module=None):
    """The identity of the machine's default output, or None elsewhere or when it cannot be read.

    On the Mac a Core Audio UID names the hardware. On Windows the Core Audio endpoint ID
    does: both stay the same when the default moves away and back, and differ when the
    user picks another output. Windows is asked directly, not through PortAudio's device
    list, which is only read again after this has noticed the move. `module` is the
    sounddevice stand-in of a test; the real Windows query does not need it.
    """
    global _core_audio
    if platforms.IS_WINDOWS:
        from voice_companion import output_windows
        endpoint = output_windows.default_output_id()
        if endpoint is not None:
            return endpoint
        return _sounddevice_output_id(module)
    if sys.platform != "darwin":
        return None
    if _core_audio is None:
        _core_audio = microphone.CoreAudioReader()
    device = _core_audio.default_output()
    return _core_audio.device_uid(device) if device else None


def _sounddevice_output_id(module):
    """A Windows fallback identity from sounddevice's list, for tests or when Core Audio cannot answer.

    PortAudio gives the default's index; the name and host API stay with the output when
    indices change after the list is read again.
    """
    if module is None:
        return None
    try:
        default = module.default.device
        index = default[1] if isinstance(default, (tuple, list)) else default
        index = int(index)
        if index < 0:
            return None
        info = module.query_devices(index)
        name = str(info.get("name") or "")
        if not name:
            return None
        hostapi = info.get("hostapi")
        try:
            host = module.query_hostapis(hostapi)
            hostname = str(host.get("name") or hostapi)
        except Exception:
            hostname = str(hostapi)
        return "win-device:%s:%s" % (hostname, name)
    except Exception:
        return None


class _DevicePlayer:
    """One open output stream, fed by a writing thread rather than a callback.

    A stream stopped and started between sentences ticks between them, however
    briefly, so this one runs from the first sentence of a reading to the last.
    The stream is opened in PortAudio's blocking mode: the frames are copied to
    the device from PortAudio's own code, so a busy Python process -- Piper
    synthesizing the next sentence holds the interpreter for tens of
    milliseconds -- can no longer stall the device. The frames wait in
    PortAudio's own buffer meanwhile, and a write that found that buffer empty
    says so, which the callback's status flags did not. The stream is closed by
    the server after a quiet spell, or at shutdown.
    """

    def __init__(self, module, sample_rate, closed=None):
        self.module = module
        self.sample_rate = sample_rate
        self.closed = closed
        self.pending = collections.deque()  # float32 arrays not yet given to PortAudio
        self.frames_pending = 0
        self.in_flight = 0  # the frames of the write PortAudio has in hand now
        self.cond = threading.Condition()
        self.most_pending = int(sample_rate * 8.0)  # a second of sound is plenty
        self.underflows = 0  # writes that found the device's buffer empty mid-piece
        self.done = False
        self.changed = threading.Event()  # the watcher noticed a different default output
        self.stop_watch = threading.Event()
        self.watch = None
        self.generation = 0  # one number per write() of a piece, so a hole inside a piece is known
        self.fed_gen = -1
        self.fed_in_gen = 0
        self.blocksize, latency = _stream_settings(sample_rate)
        options = {} if latency is None else {"latency": latency}
        if sys.platform == "win32":
            # WASAPI in shared mode, with Windows' own rate conversion: the voice's rate (22050 for
            # Piper, 24000 for Kokoro) is not the device's (usually 48000), and not every host API
            # of PortAudio converts. paWinWasapiAutoConvert, which sounddevice's WasapiSettings
            # turns on, opens the device at its own mix rate and converts to it from ours.
            settings = getattr(module, "WasapiSettings", None)
            if settings is not None:
                options["extra_settings"] = settings(auto_convert=True)
        try:
            self.stream = module.OutputStream(samplerate=sample_rate, channels=1, dtype="float32",
                                              blocksize=self.blocksize, **options)
        except Exception:
            if "extra_settings" not in options:
                raise
            # The default device is not WASAPI's, and its host API refuses WASAPI's settings: it is
            # opened as it is. A reading that cannot start is worse than one the system converts.
            options.pop("extra_settings")
            self.stream = module.OutputStream(samplerate=sample_rate, channels=1, dtype="float32",
                                              blocksize=self.blocksize, **options)
        self.stream.start()
        # `ahead`: how long a frame written to a full buffer takes to be heard.
        if self.blocksize:
            time.sleep(0.05)  # let it fill its first buffers
            ring = self.stream.write_available or self.blocksize
            # The buffer, then the block the device took last, then a moment.
            self.ahead = (ring + self.blocksize) / float(sample_rate) + 0.05
        else:
            # PortAudio counts it: the ring, the device's buffer and its latency.
            self.ahead = float(self.stream.latency)
        # The output this stream plays to, as the user's default when it opened.
        self.device = _default_output_uid(module)
        if platforms.IS_WINDOWS:
            self.watch = threading.Thread(target=self._watch_output, name="vc-output-watch", daemon=True)
            self.watch.start()
        self.writer = threading.Thread(target=self._feed, name="vc-audio-feed", daemon=True)
        self.writer.start()

    def _watch_output(self):
        """Windows: look every few hundred milliseconds while this stream is open."""
        from voice_companion import output_windows
        try:
            while not self.stop_watch.wait(OUTPUT_POLL_SECONDS):
                now = _default_output_uid(self.module)
                if now and self.device and now != self.device:
                    self.changed.set()
                    return
        finally:
            output_windows.uninitialize_thread()

    def begin(self):
        pass  # the stream never stopped

    def moved(self):
        """True once the Mac's default output is no longer the one this stream plays to.

        The way to a device that was connected after the sound started playing:
        PortAudio keeps the device it opened. The server replaces this player
        between two pieces of a reading, and the new one follows the default.
        """
        if self.changed.is_set():
            return True
        now = _default_output_uid(self.module)
        return bool(now and self.device and now != self.device)

    def _feed(self):
        """Hand queued sound to PortAudio; it plays from its own code in the background."""
        while True:
            with self.cond:
                while not self.done and not self.pending:
                    self.cond.wait(0.2)
                if self.done:
                    return
                chunk, gen = self.pending.popleft()
                self.frames_pending -= len(chunk)
                self.in_flight = len(chunk)
                self.fed_in_gen = 0 if gen != self.fed_gen else self.fed_in_gen + 1
                self.fed_gen = gen
                first = self.fed_in_gen == 0  # the first block of a piece: a pause before it is natural
                self.cond.notify_all()
            try:
                empty = self.stream.write(chunk)
            except Exception:
                # A stop, a device change, or the stream being closed under us.
                if not self.done:
                    time.sleep(0.05)  # try again with the next block
                continue
            finally:
                with self.cond:
                    self.in_flight = 0
                    self.cond.notify_all()
            if empty and not first:
                # The device wanted more sound while a piece was still being fed:
                # that is the hole that clicks. A pause between pieces is silent anyway.
                self.underflows += 1
                try:
                    with open(os.path.join(state.VC_HOME, "engine-underruns.log"), "a") as _h:
                        _h.write("%.3f blocking underflow inside a piece, block %d\n" % (time.time(), self.fed_in_gen))
                except OSError:
                    pass

    def write(self, pcm, stopped):
        step = int(self.sample_rate * BLOCK_SECONDS) * BYTES_PER_SAMPLE
        with self.cond:
            self.generation += 1
            gen = self.generation
        for offset in range(0, len(pcm), step):
            if stopped():
                return False
            block = pcm[offset:offset + step]
            if not block:
                continue
            chunk = array.array("f")
            chunk.frombytes(block)
            if sys.byteorder == "big":
                chunk.byteswap()  # the sound is little-endian, whatever this machine is
            with self.cond:
                while self.frames_pending > self.most_pending:
                    if stopped():
                        return False
                    self.cond.wait(0.05)
                self.pending.append((chunk, gen))
                self.frames_pending += len(chunk)
                self.cond.notify_all()
        return True

    def silence(self, milliseconds, stopped):
        frames = int(self.sample_rate * milliseconds / 1000.0)
        return self.write(b"\x00" * (frames * BYTES_PER_SAMPLE), stopped)

    def finish(self, stopped=None):
        """Wait until everything written has been heard. The stream stays open."""
        with self.cond:
            while self.frames_pending > 0:
                if stopped is not None and stopped():
                    return False
                self.cond.wait(0.05)
        # All of it is in PortAudio's hands now. A frame written to a full
        # buffer is heard `ahead` seconds later, and the room free in the buffer
        # is sound the device has already taken, so every look gives an end that
        # is not too early. A write still under way counts whole: it is read
        # before the room, so a write ending in between counts twice, never not
        # at all. The soonest of those ends is the truest: once the buffer is
        # empty, the later looks only add the time that has passed since.
        rate = float(self.sample_rate)
        end = None
        while True:
            if stopped is not None and stopped():
                return False
            now = time.time()
            writing = self.in_flight
            left = max(0.0, self.ahead - self.stream.write_available / rate) + writing / rate
            end = now + left if end is None else min(end, now + left)
            if now >= end:
                return True
            time.sleep(min(0.02, end - now))

    def abort(self):
        with self.cond:
            self.pending.clear()  # drops what is still waiting to be heard
            self.frames_pending = 0
            self.cond.notify_all()
        # The sound already in PortAudio's buffer would otherwise keep playing;
        # stopping discards it, and starting again keeps the stream for the next sentence.
        try:
            self.stream.abort()
            self.stream.start()
        except Exception:
            pass

    def close(self):
        self.stop_watch.set()
        with self.cond:
            self.done = True
            self.cond.notify_all()
        watch = getattr(self, "watch", None)
        if watch is not None and watch is not threading.current_thread():
            watch.join(0.5)
        writer = getattr(self, "writer", None)
        if writer is not None and writer is not threading.current_thread():
            writer.join(0.5)  # it stops once the block it is writing has been taken
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass
        if self.closed is not None:
            self.closed, done = None, self.closed
            done()


class DeviceSink:
    """The default sound output, through PortAudio, opened anew for every
    request. PortAudio remembers the devices it found when it started, so the
    list is read again now and then, while nothing plays, and at once when a
    player found the default moved: that is what lets the voice follow the
    user to another output, a headset turned on in the middle of a reading."""

    def __init__(self, module=None):
        if module is None:
            import sounddevice
            module = sounddevice
        self.module = module
        self.guard = threading.Lock()
        self.playing = 0
        self.refreshed = time.time()

    def _refresh(self):
        try:
            self.module._terminate()
            self.module._initialize()
        except Exception:
            pass  # the old list still plays
        self.refreshed = time.time()

    def _closed(self):
        with self.guard:
            self.playing -= 1

    def open(self, sample_rate, refresh=False):
        with self.guard:
            # `refresh` says a player found the default output moved, so a new
            # device may have arrived since the list was last read.
            if self.playing == 0 and (refresh or time.time() - self.refreshed > DEVICE_REFRESH_SECONDS):
                self._refresh()
            self.playing += 1
        try:
            return _DevicePlayer(self.module, sample_rate, self._closed)
        except Exception:
            self._closed()
            raise


def _pipe_tool():
    """The desktop's raw PCM player, if it has one."""
    return sound.player()


class _PipePlayer:
    """Plays raw PCM through paplay or pw-play, one sentence at a time.

    PortAudio is not installed on every Linux machine, and the desktop already
    ships a player. Killing this process stops the sound at once, which is how
    pause and interrupt reach an engine voice here. One process reads one
    request, so the server opens a new one for every sentence.
    """

    reusable = False

    def __init__(self, argv, sample_rate):
        self.sample_rate = sample_rate
        self.peak = None
        script = argv[1] if len(argv) > 1 and argv[1].lower().endswith(".py") else argv[0]
        self.name = sound.tool_name(script)
        self.stopped = False  # a player that was killed on purpose has not failed
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)

    def begin(self):
        pass  # a new process for every request: see reusable

    def _int16(self, pcm):
        """Float samples as 16-bit PCM, the one format every Linux player reads."""
        frames = len(pcm) // BYTES_PER_SAMPLE
        if not frames:
            return b""
        samples = array.array("f")
        samples.frombytes(pcm[:frames * BYTES_PER_SAMPLE])
        if sys.byteorder == "big":
            samples.byteswap()
        bucket = array.array("h", (int(max(-1.0, min(1.0, value)) * 32767) for value in samples))
        if sys.byteorder == "big":
            bucket.byteswap()
        self.peak = max((abs(value) for value in samples), default=0.0)
        return bucket.tobytes()

    def write(self, pcm, stopped):
        step = int(self.sample_rate * BLOCK_SECONDS) * BYTES_PER_SAMPLE
        for offset in range(0, len(pcm), step):
            if stopped():
                return False
            try:
                self.proc.stdin.write(self._int16(pcm[offset:offset + step]))
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError):
                return True  # the player went away; the reading goes on silently
        return True

    def silence(self, milliseconds, stopped):
        frames = int(self.sample_rate * milliseconds / 1000.0)
        return self.write(b"\x00" * (frames * BYTES_PER_SAMPLE), stopped)

    def moved(self):
        return False  # one process plays one request; the next one opens the default

    def finish(self, stopped=None):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.abort()
        if self.proc.returncode not in (0, None) and not self.stopped:
            # No sound server answered it, say: the sound went nowhere, and nobody was told.
            raise NoSound("no sound output (%s stopped with exit code %d)" % (self.name, self.proc.returncode))
        return True

    def abort(self):
        self.stopped = True
        try:
            if self.proc.poll() is None:
                self.proc.kill()
        except OSError:
            pass

    def close(self):
        self.abort()
        try:
            if self.proc.stdin is not None and not self.proc.stdin.closed:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            pass


class PipeSink:
    """Sound output through PipeWire or PulseAudio, without PortAudio."""

    def open(self, sample_rate, refresh=False):
        tool = _pipe_tool()
        if not tool:
            raise NoSound("no sound output (no sound player found: paplay for PulseAudio or pw-play for PipeWire)")
        return _PipePlayer(sound.pipe_argv(tool, sample_rate), sample_rate)


def make_sink(name):
    if name == "fake" or os.environ.get("VC_ENGINE_SINK") == "null":
        return NullSink()
    choice = os.environ.get("VC_ENGINE_SINK")
    if choice == "pipe":
        return PipeSink()
    if choice == "device":
        return DeviceSink()
    try:
        sink = DeviceSink()
        if sys.platform not in ("darwin", "win32"):
            sink.module.query_devices(kind="output")  # PortAudio may be here and have no output
        return sink
    except Exception as error:
        # PortAudio is missing, or has no output. On a Linux desktop the player is there.
        if sys.platform in ("darwin", "win32"):
            raise
        if _pipe_tool():
            return PipeSink()
        raise NoSound(sound.words(error))


# --- the server --------------------------------------------------------------------

class Failed(Exception):
    """Synthesis or playback failed; the message is for the user."""


class NoSound(Failed):
    """The sound output cannot be used: it is missing, or nothing answers it. The message says so in words."""


def _closed(conn):
    """True when the client on the other end has gone away."""
    if hasattr(conn, "is_closed"):
        return conn.is_closed()  # Windows named pipe: select and MSG_PEEK do not apply
    try:
        ready, _, _ = select.select([conn], [], [], 0)
        if not ready:
            return False
        return conn.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


class Server:
    def __init__(self, name, backend, sink):
        self.name = name
        self.backend = backend
        # How long a part may be made in one go: what the engine measured for itself (an
        # engine that makes speech faster than it plays keeps longer parts, fewer joins).
        self.phrase_chars = getattr(backend, "phrase_chars", LONG_PHRASE)
        self.sink = sink
        self.sock_path = engines.socket_path(name)
        self.cache = collections.OrderedDict()  # key -> sound
        self.waiting = {}  # key -> event set when the sound or an error is there
        self.errors = {}  # key -> message
        self.jobs = collections.deque()  # (key, text, voice, speed, language)
        self.pins = collections.Counter()  # key -> requests that need it now
        self.handling = 0  # connections taken and not yet answered
        self.wake = threading.Condition()
        self.lock = threading.Lock()
        self.loading = threading.Lock()
        self.turn = 0  # the newest speak request; an older one stops playing
        self.speaking = 0
        self.loaded = False
        self.token = None  # every request must carry it on a Windows endpoint (see platforms.bind_endpoint)
        self.player = None  # the sound output, kept from one sentence to the next
        self.player_rate = None
        self.player_lock = threading.Lock()
        self.play_lock = threading.Lock()  # one request plays at a time
        self.last_active = time.time()
        self.running = True
        self.retiring = False
        self.counts = {"spoken": 0, "synthesized": 0, "from_cache": 0, "stopped": 0, "failed": 0}
        self.level = None  # the loudest sample of the last sound played to a sink that measures it
        self.server = None
        self.lock_handle = None

    # --- setup -----------------------------------------------------------------
    def start(self):
        # A folder that cannot be written is an error to report, not another
        # server: OSError goes up to main, which logs it.
        os.makedirs(engines.ENGINES_DIR, mode=0o700, exist_ok=True)
        self.lock_handle = open(self.sock_path + ".lock", "a+", encoding="utf-8")
        try:
            os.chmod(self.sock_path + ".lock", 0o600)
        except OSError:
            pass
        try:
            if not platforms.try_lock(self.lock_handle):
                self.lock_handle.close()
                self.lock_handle = None
                return False  # another server for this engine is running
        except OSError:
            self.lock_handle.close()
            self.lock_handle = None
            return False
        try:
            os.unlink(self.sock_path)
        except OSError:
            pass
        self.server = platforms.endpoint_server(self.sock_path)
        self.token = platforms.bind_endpoint(self.server, self.sock_path)
        self.server.listen(8)
        self.server.setblocking(False)
        threading.Thread(target=self._work, daemon=True).start()
        state.log("ENGINE %s started pid=%d" % (self.name, os.getpid()))
        return True

    # --- synthesis ---------------------------------------------------------------
    def _load(self):
        """Load the model once; the first caller pays, the others wait."""
        with self.loading:
            if self.loaded:
                return
            began = time.time()
            self.backend.load()
            self.loaded = True
            state.log("ENGINE %s model loaded in %.1fs" % (self.name, time.time() - began))

    def _warm(self):
        try:
            self._load()
        except Exception as error:
            state.log("ENGINE %s could not load: %s: %s" % (self.name, type(error).__name__, str(error)[:200]))

    def _work(self):
        while self.running:
            with self.wake:
                while self.running and not self.jobs:
                    self.wake.wait(0.5)
                if not self.running:
                    return
                key, text, voice, speed, language = self.jobs.popleft()
            sound = message = None
            try:
                self._load()
                sound = self.backend.synthesize(text, voice, speed, language)
            except Exception as error:  # a model can fail in many ways; report all of them
                message = "%s: %s" % (type(error).__name__, error)
            with self.lock:
                if sound is not None:
                    self.cache[key] = sound
                    # The oldest sounds go first, but never one a request is
                    # still waiting to play.
                    excess = len(self.cache) - MAX_CACHED
                    if excess > 0:
                        for old in [k for k in self.cache if not self.pins.get(k)][:excess]:
                            del self.cache[old]
                    self.counts["synthesized"] += 1
                else:
                    self.errors[key] = message or "synthesis failed"
                    while len(self.errors) > MAX_ERRORS:
                        del self.errors[next(iter(self.errors))]
                event = self.waiting.pop(key, None)
            if event is not None:
                event.set()

    def _ask(self, phrases, voice, speed, language, urgent):
        """Make sure each phrase is, or will be, in the cache.

        Return [(key, event or None), ...]. Urgent phrases go to the front of
        the line as a block, in their own order: the first one is the first to
        be heard. Every phrase is pinned until _release.
        """
        asked, jobs = [], []
        with self.lock:
            for text in phrases:
                key = (voice, speed, language, text)
                self.pins[key] += 1
                if key in self.cache:
                    self.cache.move_to_end(key)
                    if urgent:
                        self.counts["from_cache"] += 1
                    asked.append((key, None))
                    continue
                self.errors.pop(key, None)
                event = self.waiting.get(key)
                fresh = event is None
                if fresh:
                    event = self.waiting[key] = threading.Event()
                asked.append((key, event))
                jobs.append(((key, text, voice, speed, language), fresh))
        with self.wake:
            front = []
            for job, fresh in jobs:
                if job in front:
                    continue  # the same words twice in one request
                if not fresh and job in self.jobs:
                    if not urgent:
                        continue
                    self.jobs.remove(job)  # asked for ahead of time, needed now
                elif not fresh:
                    continue  # the worker has it in hand
                if urgent:
                    front.append(job)
                else:
                    self.jobs.append(job)
            self.jobs.extendleft(reversed(front))
            self.wake.notify()
        return asked

    def _release(self, keys, stopped):
        """A request is over: its sounds may leave the cache again. When it
        was stopped, what was not started for it need not be made at all."""
        with self.wake:
            with self.lock:
                idle = set()
                for key in keys:
                    self.pins[key] -= 1
                    if self.pins[key] <= 0:
                        del self.pins[key]
                        idle.add(key)
                if not stopped or not idle:
                    return
                dropped = [job[0] for job in self.jobs if job[0] in idle]
                if not dropped:
                    return
                self.jobs = collections.deque(job for job in self.jobs if job[0] not in idle)
                for key in dropped:
                    event = self.waiting.pop(key, None)
                    if event is not None:
                        event.set()

    def _sound(self, key, event, stopped):
        """The sound for a key, waiting for it if needed. None when stopped."""
        while event is not None and not event.wait(0.05):
            if stopped():
                return None
        with self.lock:
            sound = self.cache.get(key)
            message = self.errors.get(key)
        if sound is None:
            raise Failed(message or "the sound was not made")
        return sound

    # --- speaking ------------------------------------------------------------------
    def speak(self, conn, payload):
        voice = str(payload.get("voice") or "")
        language = str(payload.get("language") or "en")
        try:
            speed = max(0.5, min(2.0, float(payload.get("speed") or 1.0)))
        except (TypeError, ValueError):
            speed = 1.0
        try:
            volume = max(0.0, min(1.0, float(1.0 if payload.get("volume") is None else payload.get("volume"))))
        except (TypeError, ValueError):
            volume = 1.0
        steps = plan(payload.get("text") or "", self.phrase_chars)
        with self.lock:
            self.turn += 1
            turn = self.turn
            self.speaking += 1
        try:
            return self._speak(conn, turn, steps, payload.get("next") or "", voice, speed, language, volume)
        finally:
            with self.lock:
                self.speaking -= 1
            self.last_active = time.time()

    def _speak(self, conn, turn, steps, upcoming, voice, speed, language, volume=1.0):
        asked = self._ask([value for kind, value in steps if kind == "say"], voice, speed, language, True)
        # Start on the sentence after this one now; it is ready when this ends.
        ahead = self._ask([value for kind, value in plan(upcoming, self.phrase_chars) if kind == "say"],
                          voice, speed, language, False)
        cut_short = True
        try:
            answer = self._play(conn, turn, steps, asked, volume)
            cut_short = not answer.get("ok")
            return answer
        finally:
            self._release([key for key, _event in asked + ahead], cut_short)

    def _player(self, rate):
        """The sound output for this request, kept from one sentence to the next.

        A device opened and closed for every sentence ticks between them, so a
        reading keeps one. An output of another rate is closed and replaced,
        and so is one the user has just moved the default away from: a headset
        turned on in the middle of a reading is heard from the next piece. The
        list of devices is read again for the new output.
        """
        with self.player_lock:
            moved = self.player is not None and self.player.moved()
            if self.player is not None and (self.player_rate != rate or moved
                                            or not getattr(self.player, "reusable", True)):
                self._drop_player_locked()
            if self.player is None:
                try:
                    self.player = self.sink.open(rate, refresh=moved)
                except NoSound:
                    raise
                except Exception as error:
                    raise NoSound(sound.words(error)) from error
                self.player_rate = rate
            self.player.begin()
            return self.player

    def _drop_player(self):
        with self.player_lock:
            self._drop_player_locked()

    def _drop_player_locked(self):
        player, self.player, self.player_rate = self.player, None, None
        if player is not None:
            player.close()

    def _play(self, conn, turn, steps, asked, volume=1.0):
        def stopped():
            return not self.running or turn != self.turn or _closed(conn)

        wanted = iter(asked)
        player = None
        with self.play_lock:
            try:
                for kind, value in steps:
                    if kind == "pause":
                        waiter = player or _NullPlayer(self.backend.sample_rate)
                        finished = waiter.silence(value, stopped)
                    else:
                        want = next(wanted)
                        sound = self._sound(want[0], want[1], stopped)
                        if sound is None:
                            finished = False
                        else:
                            if player is None or player.moved():
                                # A default the user has just changed is followed
                                # between two pieces, so no word is cut in half.
                                player = self._player(self.backend.sample_rate)
                            finished = player.write(faded(scaled(sound, volume), self.player_rate or 22050),
                                                    stopped)
                    if not finished:
                        if player is not None:
                            try:
                                player.abort()
                            except Exception:
                                pass
                        self.counts["stopped"] += 1
                        return {"ok": False, "stopped": True}
                if player is not None:
                    if not player.finish(stopped):  # heard, not closed: the next sentence follows
                        try:
                            player.abort()
                        except Exception:
                            pass
                        self.counts["stopped"] += 1
                        return {"ok": False, "stopped": True}
                    self.level = getattr(player, "peak", None)
                self.counts["spoken"] += 1
                return {"ok": True}
            except Failed as error:
                if player is not None:
                    try:
                        player.abort()
                    except Exception:
                        pass
                    self._drop_player()
                self.counts["failed"] += 1
                state.log("ENGINE %s failed: %s" % (self.name, str(error)[:200]))
                return {"ok": False, "error": str(error)}
            except Exception as error:  # the sound device can fail too
                if player is not None:
                    try:
                        player.abort()
                    except Exception:
                        pass
                    self._drop_player()
                self.counts["failed"] += 1
                state.log("ENGINE %s playback failed: %s: %s" % (self.name, type(error).__name__, str(error)[:200]))
                return {"ok": False, "error": "%s: %s" % (type(error).__name__, error)}

    # --- protocol --------------------------------------------------------------------
    def identity(self):
        """Who this server is: what a copy that finds it needs to know."""
        return {"ok": True, "engine": self.name, "protocol": protocol.ENGINE_SERVER,
                "version": __version__, "root": state.ENGINE_ROOT}

    def status(self):
        with self.lock:
            return {
                "ok": True,
                "engine": self.name,
                "protocol": protocol.ENGINE_SERVER,
                "version": __version__,
                "root": state.ENGINE_ROOT,
                "pid": os.getpid(),
                "loaded": self.loaded,
                "speaking": self.speaking > 0,
                "cached": len(self.cache),
                "queued": len(self.jobs),
                "counts": dict(self.counts),
                "level": self.level,
            }

    def handle(self, conn):
        answer = {"ok": False, "error": "bad request"}
        worked = False
        try:
            conn.settimeout(5.0)
            data = platforms.read_request(conn, first_timeout=platforms.FIRST_REQUEST_SECONDS)
            payload = json.loads(data.decode("utf-8")) if data.strip() else {}
            command = payload.get("cmd") if isinstance(payload, dict) else None
            if not platforms.authorized(payload, self.token):
                raise ValueError("unauthorized")
            if command in ("speak", "warm"):
                # Work, as opposed to somebody asking whether we are there.
                self.last_active = time.time()
                worked = True
            if command == "ping":
                answer = self.identity()
            elif command == "status":
                answer = self.status()
            elif command == "speak":
                answer = self.speak(conn, payload)
            elif command == "warm":
                # Load the model now, so the first sentence does not wait for it.
                threading.Thread(target=self._warm, daemon=True).start()
                answer = {"ok": True}
            elif command == "retire":
                self.retiring = True
                answer = {"ok": True}
            elif command == "shutdown":
                self.running = False
                answer = {"ok": True}
            else:
                answer = {"ok": False, "error": "unknown command"}
        except Exception as error:
            answer = {"ok": False, "error": str(error)}
        try:
            conn.settimeout(2.0)
            conn.sendall((json.dumps(answer) + "\n").encode("utf-8"))
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass
        if worked:
            self.last_active = time.time()
        with self.lock:
            self.handling -= 1

    def _busy(self):
        if self.loading.locked():
            return True  # the model is being loaded
        with self.lock:
            return self.speaking > 0 or bool(self.waiting)

    def serve(self):
        while self.running:
            now = time.time()
            wait = 0.25
            if (self.player is not None and self.handling == 0 and not self._busy()
                    and now - self.last_active > PLAYER_IDLE_SECONDS):
                self._drop_player()
            if self._busy():
                self.last_active = now
            elif self.handling > 0:
                # A request has just come in. See what it is before leaving:
                # look again in a moment, when its first line has been read.
                wait = 0.01
            elif self.retiring and now - self.last_active > RETIRE_QUIET:
                # Quiet for a while, so the reading is over: between two of its
                # sentences the server is idle for a moment, and must stay.
                state.log("ENGINE %s retired" % self.name)
                break
            elif IDLE_EXIT > 0 and now - self.last_active > IDLE_EXIT:
                state.log("ENGINE %s idle exit" % self.name)
                break
            try:
                conn = platforms.accept_ready(self.server, wait)
            except (OSError, ValueError):
                break
            if conn is None:
                continue
            with self.lock:
                self.handling += 1  # busy from this moment, not from the handler's first line
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()
        self.cleanup()

    def cleanup(self):
        self.running = False
        with self.play_lock:
            self._drop_player()
        with self.wake:
            self.wake.notify_all()
        for path in (self.sock_path,):
            try:
                os.unlink(path)
            except OSError:
                pass
        if self.server is not None:
            try:
                self.server.close()
            except OSError:
                pass
        if self.lock_handle is not None:
            try:
                platforms.unlock(self.lock_handle)
                self.lock_handle.close()
            except OSError:
                pass
            self.lock_handle = None


def selftest(name, voice=None):
    """Load the model and make one sentence in `voice` (the one a setup brought; None: the engine's default for
    English), without playing it."""
    backend = make_backend(name)
    began = time.time()
    backend.load()
    loaded = time.time()
    voice = voice or (engines.default_voice(name, "en") or ":").split(":", 1)[1]
    sound = backend.synthesize("Voice Companion is ready.", voice, 1.0, "en")
    seconds = len(sound) / BYTES_PER_SAMPLE / float(backend.sample_rate)
    if seconds < 0.3:
        print("selftest failed: no sound was made")
        return 1
    made = time.time()
    # The way out matters as much as the model: open the sound output and
    # play a moment of silence through it.
    try:
        player = make_sink(name).open(backend.sample_rate)
        try:
            player.silence(60, lambda: False)
            player.finish()
        finally:
            player.close()
    except Exception as error:
        print("selftest failed: %s" % (error if isinstance(error, NoSound) else sound.words(error)))
        return 1
    print("ok: loaded in %.1fs, %.1fs of sound in %.1fs" % (loaded - began, seconds, made - loaded))
    return 0


def main():
    platforms.utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True)
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--warm", action="store_true", help="load the model right away")
    parser.add_argument("--voice", default=None, help="for --selftest: the voice to try, as the engine names it")
    args = parser.parse_args()
    if args.selftest:
        return selftest(args.engine, args.voice)
    try:
        server = Server(args.engine, make_backend(args.engine), make_sink(args.engine))
        if not server.start():
            return 0  # another server for this engine is running
    except Exception as error:
        # Whoever started us waits for a socket that will never come; say why.
        title = engines.ENGINES.get(args.engine, {}).get("title", args.engine)
        why = str(error) if isinstance(error, NoSound) else "%s: %s" % (type(error).__name__, error)
        state.log("ENGINE %s could not start: %s" % (args.engine, why[:200]))
        print("The %s engine could not start: %s" % (title, why), file=sys.stderr)
        return 1
    if args.warm:
        threading.Thread(target=server._warm, daemon=True).start()

    def stop(_signum, _frame):
        server.running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        server.serve()
    finally:
        server.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
