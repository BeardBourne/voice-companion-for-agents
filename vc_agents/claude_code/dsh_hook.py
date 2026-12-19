#!/usr/bin/env python3
"""The hook entry for DeepSeek Harness: `vc-hook dsh`.

DeepSeek Harness runs no hook commands, so a plug-in of ours inside it does (vc_agents/dsh/plugin/index.js): it
hands each event that matters to this script, as JSON on standard input, through the launcher `vc dsh install`
writes. What each event does is in vc_agents/dsh/hooks.py. This file sits with Claude Code's hook scripts because
`vc-hook NAME` runs the script of that name from this folder.

The one event with an answer is Stop: with Brief on it prints {"decision": "block", "reason": ...}, and the
plug-in keeps the turn open with that reason as a message to the agent.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]

from voice_companion import platforms  # noqa: E402
from vc_agents.dsh import hooks  # noqa: E402


def main():
    platforms.utf8_stdio()
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else {}
    except Exception:
        return 0
    if not isinstance(data, dict):
        return 0
    return hooks.run(data)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(0)
