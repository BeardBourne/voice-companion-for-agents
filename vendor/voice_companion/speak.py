#!/usr/bin/env python3
"""Speak one chunk with an AVSpeechSynthesizer voice.

The macOS `say` command cannot use Siri voices even though they appear in the
system voice list. AVFoundation can, so the controller sends Siri voice
identifiers here and keeps `say` for every other voice.

The renderer writes pauses as [[slnc N]] (milliseconds). `say` interprets that
marker; AVSpeechUtterance would read it aloud. Split on the marker and sleep
between the utterances instead.
"""
import argparse
import json
import queue
import re
import signal
import sys
import threading
import time

PAUSE_RE = re.compile(r"\[\[slnc (\d+)\]\]")
MAX_PAUSE_MS = 5000  # whatever the text says, never sleep longer than this
# A voice that hangs must not hold the queue for ever, and a voice that is
# only slow must never be cut off: the fallback voice would then read the
# sentence a second time. So the wait is generous, by the length of the text
# (a slow Japanese or Chinese voice says two or three characters a second),
# and every word the voice reports buys more time.
MIN_WAIT_SECONDS = 30.0
SECONDS_PER_CHARACTER = 0.6
STALL_SECONDS = 20.0
# The delegate calls an utterance finished while its last samples are still in
# the output buffer. A process that exits at once cuts them, and the cut is
# heard as a tick at the end of every sentence; this is the time given to the
# tail to reach the speaker before the process returns.
FLUSH_SECONDS = 0.18
# The controller cuts a reading gently: it asks a stream to stop after the sentence
# it is saying, with this signal (controller.CUT_SIGNAL). macOS ignores it unless a
# program listens for it, so an ask that comes before the stream listens is lost,
# never fatal; the controller asks again after the next sentence.
# SIGINFO is macOS's; SIGWINCH is ignored by default on the systems that have
# it instead, so an early ask is lost, never fatal.
STOP_SIGNAL = getattr(signal, "SIGINFO", None) or getattr(signal, "SIGWINCH", None)
_stop = []  # holds something once the stream has been asked to stop


def _asked_to_stop(_number, _frame):
    _stop.append(True)


def listen_for_stop():
    """From now on, STOP_SIGNAL ends the stream after the sentence it is saying; one not begun is not begun."""
    if STOP_SIGNAL is None:
        return  # a system with neither signal (Windows): the stream is never asked to stop this way
    signal.signal(STOP_SIGNAL, _asked_to_stop)


def patience(spoken):
    """How long to wait for an utterance before calling the voice hung."""
    return max(MIN_WAIT_SECONDS, len(spoken) * SECONDS_PER_CHARACTER)


# How many times longer a text takes at an AVSpeechUtterance rate than at 0.53, the rate of 204 words a minute,
# slowest first. Measured without sound on macOS 27 (scripts/dev/av_rate_table.py): the Siri voices en-GB-C and
# es-ES Luisa, Mónica (Enhanced) and Marisol (Premium) agreed within 5 %. The rate is far from linear: the
# straight line this replaced gave 120 words a minute only a third more time where it needs 1.7 times.
SLOWER_AT = ((0.0, 2.09), (0.05, 1.95), (0.1, 1.8), (0.15, 1.7), (0.2, 1.6), (0.25, 1.5), (0.3, 1.43),
             (0.35, 1.36), (0.4, 1.28), (0.45, 1.21), (0.5, 1.17), (0.53, 1.0))


def av_rate(words_per_minute):
    """Map a `say` words-per-minute rate to AVSpeechUtterance's 0..1 scale.

    Rate 0.53 is the 204 wpm used by Voice Companion. Below it the rate takes as much longer as the speed
    asks, along SLOWER_AT, down to 0.0, about half of 204; above it the curve is steeper.
    """
    wpm = max(80, min(400, int(words_per_minute)))
    if wpm > 204:
        return min(1.0, 0.53 + (wpm - 204) * 0.0025)
    slower = 204.0 / wpm
    for (rate, longer), (next_rate, next_longer) in zip(SLOWER_AT, SLOWER_AT[1:]):
        if next_longer <= slower <= longer:
            return round(rate + (longer - slower) / (longer - next_longer) * (next_rate - rate), 3)
    return 0.0  # slower than any rate can say


def segments(text):
    """Yield ('text', value) and ('pause', milliseconds) pieces in order."""
    position = 0
    for match in PAUSE_RE.finditer(text):
        before = text[position:match.start()]
        if before:
            yield "text", before
        yield "pause", min(MAX_PAUSE_MS, int(match.group(1)))
        position = match.end()
    tail = text[position:]
    if tail:
        yield "text", tail


def speak(text, identifier, rate, volume=1.0):
    try:
        import AVFoundation
        import Foundation
        import objc
    except ImportError as error:
        print(f"speak: {error}", file=sys.stderr)
        return 3

    voice = AVFoundation.AVSpeechSynthesisVoice.voiceWithIdentifier_(identifier)
    if voice is None:
        print(f"speak: unknown voice {identifier}", file=sys.stderr)
        return 2

    # Naming the protocol gives the word-progress method its real signature;
    # without it the range argument would be taken for an object.
    protocol = objc.protocolNamed("AVSpeechSynthesizerDelegate")

    class Delegate(Foundation.NSObject, protocols=[protocol]):
        def init(self):
            self = objc.super(Delegate, self).init()
            if self is None:
                return None
            self.finished = True
            self.deadline = 0.0
            return self

        def speechSynthesizer_willSpeakRangeOfSpeechString_utterance_(self, synthesizer, spoken_range, utterance):
            # The voice is alive and working: it gets more time.
            self.deadline = max(self.deadline, time.time() + STALL_SECONDS)

        def speechSynthesizer_didFinishSpeechUtterance_(self, synthesizer, utterance):
            self.finished = True

        def speechSynthesizer_didCancelSpeechUtterance_(self, synthesizer, utterance):
            self.finished = True

    synthesizer = AVFoundation.AVSpeechSynthesizer.alloc().init()
    delegate = Delegate.alloc().init()
    synthesizer.setDelegate_(delegate)

    spoke = False
    for kind, value in segments(text):
        if kind == "pause":
            if value > 0:
                time.sleep(value / 1000.0)
            continue
        spoken = value.strip()
        if not spoken:
            continue
        spoke = True
        utterance = AVFoundation.AVSpeechUtterance.speechUtteranceWithString_(spoken)
        utterance.setVoice_(voice)
        utterance.setRate_(av_rate(rate))
        if volume < 1.0:
            utterance.setVolume_(max(0.0, volume))
        delegate.finished = False
        delegate.deadline = time.time() + patience(spoken)
        synthesizer.speakUtterance_(utterance)
        while not delegate.finished and time.time() < delegate.deadline:
            Foundation.NSRunLoop.currentRunLoop().runUntilDate_(
                Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.05)
            )
        if not delegate.finished:
            synthesizer.stopSpeakingAtBoundary_(
                AVFoundation.AVSpeechBoundaryImmediate
            )
            return 4
    if spoke:
        # Let the audio tail of the last sentence reach the speaker: see FLUSH_SECONDS.
        at_end = time.time() + FLUSH_SECONDS
        while time.time() < at_end:
            Foundation.NSRunLoop.currentRunLoop().runUntilDate_(
                Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.02)
            )
    return 0


def _setup():
    """The AVFoundation objects a speaker needs, or None when this Mac has no PyObjC."""
    try:
        import AVFoundation
        import Foundation
        import objc
    except ImportError:
        return None
    return AVFoundation, Foundation, objc


def parsed(line):
    """One stream line as (text, rate, volume), with a missing rate or volume at the usual level."""
    try:
        item = json.loads(line)
    except ValueError:
        return None
    if not isinstance(item, dict):
        return None
    text = item.get("text") or ""
    try:
        rate = int(item["rate"]) if item.get("rate") is not None else None
    except (TypeError, ValueError):
        rate = None
    try:
        volume = float(item["volume"]) if item.get("volume") is not None else 1.0
    except (TypeError, ValueError):
        volume = 1.0
    return text, rate, volume


def stream(voice_identifier, rate):
    """Speak one run of chunks through one synthesizer, fed as JSON lines on stdin.

    Each line is {"text": ..., "rate": N, "volume": V}: a chunk to say at once,
    with its own rate and volume (a cue is quieter). When the words of a line
    begin, the word `began` is printed, and after the line is spoken the word
    `spoke`, so the caller can follow the run chunk by chunk and knows which
    chunks were begun, not only fed.
    The process lives across the whole run, so the audio device opens once and
    closes once: a device opened for every sentence ticks at every sentence end.
    When the input ends the helper lingers a moment to let the tail out, then
    returns. Asked to stop (see listen_for_stop), it finishes the chunk whose words
    it has begun, reports it, and returns the same way; a chunk whose words have not
    begun, its silence before them included, is not said and not reported.
    """
    parts = _setup()
    if parts is None:
        print("speak: no PyObjC", file=sys.stderr)
        return 3
    AVFoundation, Foundation, objc = parts
    voice = AVFoundation.AVSpeechSynthesisVoice.voiceWithIdentifier_(voice_identifier)
    if voice is None:
        print("speak: unknown voice %s" % voice_identifier, file=sys.stderr)
        return 2
    protocol = objc.protocolNamed("AVSpeechSynthesizerDelegate")

    class Delegate(Foundation.NSObject, protocols=[protocol]):
        def init(self):
            self = objc.super(Delegate, self).init()
            if self is not None:
                self.finished = True
                self.deadline = 0.0
            return self

        def speechSynthesizer_willSpeakRangeOfSpeechString_utterance_(self, synthesizer, spoken_range, utterance):
            self.deadline = max(self.deadline, time.time() + STALL_SECONDS)

        def speechSynthesizer_didFinishSpeechUtterance_(self, synthesizer, utterance):
            self.finished = True

        def speechSynthesizer_didCancelSpeechUtterance_(self, synthesizer, utterance):
            self.finished = True

    synthesizer = AVFoundation.AVSpeechSynthesizer.alloc().init()
    delegate = Delegate.alloc().init()
    synthesizer.setDelegate_(delegate)

    lines = queue.Queue()

    def reader():
        for line in sys.stdin:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()

    def spin(seconds, stop_early=False):
        at_end = time.time() + seconds
        while time.time() < at_end and not (stop_early and _stop):
            Foundation.NSRunLoop.currentRunLoop().runUntilDate_(
                Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.02)
            )

    spoke = False
    while not _stop:
        try:
            line = lines.get_nowait()
        except queue.Empty:
            spin(0.02)
            continue
        if line is None:
            break
        item = parsed(line)
        if item is None:
            continue
        text, chunk_rate, volume = item
        chunk_rate = chunk_rate or rate
        begun = False
        for kind, value in segments(text):
            if kind == "pause":
                if value > 0:
                    spin(value / 1000.0, stop_early=not begun)
                continue
            spoken = value.strip()
            if not spoken:
                continue
            if _stop and not begun:
                break  # asked to stop before the words of this chunk began
            if not begun:
                print("began", flush=True)  # the words of this chunk begin now
            begun = spoke = True
            utterance = AVFoundation.AVSpeechUtterance.speechUtteranceWithString_(spoken)
            utterance.setVoice_(voice)
            utterance.setRate_(av_rate(chunk_rate))
            if volume < 1.0:
                utterance.setVolume_(max(0.0, volume))
            delegate.finished = False
            delegate.deadline = time.time() + patience(spoken)
            synthesizer.speakUtterance_(utterance)
            while not delegate.finished and time.time() < delegate.deadline:
                Foundation.NSRunLoop.currentRunLoop().runUntilDate_(
                    Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.05)
                )
            if not delegate.finished:
                synthesizer.stopSpeakingAtBoundary_(AVFoundation.AVSpeechBoundaryImmediate)
                print("failed", flush=True)
                return 4
        if _stop and not begun:
            break
        print("spoke", flush=True)
    if spoke:
        spin(FLUSH_SECONDS)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voice", required=True, help="AVSpeechSynthesisVoice identifier")
    parser.add_argument("--rate", type=int, default=204)
    parser.add_argument("--volume", type=float, default=1.0, help="0 to 1; 0 checks a voice without a sound")
    parser.add_argument("--stream", action="store_true",
                        help="speak one run of JSON lines from stdin, one chunk a line, through one synthesizer")
    parser.add_argument("text", nargs="?", help="text to speak; read from stdin when omitted")
    args = parser.parse_args()
    if args.stream:
        listen_for_stop()  # before the voice is loaded, which takes the longest
        return stream(args.voice, args.rate)
    text = args.text if args.text is not None else sys.stdin.read()
    return speak(text, args.voice, args.rate, args.volume)


if __name__ == "__main__":
    raise SystemExit(main())
