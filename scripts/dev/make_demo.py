#!/usr/bin/env python3
"""Make the audio and the storyboard for the README demo.

The demo shows a reply as the agent wrote it next to what Voice Companion
says. The words come from the real rules and the sound from the Kokoro
engine, whose voices may be published; recordings of the voices that come
with macOS may not.

The rules and the voice are the engine's, from the pinned copy in vendor/.
Run with the Kokoro engine's own Python, after `vc setup kokoro`:

  ~/.voice-companion/engines/kokoro/venv/bin/python3 scripts/dev/make_demo.py OUT_DIR

It writes OUT_DIR/demo.wav and OUT_DIR/storyboard.json. scripts/dev/demo_video.swift
turns those into the video.
"""
import json
import os
import re
import struct
import sys
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "vendor"))
from voice_companion import engines  # noqa: E402
from voice_companion import prepare  # noqa: E402
from voice_companion import state  # noqa: E402
from voice_companion.controller import _chunks  # noqa: E402
from voice_companion.engines import kokoro  # noqa: E402
from voice_companion.engines import server  # noqa: E402

VOICE = "bf_emma"
RATE = 204  # the default setting
INTRO = "This is Voice Companion, reading a reply from Claude Code."
REPLY = """The login bug is fixed.

The session check in the session file (`src/auth/session.py`) compared the cookie name, not its expiry, so expired sessions stayed valid. The fix is 12 lines and one test.

The table below shows 3 checks: 2 passed, and the end-to-end run is still slow at 4.2s.

| Check | Result |
|-------|--------|
| unit  | pass   |
| lint  | pass   |
| e2e   | 4.2s   |

Run `make test` to confirm, then merge the branch (`fix/session-expiry`).
"""
# For each spoken sentence of the reply: the written lines it comes from, and
# what the rules did there. The video dims every other line while it is read.
SOURCES = [
    ([0], ""),
    ([2], "the path in brackets after \"the session file\" is left out"),
    ([2], ""),
    ([4, 6, 7, 8, 9, 10], "the table is skipped: its sentence already says it"),
    ([12], "`make test` is plain words, so it is read as written; the name in brackets is left out"),
]
LEAD_IN = 0.8  # seconds of quiet before the first word
AFTER_INTRO = 0.9
BETWEEN = 0.18  # what the playback controller adds between sentences
TAIL = 2.5


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    os.makedirs(out, exist_ok=True)
    backend = kokoro.Kokoro(engines.home("kokoro"))
    backend.load()
    speed = engines.speed("kokoro", RATE)
    rate = backend.sample_rate
    sound = bytearray()
    cues = []

    def quiet(seconds):
        sound.extend(b"\x00" * (int(rate * seconds) * 4))

    def now():
        return len(sound) / 4 / rate

    def speak(rendered, kind):
        for step, value in server.plan(rendered):
            if step == "pause":
                quiet(value / 1000.0)
                continue
            start = now()
            sound.extend(backend.synthesize(value, VOICE, speed, "en"))
            cues.append({"start": round(start, 3), "end": round(now(), 3), "text": value, "kind": kind})

    quiet(LEAD_IN)
    speak(INTRO, "intro")
    quiet(AFTER_INTRO)
    reply_starts = now()
    for chunk in _chunks(prepare.prepare(REPLY, "en", "en", dict(state.DEFAULT_CONFIG))):
        speak(chunk, "reply")
        quiet(BETWEEN)
    quiet(TAIL)

    spoken = [cue for cue in cues if cue["kind"] == "reply"]
    if len(spoken) != len(SOURCES):
        raise SystemExit("The reply is now spoken in %d sentences; update SOURCES." % len(spoken))
    for cue, (lines, note) in zip(spoken, SOURCES):
        cue["lines"], cue["note"] = lines, note

    samples = struct.unpack("<%df" % (len(sound) // 4), bytes(sound))
    with wave.open(os.path.join(out, "demo.wav"), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(struct.pack("<%dh" % len(samples),
                                       *(int(max(-1.0, min(1.0, value)) * 32767) for value in samples)))
    with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
        plugin = json.load(handle)
    repository = plugin["repository"].split("github.com/", 1)[1]
    storyboard = {
        "install": "/plugin install %s --marketplace %s" % (plugin["name"], repository),
        "duration": round(now(), 3),
        "reply_starts": round(reply_starts, 3),
        "voice": "Kokoro Emma, an open neural voice",
        "written": REPLY.rstrip("\n").split("\n"),
        "cues": cues,
    }
    with open(os.path.join(out, "storyboard.json"), "w", encoding="utf-8") as handle:
        json.dump(storyboard, handle, indent=1, ensure_ascii=False)
        handle.write("\n")
    print("%.1f seconds, %d cues" % (now(), len(cues)))
    for cue in cues:
        print("  %5.2f-%5.2f  %s" % (cue["start"], cue["end"], re.sub(r"\s+", " ", cue["text"])))


if __name__ == "__main__":
    main()
