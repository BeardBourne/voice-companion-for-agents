#!/usr/bin/env python3
"""What Codex's record of a session says, read with care.

Codex names the record in each hook's `transcript_path`: `sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl` in its
folder, one JSON object a line. OpenAI says its format is no stable interface, so everything here is a courtesy
that may find nothing: a line that cannot be read is passed over, a record that cannot be read is no record, and
then the add-on reads only what the hooks hand over (the final reply at Stop) and says nothing more.

What is read:
  * the agent's messages: lines of `type` "response_item" whose `payload` is a "message" of the "assistant", with
    its text in `content` parts of `type` "output_text", its `phase` ("commentary", written before a tool call,
    or "final_answer") and its turn in `internal_chat_message_metadata_passthrough.turn_id`; a message without that
    belongs to the turn the last "turn_context" line opened;
  * the program that wrote the record, `originator` in the first line ("codex-tui", "codex_exec").
Only the end of the record is read (TAIL), so that a long session costs no more than a short one.
"""
import json
import os
import re

TAIL = 512 * 1024
HEAD = 8 * 1024
_ORIGINATOR = re.compile(r'"originator"\s*:\s*"([^"\\]{1,80})"')


def _lines(path, tail=TAIL):
    """The whole JSON objects at the end of the record, oldest first; [] when it cannot be read."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            if size > tail:
                handle.seek(size - tail)
            data = handle.read()
    except (OSError, TypeError, ValueError):
        return []
    if size > tail:
        data = data.split(b"\n", 1)[1] if b"\n" in data else b""
    found = []
    for raw in data.split(b"\n"):
        if not raw.strip():
            continue
        try:
            item = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            continue
        if isinstance(item, dict):
            found.append(item)
    return found


def _message(item):
    """(its id, its phase, its text, its turn or None) for a message of the agent; None for any other line."""
    if item.get("type") != "response_item":
        return None
    payload = item.get("payload")
    if not isinstance(payload, dict) or payload.get("type") != "message" or payload.get("role") != "assistant":
        return None
    parts = payload.get("content")
    text = "".join(part.get("text") for part in (parts if isinstance(parts, list) else ())
                   if isinstance(part, dict) and part.get("type") == "output_text" and isinstance(part.get("text"), str))
    meta = payload.get("internal_chat_message_metadata_passthrough")
    turn = meta.get("turn_id") if isinstance(meta, dict) and isinstance(meta.get("turn_id"), str) else None
    key = payload.get("id") if isinstance(payload.get("id"), str) else ""
    phase = payload.get("phase") if isinstance(payload.get("phase"), str) else ""
    return key, phase, text.strip(), turn


def messages(path):
    """The agent's messages at the end of the record, oldest first: [(id, phase, text, turn)]."""
    found, current = [], None
    for item in _lines(path):
        if item.get("type") == "turn_context":
            payload = item.get("payload")
            if isinstance(payload, dict) and isinstance(payload.get("turn_id"), str):
                current = payload["turn_id"]
            continue
        message = _message(item)
        if message is not None and message[2]:
            found.append(message[:3] + (message[3] or current,))
    return found


def commentary(path, turn):
    """What the agent wrote between tool calls in the turn `turn`, oldest first: [(id, text)]."""
    if not path or not turn:
        return []
    return [(key, text) for key, phase, text, of in messages(path) if of == turn and phase == "commentary"]


def final_answers(path, limit=10):
    """The session's last final replies, oldest first, at most `limit`: [(turn, text)]."""
    if not path:
        return []
    found = [(of or key, text) for key, phase, text, of in messages(path) if phase == "final_answer"]
    return found[-limit:]


def originator(path):
    """The program that wrote the record, as its first line says: "codex-tui", "codex_exec"; "" when unknown."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(HEAD).decode("utf-8", "replace")
    except (OSError, TypeError, ValueError):
        return ""
    found = _ORIGINATOR.search(head.split("\n", 1)[0])
    return found.group(1) if found else ""
