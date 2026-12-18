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
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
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
    """Remove the folders of helpers that were ended in the middle of a sentence, once STALE_SECONDS old:
    no sentence takes that long, so no helper that still runs loses its folder."""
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
            if now - os.path.getmtime(path) > STALE_SECONDS and os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            continue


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
    pieces = [(kind, value.strip() if kind == "text" else value) for kind, value in segments(text)]
    pieces = [(kind, value) for kind, value in pieces if value or kind == "pause"]
    texts = [value for kind, value in pieces if kind == "text"]
    if not texts:
        return None
    with tempfile.TemporaryDirectory(prefix=FOLDER_PREFIX) as folder:
        made = iter(_synthesize_all(voice, texts, folder, rate, volume))
        return join([("wav", next(made)) if kind == "text" else (kind, value) for kind, value in pieces], path)


def speak_text(voice, text, rate=204, volume=1.0):
    """Speak `text` aloud as one sound, pause markers as silences. Blocks until it has finished."""
    import winsound
    with tempfile.TemporaryDirectory(prefix=FOLDER_PREFIX) as folder:
        wav = os.path.join(folder, "sentence.wav")
        if render(voice, text, wav, rate, volume) is None:
            time.sleep(sum(value for kind, value in segments(text) if kind == "pause") / 1000.0)
            return 0
        try:
            winsound.PlaySound(wav, winsound.SND_FILENAME)
        except RuntimeError as error:
            raise RuntimeError("could not play the sound (%s)" % error)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Speak with one of Windows's own voices.")
    parser.add_argument("--voice", required=True, help="the voice's display name (or its WinRT Id)")
    parser.add_argument("--rate", type=float, default=204.0, help="words a minute")
    parser.add_argument("--volume", type=float, default=1.0, help="0 to 1; quieter cues")
    parser.add_argument("--wav", help="write the text to this WAV file instead of playing it")
    args = parser.parse_args(argv)
    clean_stale()
    text = sys.stdin.buffer.read().decode("utf-8", "replace")
    try:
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
