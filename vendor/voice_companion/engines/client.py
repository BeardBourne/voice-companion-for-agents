#!/usr/bin/env python3
"""Speak the text on standard input with an engine voice.

The playback controller starts one of these per sentence, exactly as it starts
`say` for a system voice. It asks the engine's server to speak and exits when
the sound has finished. Stopping this process stops the sound.

The text may be followed by the character U+001E and the sentence that comes
next; the server prepares that one while this one plays.

Exit codes: 0 spoken, 2 engine not installed, 3 server did not start,
4 the engine failed.
"""
import argparse
import os
import sys

# This file's folder leaves the path, as in server.py: a module here must never be taken for a package of its name.
_HERE = os.path.dirname(os.path.realpath(__file__))
sys.path[:] = [entry for entry in sys.path
               if not isinstance(entry, str) or os.path.realpath(entry or os.curdir) != _HERE]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from voice_companion import engines  # noqa: E402

LOOKAHEAD = "\x1e"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True)
    parser.add_argument("--voice", required=True)
    parser.add_argument("--rate", default="204")
    parser.add_argument("--language", default="en")
    parser.add_argument("--volume", type=float, default=1.0, help="0 to 1: how much of its usual level the sound keeps")
    args = parser.parse_args()
    name = args.engine
    title = engines.ENGINES.get(name, {}).get("title", name)
    text, _, upcoming = sys.stdin.buffer.read().decode("utf-8", "replace").partition(LOOKAHEAD)
    if not text.strip():
        return 0
    if not engines.installed(name):
        print("The %s engine is not installed. Run `vc setup %s`." % (title, name), file=sys.stderr)
        return 2
    if not engines.start_server(name):
        # The server's own words say why, such as that there is no sound output.
        why = engines.why_not_started(name) or "The %s engine did not start." % title
        print("%s See %s." % (why, engines.log_path(name)), file=sys.stderr)
        return 3
    try:
        answer = engines.request(name, {
            "cmd": "speak",
            "text": text,
            "next": upcoming,
            "voice": args.voice,
            "speed": engines.speed(name, args.rate),
            "language": args.language,
            "volume": args.volume,
        }, timeout=120.0 + len(text) / 4.0)
    except (OSError, ValueError) as error:
        print("The %s engine stopped answering: %s" % (title, error), file=sys.stderr)
        return 4
    if answer.get("ok"):
        return 0
    if answer.get("stopped"):
        return 0  # something newer took over; not a failure of this voice
    print("%s: %s" % (title, answer.get("error") or "speech failed"), file=sys.stderr)
    return 4


if __name__ == "__main__":
    raise SystemExit(main())
