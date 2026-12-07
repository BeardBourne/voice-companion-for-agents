#!/usr/bin/env python3
"""Transcript events for the tests: one line per block, as Claude Code writes them."""
import json


def event(uuid, message, block, kind="assistant"):
    """One transcript line. A reply is stored as one line per block.

    No timestamp: text older than the moment a session took the voice is not
    read back, and these tests are not about that rule.
    """
    return {"type": kind, "uuid": uuid, "message": {"id": message, "role": kind, "content": [block]}}


def thinking(text):
    return {"type": "thinking", "thinking": text, "signature": "x"}


def text(value):
    return {"type": "text", "text": value}


def tool(name="Bash"):
    return {"type": "tool_use", "id": "t", "name": name, "input": {}}


def write(path, events):
    with open(path, "a", encoding="utf-8") as handle:
        for item in events:
            handle.write(json.dumps(item) + "\n")


USER = {"type": "user", "uuid": "u-1", "message": {"role": "user", "content": "go on"}}
