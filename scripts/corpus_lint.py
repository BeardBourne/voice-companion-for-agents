#!/usr/bin/env python3
"""Measure rendering defects on real Claude Code transcripts.

Reads transcripts directly and never writes their text to disk. Pass transcript
files as arguments, or let it take the most recent local ones. Run from the
repo root:

  python3 scripts/corpus_lint.py
  python3 scripts/corpus_lint.py --recent 10 --examples 5
  python3 scripts/corpus_lint.py path/to/session.jsonl

The checks are the engine's (voice_companion/defects.py); its own
scripts/corpus_lint.py runs them on any text.
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]
from voice_companion import defects  # noqa: E402
from voice_companion import prepare  # noqa: E402
from voice_companion import state  # noqa: E402

PROJECTS = os.path.expanduser("~/.claude/projects")


def recent_transcripts(limit):
    """The most recently modified main-session transcripts on this machine."""
    paths = glob.glob(os.path.join(PROJECTS, "**", "*.jsonl"), recursive=True)
    paths = [p for p in paths if "/subagents/" not in p]
    paths.sort(key=os.path.getmtime, reverse=True)
    return paths[: max(0, limit)]


def extract(path):
    blocks = []
    try:
        handle = open(path, "r", encoding="utf-8")
    except OSError:
        return blocks
    with handle:
        for line_number, line in enumerate(handle, 1):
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
            elif isinstance(content, str):
                texts = [content]
            text = "\n".join(t for t in texts if t).strip()
            if text:
                blocks.append((os.path.basename(path), line_number, event.get("uuid"), text))
    return blocks


def rate(count, total):
    return f"{count} ({count / total:.1%})" if total else "0"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcripts", nargs="*",
                        help="transcript files; default: the most recent local ones")
    parser.add_argument("--recent", type=int, default=4,
                        help="how many recent transcripts to use when none are given")
    parser.add_argument("--examples", type=int, default=3)
    parser.add_argument("--max-example", type=int, default=160)
    args = parser.parse_args()

    blocks = []
    for path in args.transcripts or recent_transcripts(args.recent):
        blocks.extend(extract(path))
    total = len(blocks)
    chars = sum(len(text) for _, _, _, text in blocks)
    print(f"Corpus: {total} blocks, {chars:,} characters")
    if not total:
        return 0
    print()

    config = dict(state.DEFAULT_CONFIG)
    counts = {name: 0 for name in defects.CLASSES}
    examples = []
    for source, line, uuid, text in blocks:
        language, voice_language = prepare.languages_of(text, config)
        spoken = prepare.prepare(text, language, voice_language, config)
        found = defects.find(spoken, text)
        for name in defects.CLASSES:
            counts[name] += int(found[name])
        if found["any"] and len(examples) < args.examples:
            examples.append((source, line, uuid, spoken, found))

    print(f"{'defect':<12} {'blocks':>18}")
    print("-" * 31)
    for name in defects.CLASSES:
        print(f"{name:<12} {rate(counts[name], total):>18}")
    if examples:
        print("\nExamples (truncated):")
        for source, line, uuid, spoken, found in examples:
            flags = ", ".join(name for name in defects.CLASSES[:-1] if found[name])
            print(f"\n[{source}:{line} {str(uuid)[:8]}] {flags}")
            print("  " + defects.plain(spoken)[: args.max_example])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
