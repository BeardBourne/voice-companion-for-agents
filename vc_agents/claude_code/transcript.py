#!/usr/bin/env python3
"""Read the latest turn of a Claude Code transcript.

A transcript is a file with one JSON event per line. A turn starts with a message
from the user and holds everything the agent wrote and ran until the next one.
One reply of the agent is stored as several events, one for each block (thinking,
text, a tool call), all with the same message id.

Only what the readers of a turn need is kept: the texts and the tool calls of
each message. Nothing is written back.
"""
import json
import time


def _epoch(stamp):
    """Seconds since the epoch for a transcript timestamp, or None."""
    if not isinstance(stamp, str) or len(stamp) < 19:
        return None
    try:
        import calendar  # only when a turn has timestamps: most hook runs never get here
        base = calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None
    return float(base)


def _is_turn_boundary(etype, content):
    if etype != "user":
        return False
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        types = {b.get("type") for b in content if isinstance(b, dict)}
        if "tool_result" in types and "text" not in types:
            return False
        return True
    return True


class Message:
    """One reply of the agent: what it wrote, and the tools it called."""

    def __init__(self, key):
        self.key = key
        self.texts = []     # (event uuid, text, time) of each event that wrote text
        self.tools = []     # (call id, name, input) of each tool call


class Turn:
    """The latest turn: the replies of the agent in it, oldest first."""

    def __init__(self):
        self.id = None
        self.messages = []

    def blocks(self):
        """[(event uuid, text, time)] of what the agent wrote, oldest first."""
        found = []
        for message in self.messages:
            found.extend(message.texts)
        return found


def read_turn(path):
    """The latest turn of the transcript at `path`, or None when it cannot be read."""
    try:
        # A transcript can hold a byte that is not valid text; one such byte
        # must not cost the whole turn its voice.
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
    except OSError:
        return None
    turn = Turn()
    newest_first = {}
    order = []
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        etype = event.get("type")
        message = event.get("message", {})
        content = message.get("content") if isinstance(message, dict) else None
        if _is_turn_boundary(etype, content):
            turn.id = event.get("uuid")
            break
        if etype != "assistant" or event.get("isSidechain"):
            continue
        # One reply is stored as several events, one per block, with one id.
        key = (message.get("id") if isinstance(message, dict) else None) or event.get("uuid")
        if key not in newest_first:
            newest_first[key] = Message(key)
            order.append(key)
        reply = newest_first[key]
        texts = []
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind == "text":
                    texts.append(block.get("text") or "")
                elif kind == "tool_use":
                    reply.tools.append((block.get("id"), block.get("name") or "", block.get("input")))
        elif isinstance(content, str):
            texts = [content]
        stamp = _epoch(event.get("timestamp"))
        text = "\n".join(t for t in texts if t).strip()
        if text:
            reply.texts.append((event.get("uuid"), text, stamp))
    # The scan went from the newest event to the oldest: put everything back in order.
    for key in reversed(order):
        reply = newest_first[key]
        reply.texts.reverse()
        reply.tools.reverse()
        turn.messages.append(reply)
    return turn


def collect_turn(path):
    """Return (turn id, [(uuid, text, time), ...]) for the latest turn, oldest first."""
    turn = read_turn(path)
    if turn is None:
        return None, []
    return turn.id, turn.blocks()


def final_replies(path, count):
    """The final replies of the latest `count` turns that have one, oldest first: [(message id, text)].

    A turn's final reply is what its last message with text wrote, as the Stop that ends the turn
    reads it. A helper's events (a sidechain) are not the agent's.
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
    except OSError:
        return []
    found, key, texts = [], None, []
    for line in lines + ['{"type": "user", "message": {"content": ""}}']:  # the end of the file ends the last turn
        try:
            event = json.loads(line)
        except ValueError:
            continue
        message = event.get("message") if isinstance(event.get("message"), dict) else {}
        content = message.get("content")
        if _is_turn_boundary(event.get("type"), content):
            if key is not None:
                found.append((key, "\n".join(texts).strip()))
            key, texts = None, []
            continue
        if event.get("type") != "assistant" or event.get("isSidechain") or not isinstance(content, list):
            continue
        written = [block.get("text") or "" for block in content if isinstance(block, dict) and block.get("type") == "text"]
        written = [text for text in written if text.strip()]
        if not written:
            continue
        this = message.get("id") or event.get("uuid")
        if this != key:
            key, texts = this, []
        texts.extend(written)
    return found[-count:]

