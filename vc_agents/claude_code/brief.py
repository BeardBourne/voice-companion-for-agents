#!/usr/bin/env python3
"""Brief mode: you hear the agent's own spoken version of each final reply.

Nothing is asked of the agent during a turn, and the reply on screen stays as
it was written. When the turn ends, the Stop hook goes on with it once: it hands
Claude Code a request (`hookSpecificOutput.additionalContext`, REQUEST here)
that asks the agent to call the speak tool with a short, conversational spoken
version of its reply and to write nothing else. The speak tool reads it as a
final reply, so Previous and Next reach it. Updates and steps go through the
rulebook, as the ladder says.

The speak tool comes from the plugin's own server, the pinned engine's `vc mcp`,
declared in .claude-plugin/plugin.json. Claude Code names a tool of a plugin's
server `mcp__plugin_<plugin>_<server>__<tool>`, which is SPEAK_TOOL, and may
hold it back until a tool search loads it; the request says how. A session
connects the server when it starts, so a session that was open before the
plugin declared it has no speak tool. There the agent cannot do what it is
asked: a turn with no spoken version reads its reply as written, and after
MISSES such turns in a row the session says so once (`brief.unavailable` in the
word list) and reads its replies as Read does from then on, until a new session
or `/vc brief` there. One turn alone is no sign: a model may simply answer in
text once.

At a Stop of the session that has the voice (`at_stop`):
  * The first Stop of a turn asks, once. The turn is remembered by its
    `prompt_id`, the reply is held until the turn ends, and the reply hook marks
    the reply as read before the turn goes on.
    When the turn ends on the desktop app's next-step box with reply buttons,
    the request asks the agent to end on the box's question and say its choices
    in the buttons' own words (CHOICES). The same Stop sent again does nothing
    ("again"): the request runs.
  * The Stop that ends the turn Brief went on with (`stop_hook_active`) reads
    nothing: what the agent wrote after the request is not a reply. When the
    agent never called the speak tool, the held reply is read as written. When
    the spoken version did not name the box's choices after all, their line is
    said right after it, as Read says it after the question ("Choices: yes read
    them, or not now."), and so it is when the turn ends on an error after the
    speak call.
  * Read reads the reply as written when there is nothing to ask for: no
    `prompt_id` (no guard against asking twice), a reply that is already a few
    plain sentences, an empty reply, plan mode, the voice off, a session where
    Brief did not work, or a turn that another hook went on with.
The user may move to another session while the request runs: the speak call is
then refused (MOVED), and the Stop that ends the turn pings the held reply, as a
session without the voice does (`ends_elsewhere`). It does so after a speak call
that came before the move too, since the user's message stopped that reading. A
turn whose request ends on an error (StopFailure) reads the held reply as written
(`at_failure`).

The speak tool's permission (`before_speak`, at PreToolUse): Brief's own call,
the first one in the turn Brief asked in, is allowed, and a second one there is
refused. Every other call is left to Claude Code's permissions and the user's,
except a speak tool of an older setup of Voice Companion, which is refused
(`retired`, RETIRED). While the request runs (`continuing`), the reply hook reads
nothing of the turn: the agent's tool search and its speak call are not updates.

The records are brief-state.json in the state folder, one per session: the turn
Brief asked in and when, whether the agent called the speak tool, whether the spoken
version it gave ends on a question for the user (Confirm takes a plain yes after it
as that question's answer: `asked_aloud`), whether it leaves the reply buttons of
the turn's next-step box unnamed, so that their line of choices is said after it
(`take_choices`, with the time of the call, which finds the spoken version in the
list), whether that turn ended (with digests of the text Brief asked on and of the
last text, to know those Stops if they come again), the reply held until that turn
ends (a few seconds), how many turns in a row went without a spoken version, and
whether the session reads its replies as written because Brief did not work there.
"""
import json
import os
import re
import time

from voice_companion import platforms
from voice_companion import state as vc_state
from vc_agents import modes
from vc_agents import pings
from vc_agents import prompts

# The plugin's name in .claude-plugin/plugin.json, and the name of its speak server there.
PLUGIN = "voice-companion"
SERVER = "voice-companion"


def tool_name(plugin, server, tool):
    """The name an agent sees for a tool of a plugin's server: a character outside A-Z, a-z, 0-9, _ and - is _."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", "mcp__plugin_%s_%s__%s" % (plugin, server, tool))


SPEAK_TOOL = tool_name(PLUGIN, SERVER, "speak")
# Any speak tool of a server named after Voice Companion: SPEAK_TOOL, and the one of an older setup, such as the
# server the Claude app ran for its Code tab until it is quit and opened again (mcp__voice-companion__speak). That
# one tells the agent to speak after every reply, and its older engine retires this one's controllers.
_ANY_SPEAK = re.compile(r"^mcp__[\w-]*voice[-_]companion[\w-]*__speak$")

# What the agent is asked at the end of a turn. It is not said, so it is not a line of the engine's word
# list: it names the tool the way Claude Code shows it, with Claude Code's tool search, and no theme may
# change what the agent is asked. The user sees it in the transcript at every turn, so it stays short.
REQUEST = (
    "Brief mode: this reply will be heard, not read. Call `{tool}` once with a spoken version as `text`: the "
    "reply's language, at most six short sentences, outcome first, one idea each; name things by what they do, "
    "never by path, code or link; if the user must decide, end on that one question. Write nothing else. If it "
    "isn't loaded, load it with ToolSearch `select:{tool}`. If missing, end the turn."
).format(tool=SPEAK_TOOL)
# Added to the request when the turn ends on the question of the desktop app's next-step box with reply buttons: a
# listener who does not look hears what a click would answer. Said in the spoken version, the choices come in the
# agent's own voice, right after the question; the reply hook says a line of them after it only when they are not
# named (reply_hook._say_choices). A comma inside a choice is said as a pause, as the commas between them are, so
# "Yes, read them, or not now" would sound like three choices.
CHOICES = ("This turn ends on the question of your next-step box, with the reply buttons {labels}: end the spoken "
           "version on that question, then say its choices in the buttons' own words, the last after your language's "
           "word for \"or\", with no comma inside a choice, since the commas tell them apart. Say nothing after the "
           "last choice.")
# Shown to the agent when it calls the speak tool a second time in the turn Brief asked in.
ONCE = "Voice Companion has the spoken version of this reply already. Write nothing more, and end your turn."
# Added next to the result of Brief's allowed call (PreToolUse `additionalContext`): the request stays in the
# conversation, and a model that reads it again after the call would give the spoken version twice. This line
# sits at the moment the model decides whether to go on, so it is the one it is most likely to heed.
SAID = ("Voice Companion Brief: the turn's spoken version is delivered. The turn is complete: write nothing "
        "more, and do not call the speak tool again.")
# Shown to the agent when it calls the speak tool for Brief after the user moved to another session: the spoken
# version would be read there, in the middle of what that session says. The reply is pinged instead.
MOVED = "The user moved to another session, so no spoken version is needed now. Write nothing more, and end your turn."
# Shown to the agent when it calls the speak tool of an older setup of Voice Companion (see _ANY_SPEAK). Its server
# asks for a call at the end of each reply, but a model may call it in the middle of its work too, so the words fit
# both: the agent goes on as it would have, and only a comment on the refusal is asked against. What it writes after
# the refusal is no reply all the same (reply_hook reads the reply it wrote with the call).
RETIRED = ("Voice Companion reads your replies aloud by itself, so this older speak tool is not used any more. "
           "Do not call it again and do not mention it; go on as if it had run.")
_REASONS = {"deny": ONCE, "moved": MOVED, "retired": RETIRED}
# Printed by `vc brief` after the line of the rung.
CHOSEN = ("At the end of each turn the agent is asked once for a short spoken version of its reply, which it "
          "gives to the speak tool. A session that was open before this version of Voice Companion was installed "
          "has no speak tool, so there a reply is read in full: start a new session to hear replies in brief.")
# A note of `vc status` in a session where Brief did not work.
NOT_HERE = ("Replies in brief did not work in this session, so they are read in full. "
            "Start a new session for them, or type /vc brief on to try again here.")

STATE = os.path.join(vc_state.VC_HOME, "brief-state.json")
LOCK = os.path.join(vc_state.VC_HOME, "brief-state.lock")
MAX_SESSIONS = 20
# A request older than this is not running any more, whatever its record says: the turn was interrupted.
RUNNING_FOR = 600.0
# After this many turns in a row with no spoken version, the session reads its replies as written: it has no
# speak tool, or its model will not call it.
MISSES = 2

# A reply this short and this plain is its own spoken version: asking for one would cost the user a
# model turn of waiting, to hear about the same words. Anything for the eye (code marks, a path, a link,
# a list, a table, a heading) makes a reply worth a spoken version. The length is in bytes of UTF-8, so
# that a reply in a script without spaces between its words is held to about the same time.
PLAIN_WORDS = 40
PLAIN_BYTES = 300
_FOR_THE_EYE = re.compile(r"[`*_#|<>\[\]{}\\/=~^$@]|https?:|^[ \t]*(?:[-+>]|\d+[.)])[ \t]", re.M)


def plain_enough(reply):
    """True for a reply that is its own spoken version: a few plain sentences, with nothing for the eye."""
    text = (reply or "").strip()
    return (bool(text) and len(text.encode("utf-8")) <= PLAIN_BYTES and len(text.split()) <= PLAIN_WORDS
            and not _FOR_THE_EYE.search(text))


def request(replies=(), heard=None):
    """What the agent is asked: REQUEST, and CHOICES with the labels of the reply buttons `replies` when there is a
    line of them to say, as the voice says it with `heard` (prompts.choices_line)."""
    labels = [label for label in (replies if isinstance(replies, (list, tuple)) else ()) if isinstance(label, str)]
    if not prompts.choices_line(labels, heard=heard):
        return REQUEST
    quoted = ["\u201c%s\u201d" % " ".join(label.split()) for label in labels]
    return REQUEST + " " + CHOICES.format(labels=", ".join(quoted[:-1]) + " and " + quoted[-1])


def fallback_note():
    """A line for the agent when the last reading was read by the system voice, not the chosen one.

    The controller leaves `last-fallback.json` when a voice fails and the plainest
    voice of the language reads instead (controller._note_fallback). The note is
    taken once, so it goes with the next Stop and the agent tells the user: a
    degradation to the system voice must never be silent.
    """
    path = os.path.join(vc_state.VC_HOME, "last-fallback.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            note = json.load(handle)
        os.replace(path, path + ".shown")
    except (OSError, ValueError):
        return ""
    voice = str(note.get("voice") or "the chosen voice")
    fallback = str(note.get("fallback") or "the system voice")
    reason = " ".join(str(note.get("message") or "").split())[:160]
    line = "The last reading was read by %s, not %s" % (fallback, voice)
    if reason:
        line += ": " + reason
    return line + ". Tell the user the voice is degraded, and check it with the test command."


def stop_output(replies=(), heard=None):
    """What the Stop hook writes for Claude Code to go on with the turn: the request, as added context.

    Added context goes on with the turn quietly. A `decision: block` would show as a hook error, with the
    request as a message of the user's. `replies` are the labels of the reply buttons of the turn's next-step
    box (see request). A reading that fell back to the system voice is told with it (fallback_note).
    """
    text = request(replies, heard)
    note = fallback_note()
    if note:
        text += " " + note
    return {"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": text}}


def permission_output(decision):
    """What the PreToolUse hook writes for a call of the speak tool: "allow", or a refusal with its reason.

    A refusal is "deny" (a second call), "moved" (the user moved to another session) or "retired" (the
    speak tool of an older setup). An allowed call carries SAID next to its result: the request would
    otherwise still be in the conversation, and a model may read it again after the call.
    """
    answer = {"hookEventName": "PreToolUse", "permissionDecision": "allow" if decision == "allow" else "deny"}
    if decision == "allow":
        answer["additionalContext"] = SAID
    else:
        answer["permissionDecisionReason"] = _REASONS.get(decision, ONCE)
    return {"hookSpecificOutput": answer}


def retired(name):
    """True for the speak tool of an older setup of Voice Companion: one of its name other than SPEAK_TOOL."""
    return isinstance(name, str) and name != SPEAK_TOOL and bool(_ANY_SPEAK.match(name))


# --- the records ---------------------------------------------------------------------

class _Locked:
    """Hold the lock of the records: the hooks of one event run at the same time."""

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


def _load():
    return vc_state.read_json(STATE)


def _get(records, session_id):
    found = records.get(vc_state.session_key(session_id))
    return dict(found) if isinstance(found, dict) else {}


def _put(records, session_id, record):
    record["at"] = time.time()
    records[vc_state.session_key(session_id)] = record
    if len(records) > MAX_SESSIONS:
        def seen(key):
            value = records[key]
            return float(value.get("at") or 0) if isinstance(value, dict) else 0.0
        for key in sorted(records, key=seen)[:-MAX_SESSIONS]:
            records.pop(key, None)
    vc_state.write_json(STATE, records)


def _text(value):
    return value if isinstance(value, str) else ""


def _digest(text):
    """A short stable name for a text, to know a Stop again without keeping its words."""
    import hashlib
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]


def _running(record):
    return time.time() - float(record.get("asked") or 0) < RUNNING_FOR


def continuing(session_id, prompt_id):
    """True while Brief's request runs in this turn: from the Stop that asked until the turn ends."""
    if not prompt_id or not os.path.exists(STATE):
        return False
    record = _get(_load(), session_id)
    return record.get("turn") == prompt_id and not record.get("ended") and _running(record)


def cannot_brief(session_id):
    """True when this session reads its replies as written because Brief did not work there."""
    return bool(session_id) and os.path.exists(STATE) and bool(_get(_load(), session_id).get("off"))


def retry(session_id):
    """`vc brief` in a session: Brief is tried there again, even where it did not work before.

    The turns that went without a spoken version are counted again from none, also when they were
    too few to set Brief aside: a miss before the user chose Brief again says nothing of it now.
    """
    if not session_id or not os.path.exists(STATE):
        return
    if not {"off", "misses"} & set(_get(_load(), session_id)):
        return
    with _Locked():
        records = _load()
        record = _get(records, session_id)
        if "off" in record or "misses" in record:
            record.pop("off", None)
            record.pop("misses", None)
            _put(records, session_id, record)


def drop_held(session_id):
    """The user sent a new message: a reply still held for a turn that never ended (it was interrupted) goes."""
    if not os.path.exists(STATE) or "reply" not in _get(_load(), session_id):
        return
    with _Locked():
        records = _load()
        record = _get(records, session_id)
        if record.pop("reply", None) is not None:
            _put(records, session_id, record)


def forget(session_id):
    """The session starts or comes back, with its tool servers connected anew: its record goes."""
    key = vc_state.session_key(session_id)
    if not os.path.exists(STATE) or key not in _load():
        return
    with _Locked():
        records = _load()
        if records.pop(key, None) is not None:
            vc_state.write_json(STATE, records)


# --- the Stop -------------------------------------------------------------------------------

def at_stop(data, config):
    """Brief's part of a Stop in the session that has the voice.

    Return None to leave the Stop to Read, which reads the reply as written.
    Otherwise Brief has the Stop: "asked" when it asks for a spoken version (the
    hook then writes `stop_output()`), "spoken" when the turn it went on with
    ended and nothing is to be read, or that Stop came again, "again" for the
    Stop it asked at, sent again, which changes nothing, and ("missed", reply)
    when the turn it went on with ended with no call of the speak tool, so that
    the reply it held is read as written. ("off", reply) is the miss that sets
    Brief aside in the session: the MISSES-th in a row.
    """
    session_id = str(data.get("session_id") or "unknown")
    prompt_id = _text(data.get("prompt_id"))
    reply = _text(data.get("last_assistant_message"))
    asking = modes.briefs(config)
    if not prompt_id or not (asking or os.path.exists(STATE)):
        return None
    with _Locked():
        records = _load()
        record = _get(records, session_id)
        ours = record.get("turn") == prompt_id
        if ours and record.get("ended"):
            if record.get("last") == _digest(reply):
                return "spoken"  # the Stop that ended Brief's turn, once more
            if not data.get("stop_hook_active") and record.get("first") == _digest(reply):
                return "again"  # the Stop Brief asked at, sent again after the turn ended
            return None  # another hook went on with the turn after Brief: what it ended on is read as written
        if data.get("stop_hook_active"):
            if not ours:
                return None  # another hook went on with this turn: what it ended on is read as written
            missed = not record.get("spoke")
            held = record.pop("reply", "")
            record.update(ended=True, last=_digest(reply))
            if not missed:
                record.pop("misses", None)
            elif not record.get("moved"):  # the user moved away and back: no sign of the agent's
                record["misses"] = int(record.get("misses") or 0) + 1
                if record["misses"] >= MISSES:
                    record["off"] = True
            _put(records, session_id, record)
            if not missed:
                return "spoken"
            return ("off", held) if record.get("off") else ("missed", held)
        if ours:
            # The same Stop again: Brief asked in this turn already, never asks twice, and its request runs. Nothing
            # of the turn's end is done: its next-step box stays for that end, and so does its heartbeat.
            return "again"
        if (not asking or record.get("off") or vc_state.is_disabled() or data.get("permission_mode") == "plan"
                or not reply.strip() or plain_enough(reply)):
            return None
        fresh = {"turn": prompt_id, "asked": time.time(), "reply": reply, "first": _digest(reply)}
        if record.get("misses"):
            fresh["misses"] = record["misses"]  # the turns in a row with no spoken version go on counting
        _put(records, session_id, fresh)
    return "asked"


def held_reply(data):
    """The reply Brief holds for the turn this Stop ends, when Brief went on with that turn; None otherwise.

    It is what the turn ended on, for the record of where the session stands: what the agent wrote
    after the request is not.
    """
    prompt_id = _text(data.get("prompt_id"))
    if not prompt_id or not data.get("stop_hook_active") or not os.path.exists(STATE):
        return None
    record = _get(_load(), str(data.get("session_id") or "unknown"))
    if record.get("turn") != prompt_id or record.get("ended") or not _running(record):
        return None
    return _text(record.get("reply"))


def asked_aloud(data):
    """True when this Stop ends a turn Brief went on with, and the spoken version the agent gave in it ends on a
    question for the user (`before_speak` keeps that as a flag); False otherwise.

    The reply on screen may ask nothing while the spoken version, which the user heard, does.
    """
    prompt_id = _text(data.get("prompt_id"))
    if not prompt_id or not data.get("stop_hook_active") or not os.path.exists(STATE):
        return False
    record = _get(_load(), str(data.get("session_id") or "unknown"))
    return (record.get("turn") == prompt_id and not record.get("ended") and _running(record)
            and bool(record.get("spoke") and record.get("asks")))


def ends_elsewhere(data):
    """A Stop of a session that lost the voice while Brief's request ran there: that turn ends here.

    Return the reply Brief held, to be pinged as the turn's reply, as every other session's turn is.
    That holds when the spoken version was handed over before the user moved too: the user's message
    in the other session stopped what this one was reading, which a spoken version still was, and
    the ping lets Play read the reply there. "" for that Stop once more, which pings nothing; None when
    this Stop does not end a turn Brief went on with.
    """
    session_id = str(data.get("session_id") or "unknown")
    prompt_id = _text(data.get("prompt_id"))
    reply = _text(data.get("last_assistant_message"))
    if not prompt_id or not data.get("stop_hook_active") or not os.path.exists(STATE):
        return None
    with _Locked():
        records = _load()
        record = _get(records, session_id)
        if record.get("turn") != prompt_id:
            return None
        if record.get("ended"):
            return "" if record.get("last") == _digest(reply) else None
        kept = record.pop("reply", "")
        record.update(ended=True, last=_digest(reply))
        if record.get("spoke"):
            record.pop("misses", None)  # the agent gave its spoken version: Brief works in the session
        _put(records, session_id, record)
    return kept


def at_failure(data):
    """The turn ended on an error (StopFailure) while Brief's request ran: no spoken version will come.

    Return the reply Brief held, to be read as written, and end the turn; None when Brief went on with
    no turn here or its spoken version came. An error is no sign that Brief does not work in the
    session, so it is not counted as a miss. A StopFailure without a `prompt_id` is the running turn's.
    """
    session_id = str(data.get("session_id") or "unknown")
    prompt_id = _text(data.get("prompt_id"))
    if not os.path.exists(STATE):
        return None
    with _Locked():
        records = _load()
        record = _get(records, session_id)
        if not record.get("turn") or record.get("ended") or not _running(record):
            return None
        if prompt_id and record.get("turn") != prompt_id:
            return None
        kept = record.pop("reply", "")
        record.update(ended=True, last=_digest(_text(data.get("last_assistant_message"))))
        _put(records, session_id, record)
    return None if record.get("spoke") else (kept or None)


# --- the speak tool ----------------------------------------------------------------------------

def before_speak(data, owns=True, replies=(), heard=None):
    """The permission for a call of the speak tool, at PreToolUse.

    "allow" for Brief's own call, the first in the turn Brief asked in; "deny"
    for a second call there; "moved" for Brief's call in a session that no longer
    has the voice (`owns` false): the user moved on, and the spoken version would
    be read in the session they moved to. None for any other call, which Claude
    Code's permissions and the user's decide. The reply stays held until the turn
    ends: a turn that goes wrong after the call still has it. `replies` are the
    labels of the reply buttons under the question the turn ended on, in the
    desktop app's next-step box: whether the spoken version leaves them to a line
    of choices after it is kept as a flag (take_choices), judged on what the voice
    says of it, which `heard` makes of a text (prompts.choices_line).
    """
    session_id = str(data.get("session_id") or "unknown")
    prompt_id = _text(data.get("prompt_id"))
    if not continuing(session_id, prompt_id):
        return None
    with _Locked():
        records = _load()
        record = _get(records, session_id)
        if record.get("turn") != prompt_id or record.get("ended"):
            return None
        if record.get("spoke"):
            return "deny"
        if not owns:
            record["moved"] = True
            _put(records, session_id, record)
            return "moved"
        record["spoke"] = True
        # Whether the spoken version ends on a question for the user, as a flag and never its words: the request asks
        # for one when the user must decide something, so the user may hear a question the reply on screen does not
        # ask, and Confirm takes a plain yes after it as that question's answer (asked_aloud).
        tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
        spoken = _text(tool_input.get("text"))
        if pings.ending_question(spoken):
            record["asks"] = True
        # The same for the reply buttons of the next-step box: the listener hears the choices after the spoken version,
        # at the Stop that ends the turn, unless it names them all itself. The flag is the time of this call: the
        # spoken version is the first final reply the speak tool adds to the list after it.
        if prompts.choices_line(replies, spoken, heard):
            record["choices"] = time.time()
        _put(records, session_id, record)
    return "allow"


def take_choices(data):
    """Once, at the Stop that ends a turn Brief went on with, or at its StopFailure, when the spoken version the agent
    gave there did not name the reply buttons under the turn's question: the time of the speak call, after which the
    reply hook finds the spoken version and says the line of choices right after it. None otherwise.

    The flag goes as it is taken, so the same Stop again says no second line, and a Stop that
    is not the end of Brief's turn takes nothing. A StopFailure is the running turn's, as in
    at_failure, and without a `prompt_id` that is the turn Brief asked in last, if it still runs.
    """
    prompt_id = _text(data.get("prompt_id"))
    session_id = str(data.get("session_id") or "unknown")
    failed = data.get("hook_event_name") == "StopFailure"
    if not (failed or (prompt_id and data.get("stop_hook_active"))) or not os.path.exists(STATE):
        return None
    if not _get(_load(), session_id).get("choices"):
        return None
    with _Locked():
        records = _load()
        record = _get(records, session_id)
        if (prompt_id and record.get("turn") != prompt_id) or (failed and not _running(record)):
            return None
        since = record.pop("choices", None)
        if not since:
            return None
        _put(records, session_id, record)
    return since if isinstance(since, (int, float)) and not isinstance(since, bool) else None


def ready(session_id, config, patience=None):
    """Have this session's controller listen before the speak tool reads, when this session has the voice.

    The speak tool reads into the controller of the session that has the voice
    when one listens, and into a shared one otherwise, where this session's
    Previous and Next would not reach the spoken version. Return True when it listens.
    """
    from voice_companion import client
    from voice_companion import ownership
    from voice_companion import voices
    if vc_state.is_disabled() or ownership.owner() != vc_state.session_key(session_id):
        return False
    if patience is not None:
        client.PATIENCE = patience
    if client.is_available(session_id):
        return True
    return client.ensure_controller(session_id, config.get("voice") or voices.AUTO,
                                    vc_state.speech_rate(config))
