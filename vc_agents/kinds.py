#!/usr/bin/env python3
"""The kinds of reading this plugin hands to the engine.

The engine ranks a reading by its kind (its controller.py says how): a final
reply drops the updates that still wait and cuts one that plays, and a prompt
line is said at once. The plan names the kinds final, update, step, ping and
prompt, and the pinned engine uses those names. Every kind the plugin sends is
named here, once.
"""
FINAL = "final"   # the final reply of a turn
UPDATE = "update" # what the agent writes between tool calls
PROMPT = "prompt" # something waits for the user, or Voice Companion says a line of its own at once
PING = "ping"     # the first paragraph of a reply in a session that is not the current one, or any at the rung of ping
STEP = "step"     # what the agent is doing now, at the rung of steps: said at once or never
