#!/usr/bin/env python3
"""Brief in Codex: you hear the agent's own spoken version of each final reply.

When a turn ends in the session that has the voice, with Brief on, the Stop hook holds the reply and answers Codex
with `{"decision": "block", "reason": REQUEST}`. Codex goes on with the turn: the reason reaches the model as a
message of the user's, no prompt hook runs for it, and the model's answer, the spoken version, ends the turn with a
second Stop, whose `stop_hook_active` is true and whose `last_assistant_message` is that version. It is read in
place of the reply, as a final reply, so that Previous and Next reach it.

Why this way. It needs no tool at all, so nothing can be refused, held for approval or left unloaded: the agent only
writes, which a model always can. The agent could instead run the `vc` command through its shell tool, but in Codex
that tool runs in a sandbox that may not reach the voice's folder and may ask the user to approve each call, a
prompt at every turn; and the speak tool of the plugin's server did not start in Codex. The cost is on the screen:
the request and the spoken version follow the reply there.

A turn where it fails reads the reply in full:
  * the second Stop brings no text: the held reply is read;
  * no second Stop comes within WAIT, as when the model's request fails: the held reply is read then, once, by a
    process that waits for it (`watch`), and a Stop that comes later reads nothing;
  * the user moved to another session meanwhile: the held reply is pinged there, as a session without the voice
    pings its replies.
The user's next prompt drops a held reply (the user moved on and saw it), and so does Interrupt (the user stopped
the turn): nothing is read then. A reply that is already a few plain sentences, an empty one and a turn in plan
mode are read as they are, with no request (the plain rule is Claude Code's, claude_code/brief.py).

The records are codex-brief.json in the state folder, one per session: the turn Brief asked in, when, the reply it
holds until that turn ends, and whether it ended.
"""
import json
import os
import time

from voice_companion import platforms
from voice_companion import state as vc_state
from vc_agents import modes

REQUEST = (
    "Voice Companion Brief: the user hears your reply above, not reads it. Write a spoken version of it and nothing "
    "else: the reply's language, at most six short sentences, outcome first, one idea each; name things by what they "
    "do, never by path, code or link; if the user must decide, end on that one question. Run no tool, and do not "
    "mention this request."
)
STATE = os.path.join(vc_state.VC_HOME, "codex-brief.json")
LOCK = os.path.join(vc_state.VC_HOME, "codex-brief.lock")
MAX_SESSIONS = 20
# How long the turn Brief went on with may take before its reply is read as written. VC_CODEX_BRIEF_WAIT sets it for a test.
WAIT = float(os.environ.get("VC_CODEX_BRIEF_WAIT") or 90.0)
POLL = 0.5


class _Locked:
    def __enter__(self):
        vc_state.ensure_dirs()
        self.handle = open(LOCK, "a+", encoding="utf-8")
        platforms.lock(self.handle)
        return self

    def __exit__(self, *_exc):
        try:
            platforms.unlock(self.handle)
        finally:
            self.handle.close()
        return False


def _load():
    data = vc_state.read_json(STATE)
    return data if isinstance(data, dict) else {}


def _save(records):
    if len(records) > MAX_SESSIONS:
        keep = sorted(records, key=lambda key: float((records[key] or {}).get("asked") or 0))[-MAX_SESSIONS:]
        records = {key: records[key] for key in keep}
    vc_state.write_json(STATE, records)


def _record(session_id):
    found = _load().get(vc_state.session_key(session_id))
    return found if isinstance(found, dict) else {}


def _text(value):
    return value if isinstance(value, str) else ""


def at_stop(data, config, owner):
    """Brief's part of a Stop. None leaves it to Read, which reads the reply as written. Otherwise:

      "asked"                 ask for a spoken version: the hook answers with block_output()
      "again"                 the Stop Brief asked at, sent again: nothing more is done
      "done"                  a Stop of a turn whose end was handled already: nothing is said
      ("spoken", text, held)  the spoken version came: read `text`
      ("missed", held)        the turn Brief went on with ended with no text: read the held reply
      ("elsewhere", held)     the user moved to another session meanwhile: ping the held reply
    """
    session_id = str(data.get("session_id") or "unknown")
    turn = _text(data.get("turn_id"))
    reply = _text(data.get("last_assistant_message"))
    if not turn:
        return None
    key = vc_state.session_key(session_id)
    with _Locked():
        records = _load()
        record = records.get(key) if isinstance(records.get(key), dict) else {}
        ours = record.get("turn") == turn
        if data.get("stop_hook_active"):
            if not ours:
                return None  # another hook went on with this turn: what it ended on is read as written
            if record.get("state") != "asked":
                return "done"
            held = _text(record.pop("reply", ""))
            record["state"] = "ended"
            records[key] = record
            _save(records)
            if not owner:
                return ("elsewhere", held)
            if not reply.strip():
                return ("missed", held)
            return ("spoken", reply.strip(), held)
        if ours:
            return "again" if record.get("state") == "asked" else "done"
        from vc_agents.claude_code import brief as claude_brief
        if (not owner or not modes.briefs(config) or vc_state.is_disabled() or not reply.strip()
                or data.get("permission_mode") == "plan" or claude_brief.plain_enough(reply)):
            return None
        records[key] = {"turn": turn, "asked": time.time(), "reply": reply, "state": "asked"}
        _save(records)
    return "asked"


def block_output():
    """What the Stop hook writes for Codex to go on with the turn and ask for the spoken version."""
    return {"decision": "block", "reason": REQUEST}


def continuing(session_id, turn):
    """True while the request Brief made in this turn runs: the tool calls of it are no work of the session's."""
    record = _record(session_id)
    return (bool(turn) and record.get("turn") == turn and record.get("state") == "asked"
            and time.time() - float(record.get("asked") or 0) < WAIT + 30)


def _drop(session_id, turn=None):
    key = vc_state.session_key(session_id)
    if key not in _load():
        return
    with _Locked():
        records = _load()
        record = records.get(key)
        if isinstance(record, dict) and (turn is None or record.get("turn") == turn) and record.get("state") == "asked":
            record.pop("reply", None)
            record["state"] = "dropped"
            _save(records)


def moved_on(session_id):
    """The user's next prompt: a reply held for a spoken version that never came is not read any more."""
    _drop(session_id)


def stopped(session_id, turn):
    """The user stopped the turn (Interrupt): its held reply is not read."""
    _drop(session_id, turn)


def forget(session_id):
    """The session ended: its record goes."""
    key = vc_state.session_key(session_id)
    if key not in _load():
        return
    with _Locked():
        records = _load()
        if records.pop(key, None) is not None:
            _save(records)


def watch(session_id, turn, read, wait=None):
    """Wait for the turn Brief went on with to end; when it has not ended after WAIT, hand the held reply to `read`.

    Run in a process of its own, after the hook has answered. Return True when it read the reply.
    """
    deadline = time.time() + (WAIT if wait is None else wait)
    while time.time() < deadline:
        time.sleep(POLL)
        record = _record(session_id)
        if record.get("turn") != turn or record.get("state") != "asked":
            return False
    key = vc_state.session_key(session_id)
    with _Locked():
        records = _load()
        record = records.get(key)
        if not (isinstance(record, dict) and record.get("turn") == turn and record.get("state") == "asked"):
            return False
        held = _text(record.pop("reply", ""))
        record["state"] = "fell"
        _save(records)
    if held.strip():
        read(held)
        return True
    return False


def describe():
    """The request as the add-on's docs quote it."""
    return json.dumps(block_output(), ensure_ascii=False)
