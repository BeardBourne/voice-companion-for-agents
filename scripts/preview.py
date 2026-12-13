#!/usr/bin/env python3
"""Preview what Voice Companion would say for a string or the latest reply.

Examples:
  python3 scripts/preview.py --text "It runs `npm run dev`. The file is here."
  python3 scripts/preview.py --latest
  python3 scripts/preview.py --latest --speak
  echo "Some **Markdown**" | python3 scripts/preview.py

The text goes through the same steps as a final reply read by the plugin in
With Brief off: the engine's rules make speech of all of it, with your settings.
"""
import argparse
import glob
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]
from voice_companion import defects  # noqa: E402
from voice_companion import prepare  # noqa: E402
from voice_companion import state  # noqa: E402
from voice_companion import voices  # noqa: E402
from vc_agents import settings  # noqa: E402

PROJECTS = os.path.expanduser("~/.claude/projects")


def latest_transcript():
    paths = glob.glob(os.path.join(PROJECTS, "**", "*.jsonl"), recursive=True)
    paths = [p for p in paths if "/subagents/" not in p]
    return max(paths, key=os.path.getmtime) if paths else None


def latest_block(path):
    blocks = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") != "assistant":
                continue
            message = event.get("message", {})
            content = message.get("content") if isinstance(message, dict) else None
            texts = []
            if isinstance(content, list):
                texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
            text = "\n".join(t for t in texts if t).strip()
            if text:
                blocks.append(text)
    return blocks[-1] if blocks else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--text")
    source.add_argument("--latest", action="store_true")
    parser.add_argument("--speak", action="store_true", help="play the rendering with the configured voice")
    parser.add_argument("--raw", action="store_true", help="show the source too")
    args = parser.parse_args()

    if args.text is not None:
        text = args.text
    elif args.latest:
        path = latest_transcript()
        if not path:
            print("No transcript found.")
            return 1
        text = latest_block(path)
        if not text:
            print("No assistant text block in the latest transcript.")
            return 1
        print(f"Latest block: {path}")
    else:
        text = sys.stdin.read()
    if not text.strip():
        print("Empty text.")
        return 1

    config = settings.load()
    reading = text.strip()
    language, voice_language = prepare.languages_of(reading, config)
    spoken = prepare.prepare(reading, language, voice_language, config)
    if args.raw:
        print("\nSOURCE\n" + text)
    print("\nSPOKEN\n" + defects.plain(spoken))
    print("\nWITH PAUSES\n" + spoken)
    if args.speak:
        command = voices.speech_command(config.get("voice"), state.speech_rate(config), voice_language, config.get("voices"))
        return subprocess.run(command, input=spoken.encode("utf-8")).returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
