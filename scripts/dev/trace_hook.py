#!/usr/bin/env python3
"""Metadata-only MessageDisplay trace hook for the voice companion.

Registered on the Claude Code MessageDisplay event. Appends one JSON line per
streamed batch to ~/.voice-companion/<session_id>.jsonl and never stores the
assistant's text: only identifiers, sizes, timestamps and durations.

Designed to run with "async": true, so it never holds the displayed batch.
Any failure is swallowed; the hook always exits 0 and never affects a session.
"""
import json
import os
import sys
import time

DEFAULT_DIR = os.path.expanduser("~/.voice-companion/trace")
MAX_SESSION_CHARS = 128


def _safe_name(value):
    raw = str(value or "unknown")
    clean = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in raw)
    return (clean[:MAX_SESSION_CHARS] or "unknown")


def _trace_dir():
    raw = os.environ.get("VC_TRACE_DIR") or DEFAULT_DIR
    return os.path.expanduser(raw)


def main():
    start = time.time()
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else {}
    except Exception:
        return 0

    if data.get("hook_event_name") != "MessageDisplay":
        return 0

    delta = data.get("delta") or ""
    if not isinstance(delta, str):
        delta = str(delta)

    trace_dir = _trace_dir()
    try:
        os.makedirs(trace_dir, mode=0o700, exist_ok=True)
    except OSError:
        return 0

    session_id = data.get("session_id") or "unknown"
    path = os.path.join(trace_dir, _safe_name(session_id) + ".jsonl")
    end = time.time()
    record = {
        "event": "MessageDisplay",
        "hook_start": round(start, 6),
        "hook_end": round(end, 6),
        "duration_ms": round((end - start) * 1000.0, 2),
        "async": os.environ.get("VC_TRACE_ASYNC") == "1",
        "session_id": session_id,
        "turn_id": data.get("turn_id"),
        "message_id": data.get("message_id"),
        "index": data.get("index"),
        "final": bool(data.get("final")),
        "delta_chars": len(delta),
        "delta_lines": delta.count("\n"),
        "delta_ends_mid_line": bool(delta) and not delta.endswith("\n"),
        "cwd": data.get("cwd"),
        "transcript_path": data.get("transcript_path"),
    }
    line = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    try:
        # One O_APPEND write of a short line is atomic across concurrent hooks.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(0)
