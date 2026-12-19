#!/usr/bin/env python3
"""Windows's own voices (OneCore, through Windows.Media.SpeechSynthesis) on Windows.

Windows has a built-in synthesizer with voices that need no setup: on an English Windows 11
(or the Windows Server runner) Microsoft David, Zira and Mark, and whatever voices the machine's
languages have installed. The modern voices are the OneCore ones, reached through WinRT; the
older SAPI 5 Desktop list (`System.Speech`) sees only the Desktop tokens (David and Zira Desktop
on the runner) and none of the OneCore set. Windows PowerShell 5.1, built into Windows, is the
COM/WinRT host: cmd alone cannot call WinRT. Python's standard library plays the WAV that WinRT
makes (`winsound`).

This file also runs a sentence: the engine starts one helper process per sentence (as it does
for `say`):

    python windows_voices.py --voice "Microsoft David" --rate 204 [--volume 0.6]
    python windows_voices.py --wav OUT.wav --voice "Microsoft David" --rate 204

Text arrives on standard input as UTF-8; pauses are the renderer's `[[slnc N]]` markers and are
real silences here, as in speak.py for AVFoundation voices. A sentence's words are made in one
PowerShell run, however many pauses it holds (PowerShell takes about half a second to start), and
the sentence plays as one sound. Standard library only.

`--stream` speaks a whole reading through one helper, as speak.py --stream does for a Siri voice: the
engine feeds a JSON line per chunk (`text`, `rate`, `volume`), the helper reports `began` when a
chunk's words begin and `spoke` when it has said them, and one PowerShell worker keeps the voice
loaded for the reading. The next chunk is made while the current one plays, so a reading does not
wait for PowerShell to start between its sentences. `{"end": true}` says no more chunks are coming,
and `{"stop": true}` ends the stream after the chunk being said, a chunk whose words have not begun
not said (Windows has no signal for that; its input is still open then). `--stream` reads chunks as
they come, so its input is never read to the end first.
"""
import argparse
import base64
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "windows_voices.ps1")
POWERSHELL = "powershell.exe"
# Measured on the Windows runner at SpeakingRate 1.0: a 16-word sentence took 5.01 s (David),
# 5.13 s (Zira) and 4.73 s (Mark), so 1.0 is about 192 words a minute. SpeakingRate is linear.
SPEAKING_RATE_PER_WPM = 192.0
MIN_SPEAKING_RATE = 0.5
MAX_SPEAKING_RATE = 6.0
PAUSE_RE = re.compile(r"\[\[slnc (\d+)\]\]")
MAX_PAUSE_MS = 5000
# A helper's own temporary folder. Pause and stop end a sentence's helper at once, so the folder,
# with the sentence in it as sound, stays behind; the next helper removes those older than this.
FOLDER_PREFIX = "vc-windows-voice-"
STALE_SECONDS = 600
LIVE_MARKER = ".vc-live"  # this reading is still using its sound folder; refreshed as chunks are consumed
# How long a request to the worker may take, and how long the worker may take to load the voice.
WORKER_TIMEOUT = 120.0
WORKER_READY_SECONDS = 60.0


def speaking_rate(words_per_minute):
    """The WinRT SpeakingRate (0.5..6.0) for a speed in words a minute, as the engine's rate is given."""
    try:
        wpm = float(words_per_minute)
    except (TypeError, ValueError):
        wpm = 204.0
    return max(MIN_SPEAKING_RATE, min(MAX_SPEAKING_RATE, wpm / SPEAKING_RATE_PER_WPM))


def segments(text):
    """Yield ('text', piece) and ('pause', milliseconds) pieces in order (the renderer's [[slnc N]])."""
    position = 0
    for match in PAUSE_RE.finditer(text or ""):
        before = text[position:match.start()]
        if before:
            yield "text", before
        yield "pause", min(MAX_PAUSE_MS, int(match.group(1)))
        position = match.end()
    tail = (text or "")[position:]
    if tail:
        yield "text", tail


def parse_listing(output):
    """(voices, default name) from the lines the PowerShell helper prints.

    Each voice is {"name": DisplayName, "language": BCP-47 tag, "gender": gender}.
    """
    voices, default = [], None
    for line in (output or "").splitlines():
        parts = line.strip().split("|")
        if parts[0] == "VOICE" and len(parts) >= 4 and parts[1] and parts[2]:
            voices.append({"name": parts[1], "language": parts[2], "gender": parts[3]})
        elif parts[0] == "DEFAULT" and len(parts) >= 2 and parts[1]:
            default = parts[1]
    return voices, default


def _run(arguments, timeout=60):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        [POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", SCRIPT]
        + list(arguments),
        stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, creationflags=flags)


def list_voices(timeout=20):
    """(voices, default name): the installed OneCore voices, asked of WinRT through PowerShell."""
    done = _run(["-Action", "list"], timeout=timeout)
    if done.returncode != 0:
        message = (done.stderr or done.stdout or b"").decode("utf-8", "replace").strip()
        raise OSError(message or "Windows's voices could not be listed")
    return parse_listing(done.stdout.decode("utf-8-sig", "replace"))  # utf-8-sig: a byte order mark, if PowerShell wrote one


def clean_stale(folder=None, now=None):
    """Remove folders left by helpers ended mid-sentence once STALE_SECONDS old. A stream keeps a
    marker file fresh as it consumes chunks; files the prefetcher writes beside it cannot make a
    live reading look stale (nor can the marker hide the age of a folder whose helper died)."""
    folder = folder or tempfile.gettempdir()
    now = time.time() if now is None else now
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if not name.startswith(FOLDER_PREFIX):
            continue
        path = os.path.join(folder, name)
        try:
            marker = os.path.join(path, LIVE_MARKER)
            stamp = os.path.getmtime(marker) if os.path.exists(marker) else os.path.getmtime(path)
            if now - stamp > STALE_SECONDS and os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            continue


def touch_folder(folder):
    """Mark a live reading's sound folder as still in use, so clean_stale leaves it alone.

    The mark is a file of its own: the directory's mtime also moves when the prefetcher makes a
    new WAV, which can be behind a test clock or another helper's clock and must not decide this.
    """
    now = time.time()
    try:
        with open(os.path.join(folder, LIVE_MARKER), "ab"):
            pass
        os.utime(os.path.join(folder, LIVE_MARKER), (now, now))
    except OSError:
        pass


def _synthesize_all(voice, texts, folder, rate=204, volume=1.0):
    """Write each of `texts`, spoken by the Windows voice `voice`, to a WAV file in `folder`, all in one
    PowerShell run. Return the files' paths, in the order of the texts."""
    if sys.platform != "win32":
        raise RuntimeError("Windows's own voices are only on Windows")
    paths = []
    for index, text in enumerate(texts):
        base = os.path.join(folder, "%03d" % index)
        with open(base + ".txt", "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        paths.append(base + ".wav")
    done = _run(["-Action", "synthesize", "-Voice", voice, "-Rate", "%.4f" % speaking_rate(rate),
                 "-Volume", "%.4f" % max(0.0, min(1.0, float(volume))), "-Folder", folder], timeout=120)
    if done.returncode != 0:
        message = (done.stderr or done.stdout or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(message or "Windows voice %s could not speak" % voice)
    if not all(os.path.isfile(path) for path in paths):
        raise RuntimeError("Windows voice %s made no sound for part of the text" % voice)
    return paths


def synthesize(voice, text, path, rate=204, volume=1.0):
    """Write `text` spoken by the Windows voice `voice` to the WAV file `path`. Return `path`."""
    if sys.platform != "win32":
        raise RuntimeError("Windows's own voices are only on Windows")
    if not (text or "").strip():
        raise ValueError("there is no text to speak")
    with tempfile.TemporaryDirectory(prefix=FOLDER_PREFIX) as folder:
        shutil.copyfile(_synthesize_all(voice, [text], folder, rate, volume)[0], path)
    return path


def join(parts, path):
    """Write `parts` in order to one WAV file at `path`: ("wav", a WAV file) or ("pause", milliseconds of
    silence). Return its length in seconds. The files must share one format, as one voice's do."""
    fmt, pieces = None, []
    for kind, value in parts:
        if kind != "wav":
            pieces.append(max(0, int(value)))
            continue
        with wave.open(value, "rb") as source:
            here = (source.getnchannels(), source.getsampwidth(), source.getframerate())
            if fmt is not None and here != fmt:
                raise ValueError("the parts of a sentence differ in format: %s and %s" % (fmt, here))
            fmt = here
            pieces.append(source.readframes(source.getnframes()))
    if fmt is None:
        raise ValueError("there is no sound to join")
    channels, width, rate = fmt
    silence = b"\x80" if width == 1 else b"\x00"
    frames = 0
    with wave.open(path, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(width)
        out.setframerate(rate)
        for piece in pieces:
            if isinstance(piece, int):
                count = rate * piece // 1000
                out.writeframes(silence * (count * width * channels))
            else:
                count = len(piece) // (width * channels)
                out.writeframes(piece)
            frames += count
    return frames / float(rate)


def render(voice, text, path, rate=204, volume=1.0):
    """Write the sentence to one WAV file at `path`: its words made in one PowerShell run, each pause marker
    as silence of its length. Return the seconds of sound, or None when the text holds only pauses (nothing
    is written then)."""
    pieces = _pieces(text)
    texts = [value for kind, value in pieces if kind == "text"]
    if not texts:
        return None
    with tempfile.TemporaryDirectory(prefix=FOLDER_PREFIX) as folder:
        made = iter(_synthesize_all(voice, texts, folder, rate, volume))
        return join([("wav", next(made)) if kind == "text" else (kind, value) for kind, value in pieces], path)


def _pieces(text):
    """The ('text'|'pause', value) pieces of a chunk, its text trimmed and empty text left out, as render makes them."""
    pieces = [(kind, value.strip() if kind == "text" else value) for kind, value in segments(text)]
    return [(kind, value) for kind, value in pieces if value or kind == "pause"]


def _play(wav, play=None):
    """Play one WAV file, or hand it to `play` (a proof's own sink instead of a speaker)."""
    if play is not None:
        play(wav)
        return
    import winsound
    try:
        winsound.PlaySound(wav, winsound.SND_FILENAME)
    except RuntimeError as error:
        raise RuntimeError("could not play the sound (%s)" % error)


def _source_lines(source):
    """Yield the lines of `source` as bytes, reading its file descriptor directly where it has one.

    A daemon thread blocked in a buffered read keeps that reader's lock at interpreter shutdown,
    which Windows Python turns into a fatal error (`_enter_buffered_busy`). Reading the descriptor
    with os.read avoids it; a file-like without one (a test's BytesIO) is read line by line.
    """
    try:
        fd = source.fileno()
    except (AttributeError, OSError, ValueError):
        fd = None
    if fd is None:
        while True:
            line = source.readline()
            if not line:
                return
            yield line
    buffer = b""
    while True:
        piece = os.read(fd, 4096)
        if not piece:
            break
        buffer += piece
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            yield line
    if buffer:
        yield buffer


def _raw_lines(stream):
    """Lines from a pipe read by its descriptor, so a daemon reader never holds a buffered reader's lock."""
    try:
        fd = stream.fileno()
    except (AttributeError, OSError, ValueError):
        return
    buffer = b""
    while True:
        try:
            piece = os.read(fd, 4096)
        except OSError:
            break
        if not piece:
            break
        buffer += piece
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            yield line
    if buffer:
        yield buffer


def _hold_job(proc):
    """Put `proc` in a Windows job that ends its processes when this helper process ends.

    The controller ends the helper with TerminateProcess when a reading is cut, is paused or is
    replaced, so the helper's own cleanup does not run then. The job's last handle closes with the
    helper and the worker in it ends too, so no PowerShell process is left behind for a reading
    that is over (see Worker). Return (kernel32, handle), or None where a job cannot be made: the
    worker then ends on its own when its input closes. Only Windows has job objects.
    """
    try:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Io(ctypes.Structure):
            _fields_ = [("ReadOperationCount", ctypes.c_uint64), ("WriteOperationCount", ctypes.c_uint64),
                        ("OtherOperationCount", ctypes.c_uint64), ("ReadTransferCount", ctypes.c_uint64),
                        ("WriteTransferCount", ctypes.c_uint64), ("OtherTransferCount", ctypes.c_uint64)]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", Io),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        if ok:
            ok = kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(int(proc._handle)))
        if not ok:
            kernel32.CloseHandle(job)
            return None
        return kernel32, job
    except Exception:
        return None


def speak_text(voice, text, rate=204, volume=1.0):
    """Speak `text` aloud as one sound, pause markers as silences. Blocks until it has finished."""
    with tempfile.TemporaryDirectory(prefix=FOLDER_PREFIX) as folder:
        wav = os.path.join(folder, "sentence.wav")
        if render(voice, text, wav, rate, volume) is None:
            time.sleep(sum(value for kind, value in segments(text) if kind == "pause") / 1000.0)
            return 0
        _play(wav)
    return 0


class Worker:
    """One PowerShell process that keeps a Windows voice loaded for a reading (see `serve` in the .ps1).

    It is started once per reading. Requests go to its standard input as `REQ <base64 of a JSON
    request>` lines, one at a time; it answers `OK <id>` once the WAV file named in the request is
    written, or `ERR <id> <base64 message>` when it could not make the sound. The request carries
    plain UTF-8 text and paths, so no console code page is involved.
    """

    def __init__(self, voice):
        if sys.platform != "win32":
            raise RuntimeError("Windows's own voices are only on Windows")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            [POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", SCRIPT, "-Action", "serve", "-Voice", voice],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
        # Held open here: when the helper ends, even by TerminateProcess, the job closes and the
        # worker in it ends (see _hold_job). Closing it in close() ends the worker too.
        self._job = _hold_job(self.proc)
        self.next_id = 0
        self.lines = queue.Queue()
        self.errors = []
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_out(self):
        try:
            for line in _raw_lines(self.proc.stdout):
                self.lines.put(line + b"\n")
        except (OSError, ValueError):
            pass
        finally:
            self.lines.put(None)

    def _read_err(self):
        try:
            for line in _raw_lines(self.proc.stderr):
                if len(self.errors) < 40:
                    self.errors.append(line.decode("utf-8", "replace").rstrip())
        except (OSError, ValueError):
            pass

    def why(self):
        """What the worker said on its error stream, or that it stopped, for a failure's message."""
        text = " ".join(part for part in self.errors if part).strip()
        return text or "the Windows voice worker stopped"

    def _line(self, timeout):
        try:
            line = self.lines.get(timeout=max(0.0, timeout))
        except queue.Empty:
            raise RuntimeError("the Windows voice worker did not answer in %d s" % int(timeout))
        if line is None:
            raise RuntimeError(self.why())
        return line.decode("utf-8", "replace").strip()

    def ready(self, timeout=WORKER_READY_SECONDS):
        """Wait until the worker has loaded the chosen voice: it says READY once it has."""
        deadline = time.monotonic() + timeout
        while True:
            line = self._line(deadline - time.monotonic())
            if line == "READY":
                return
            if line.startswith("ERR "):
                raise RuntimeError(self.why())

    def synthesize(self, text, path, rate=204, volume=1.0):
        """Write `text`, at `rate` words a minute and `volume` 0..1, to the WAV file `path`."""
        number = self.next_id
        self.next_id += 1
        request = {"id": number, "text": text, "wav": path,
                   "rate": speaking_rate(rate), "volume": max(0.0, min(1.0, float(volume)))}
        payload = base64.b64encode(json.dumps(request, ensure_ascii=False).encode("utf-8")).decode("ascii")
        try:
            self.proc.stdin.write(("REQ " + payload + "\n").encode("ascii"))
            self.proc.stdin.flush()
        except (OSError, ValueError) as error:
            raise RuntimeError("the Windows voice worker stopped: %s" % error)
        deadline = time.monotonic() + WORKER_TIMEOUT
        while True:
            line = self._line(deadline - time.monotonic())
            parts = line.split(" ", 2)
            if len(parts) < 2 or parts[1] != str(number):
                continue  # READY, or a line that is not this request's answer
            if parts[0] == "OK":
                if not os.path.isfile(path):
                    raise RuntimeError("Windows voice made no sound for part of the text")
                return path
            if parts[0] == "ERR":
                message = ""
                if len(parts) >= 3:
                    try:
                        message = base64.b64decode(parts[2]).decode("utf-8", "replace")
                    except (ValueError, TypeError):
                        message = parts[2]
                raise RuntimeError(message or "Windows voice could not speak")

    def close(self, abort=False):
        """Let the worker end, or stop it at once when the reading itself is being cut or has failed."""
        try:
            if self.proc.stdin is not None and not self.proc.stdin.closed:
                self.proc.stdin.close()
        except OSError:
            pass
        if abort:
            try:
                self.proc.terminate()
            except OSError:
                pass
        try:
            self.proc.wait(timeout=2 if abort else 5)
        except subprocess.TimeoutExpired:
            try:
                self.proc.kill()
                self.proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                if stream is not None and not stream.closed:
                    stream.close()
            except (OSError, ValueError):
                pass
        job, self._job = self._job, None
        if job is not None:
            try:
                job[0].CloseHandle(job[1])  # the worker has ended; a straggler in the job ends with this
            except Exception:
                pass


def _wait_unless_stopped(state, flags, milliseconds):
    """Wait out a chunk's leading silence, waking often; True when an ask to stop came meanwhile."""
    deadline = time.monotonic() + max(0, milliseconds) / 1000.0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.02, remaining))
        with state:
            if flags["stopped"]:
                return True


def stream(voice, rate=204, volume=1.0, source=None, output=None, play=None, worker_factory=None):
    """Speak a reading through one helper process, the chunks as JSON lines on `source`.

    The protocol is speak.py --stream's: each chunk is `{"text", "rate", "volume"}`; the helper
    prints `began` when a chunk's words begin and `spoke` when it has said them. One PowerShell
    worker keeps the voice loaded (see Worker) and makes the next chunk while the current one
    plays, so no chunk waits for PowerShell to start. `{"end": true}` says no more chunks are
    coming; `{"stop": true}` asks to stop after the chunk being said, a chunk whose words have not
    begun not said (Windows has no SIGINFO); the end of the input means the same as `end`. The
    silence before a chunk's first words is waited out here, not made into sound, so an ask to
    stop cuts it short and the chunk is neither said nor reported, as speak.py does: the sound
    written for a chunk starts at its first word. A chunk that holds only pauses is silence,
    reported `spoke` without `began`, as speak.py does. `play` may take each chunk's WAV instead
    of playing it, and `worker_factory` may stand in for Worker.
    """
    source = source if source is not None else sys.stdin.buffer
    output = output if output is not None else sys.stdout
    worker_factory = worker_factory or Worker
    folder = tempfile.mkdtemp(prefix=FOLDER_PREFIX)
    chunks = []
    ready = {}  # chunk index -> (WAV path, or None for silence, milliseconds of silence before it)
    state = threading.Condition()
    flags = {"ended": False, "stopped": False, "failure": None}
    holder = {}

    def read_source():
        try:
            for line in _source_lines(source):
                if isinstance(line, bytes):
                    line = line.decode("utf-8", "replace")
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(item, dict):
                    continue
                with state:
                    if item.get("stop"):
                        flags["stopped"] = True
                    elif item.get("end"):
                        flags["ended"] = True
                    elif isinstance(item.get("text"), str):
                        chunks.append(item)
                    state.notify_all()
        except (OSError, ValueError):
            pass
        finally:
            with state:
                flags["ended"] = True
                state.notify_all()

    def synthesize():
        worker = None
        index = 0
        try:
            while True:
                with state:
                    while index >= len(chunks) and not flags["ended"] and not flags["stopped"]:
                        state.wait(0.05)
                    if flags["stopped"] or index >= len(chunks):
                        return
                    chunk = chunks[index]
                pieces = _pieces(chunk.get("text") or "")
                first = 0
                while first < len(pieces) and pieces[first][0] == "pause":
                    first += 1  # the silence before the first word: waited out in the main thread, cuttable
                lead = sum(value for kind, value in pieces[:first])
                rest = pieces[first:]
                chunk_rate = chunk.get("rate")
                chunk_volume = chunk.get("volume")
                chunk_rate = rate if chunk_rate is None else chunk_rate
                chunk_volume = volume if chunk_volume is None else chunk_volume
                wav = os.path.join(folder, "%03d.wav" % index)
                made = []
                for position, (kind, value) in enumerate(rest):
                    if kind == "pause":
                        made.append(("pause", value))
                        continue
                    if worker is None:
                        worker = worker_factory(voice)
                        holder["worker"] = worker
                        worker.ready()
                    part = os.path.join(folder, "%03d-%03d.wav" % (index, position))
                    worker.synthesize(value, part, chunk_rate, chunk_volume)
                    made.append(("wav", part))
                if any(kind == "text" for kind, _value in rest):
                    join(made, wav)
                    result = (wav, lead)
                else:
                    result = (None, lead)
                with state:
                    ready[index] = result
                    state.notify_all()
                index += 1
        except Exception as error:
            with state:
                flags["failure"] = error
                state.notify_all()

    threading.Thread(target=read_source, daemon=True).start()
    maker = threading.Thread(target=synthesize, daemon=True)
    maker.start()
    index = 0
    completed = False
    try:
        while True:
            with state:
                while (index not in ready and flags["failure"] is None and not flags["stopped"]
                       and not (flags["ended"] and index >= len(chunks))):
                    state.wait(0.05)
                if flags["stopped"]:
                    break
                if index not in ready:
                    if flags["failure"] is not None:
                        raise flags["failure"]  # a chunk that was ready before the failure has been said
                    break  # the input ended with nothing more fed
                wav, lead = ready.pop(index)
            # The silence before a chunk's words is not sound yet: asked to stop in it, the chunk
            # is neither said nor reported.
            if lead > 0 and _wait_unless_stopped(state, flags, lead):
                break
            with state:
                if flags["stopped"]:
                    break
            # Prefetching may have finished writing every chunk long ago. Keep the folder fresh while
            # this reading is still using it, so another helper's clean_stale cannot sweep it mid-reading.
            touch_folder(folder)
            if wav is None:
                pass  # silence only: waited out above, reported spoke without began
            else:
                print("began", flush=True, file=output)
                _play(wav, play)
            touch_folder(folder)
            print("spoke", flush=True, file=output)
            index += 1
        completed = index >= len(chunks) and not flags["stopped"] and flags["failure"] is None
    finally:
        with state:
            flags["stopped"] = True
            state.notify_all()
        # The maker thread owns the worker: wait until it has one or is done without one, then close
        # it. Closing it ends the worker (abort) or asks it to end after the chunk it is making; an
        # exception or an ask to stop ends it at once, so nothing is left making sound for a reading
        # that is over. The job object in Worker is the backstop when this helper is killed first.
        while True:
            worker = holder.get("worker")
            if worker is not None or not maker.is_alive():
                break
            maker.join(timeout=0.02)
        if worker is not None:
            try:
                worker.close(abort=not completed)
            except Exception:
                pass
        maker.join(timeout=5)
        later = holder.get("worker")
        if later is not None and later is not worker:
            try:
                later.close(abort=True)
            except Exception:
                pass
        shutil.rmtree(folder, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Speak with one of Windows's own voices.")
    parser.add_argument("--voice", required=True, help="the voice's display name (or its WinRT Id)")
    parser.add_argument("--rate", type=float, default=204.0, help="words a minute")
    parser.add_argument("--volume", type=float, default=1.0, help="0 to 1; quieter cues")
    parser.add_argument("--wav", help="write the text to this WAV file instead of playing it")
    parser.add_argument("--stream", action="store_true",
                        help="speak a run of JSON lines from standard input through one voice process")
    args = parser.parse_args(argv)
    clean_stale()
    try:
        if args.stream:
            if sys.platform != "win32":
                raise RuntimeError("Windows's own voices are only on Windows")
            return stream(args.voice, args.rate, args.volume)
        text = sys.stdin.buffer.read().decode("utf-8", "replace")
        if args.wav:
            if render(args.voice, text, args.wav, args.rate, args.volume) is None:
                raise ValueError("there is no text to speak")
            return 0
        return speak_text(args.voice, text, args.rate, args.volume)
    except Exception as error:  # a sentence that cannot be said fails loudly, for the controller's fallback
        sys.stderr.write("%s\n" % error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
