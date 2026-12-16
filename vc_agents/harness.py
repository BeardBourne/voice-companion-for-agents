#!/usr/bin/env python3
"""Which coding agent ran a hook: Claude Code or Codex.

Both run the add-on's hook scripts, and both set CLAUDE_PLUGIN_ROOT for a plugin's hooks (Codex reads Claude
Code's plugin layout as it is), so the agent is told from what the hook is given:

  * VC_AGENT in the environment: "codex" is set by the launcher of Codex's hooks file (codex/install.py), and
    "claude-code" may be set to say the other;
  * Codex's record of the session in `transcript_path`: `sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl` in Codex's
    folder, which Claude Code never writes (its own is `projects/<folder>/<session>.jsonl`). Codex names it in
    every event;
  * `turn_id`, which every Codex event of a turn carries, and no Claude Code event, whose turn is `prompt_id`.
Anything else is Claude Code, as every hook was before Codex. Each hook script of Claude Code asks `codex` first,
and hands a Codex event to vc_agents/codex/hooks.py.
"""
import os
import re

CODEX = "codex"
CLAUDE_CODE = "claude-code"
_ROLLOUT = re.compile(r"^rollout-.*\.jsonl$")


def of(data, environ=None):
    """The agent that ran a hook whose input is `data`: CODEX or CLAUDE_CODE."""
    environ = os.environ if environ is None else environ
    told = (environ.get("VC_AGENT") or "").strip().lower()
    if told == CODEX:
        return CODEX
    if told in (CLAUDE_CODE, "claude_code", "claude"):
        return CLAUDE_CODE
    if not isinstance(data, dict):
        return CLAUDE_CODE
    path = data.get("transcript_path")
    if isinstance(path, str) and _ROLLOUT.match(os.path.basename(path)):
        return CODEX
    turn = data.get("turn_id")
    if isinstance(turn, str) and turn and "prompt_id" not in data:
        return CODEX
    return CLAUDE_CODE


def codex(data, environ=None):
    """True when Codex ran the hook."""
    return of(data, environ) == CODEX
