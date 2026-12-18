#!/usr/bin/env python3
"""Read Claude Code's replies aloud: the ladder, and the hooks of Brief.

Registered on PreToolUse and Stop.

Stop reads the final reply from `last_assistant_message`, whole and as the agent
wrote it: the rulebook makes speech of it, and nothing is split, cut short or
left out for length. PreToolUse reads what the agent wrote before a tool call,
its updates, when the ladder is at updates or above (see modes.py), and says
a question or a plan that the tool call puts to the user as a prompt line, at
every rung (see prompts.py). At the rung of steps it then says the step the
call starts, when it read nothing for that call (see step_hook.py). The labels
are in cues.py. The question of the desktop app's next-step box is read after
the reply, with the choices of its reply buttons after it. With Brief on the
Stop asks the agent for a spoken version instead, and PreToolUse allows the
speak tool for it (see brief.py); the choices follow the spoken version. In every
mode PreToolUse refuses the speak tool of an older setup of Voice Companion, and
the Stop of that turn takes the reply the agent wrote with the call, not a
comment on the refusal after it.

Only the session that owns the voice reads, the one the user last sent a message
in (see sessions.py). Every other session pings through the owner's voice: at
Stop, a ping with its name and the first paragraph of its reply, and what
waits for the user; at a question or a plan, the line of what waits. In Ping
mode the owner's own turn ends with a ping too, and no update is read. Play
reads the reply the last ping announced: it goes with the ping. Every event
also writes the session's record of where it stands, for Next, and a Stop
tells Confirm whether the turn ended on a question for the user, so that a
plain yes or no after it is that question's answer, and so is a click on one
of the reply buttons the desktop app shows under it (see confirm.py).

Each transcript block is spoken at most once, keyed by its uuid. The hook state
also keeps, for each session, where its turn stands, so that "Update." is said
once at the start of a run of updates. The hook stays small: parse, dedupe,
render, hand off to the playback controller, return.
"""
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]

from voice_companion import platforms  # noqa: E402

# Every tool call in every session runs this file, and most sessions do not
# have the voice: they only write where they stand and ping. So only what the
# gate needs is loaded here. The rulebook, the voices and the rest are loaded where they are used,
# once a session really has something to say.
from voice_companion import ownership  # noqa: E402
from voice_companion import state as vc_state  # noqa: E402
from vc_agents import harness  # noqa: E402
from vc_agents import kinds  # noqa: E402
from vc_agents import modes  # noqa: E402
from vc_agents import pings  # noqa: E402
from vc_agents import settings  # noqa: E402
from vc_agents.claude_code import brief  # noqa: E402
from vc_agents.claude_code import context  # noqa: E402
from vc_agents.claude_code import sessions  # noqa: E402


def say_commands(text):
    """The typed command as the voice says it. The rulebook reads "/vc" as a path, so it becomes its words."""
    return re.sub(r"(?<![\w/])/vc(?![\w/-])", "slash V C", text or "")


def prepare_text(text, language, voice_language, config):
    try:
        from voice_companion import prepare
    except Exception:  # keep the hook alive if the engine is missing
        return re.sub(r"\s+", " ", text or "").strip()
    return prepare.prepare(text, language, voice_language, config)


# A command to the voice in a prepared text, such as a pause: "[[slnc 200]]".
_VOICE_COMMAND = re.compile(r"\[\[[^\]]*\]\]")


def hearing(text, config):
    """What the voice says of a text, and of the words said with it: a function, in the languages of `text`.

    The rulebook leaves out a table and a code block, says a path or a link as "this" and
    spells out "CI": a reply's words are compared with a reply button's label as they are
    heard (prompts.choices_line), not as they are written. None when the engine cannot tell
    the languages: the words are compared as written then.
    """
    try:
        language, voice_language = _languages(text or "", config)
    except Exception:
        return None

    def heard(words):
        return _VOICE_COMMAND.sub(" ", prepare_text(say_commands(words), language, voice_language, config))
    return heard


STATE = os.path.join(vc_state.VC_HOME, "hook-state.json")
STATE_LOCK = os.path.join(vc_state.VC_HOME, "hook-state.lock")
MAX_REMEMBERED = 500
MAX_PENDING_QUESTIONS = 20


# --- transcript ----------------------------------------------------------

def collect_turn(transcript_path):
    """Return (turn_id, [(uuid, text, epoch), ...]) for the latest turn; see transcript.py."""
    from vc_agents.claude_code import transcript
    return transcript.collect_turn(transcript_path)


def wait_until_stable(path, quiet=0.25, max_wait=3.0):
    last, since, deadline = -1, time.time(), time.time() + max_wait
    while time.time() < deadline:
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        now = time.time()
        if size != last:
            last, since = size, now
        elif now - since >= quiet:
            return
        time.sleep(0.05)


# --- hook state ------------------------------------------------------------

def _digest(seed):
    """A short stable name for a reading. Never fails on odd characters."""
    import hashlib
    return hashlib.sha1(seed.encode("utf-8", "replace")).hexdigest()[:16]


def _state_lock():
    vc_state.ensure_dirs()
    return open(STATE_LOCK, "a+", encoding="utf-8")


def load_state():
    try:
        with open(STATE, "r", encoding="utf-8") as handle:
            state = json.load(handle)
            if isinstance(state, dict):
                return state
    except (OSError, ValueError):
        pass
    return {}


def save_state(state):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(state, handle)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, STATE)


# --- the question that ends a turn ----------------------------------------------
# A question or a plan that a tool call puts to the user is a prompt line, said when the call
# starts (prompts.py, and main below). The desktop app's wrap-up box carries a question that
# blocks nothing, so it is kept, with its turn, until the reply ends that turn, and read after
# it. The box shown again in the turn with no question drops it. The labels of the reply
# buttons under the question are kept with it: they are said after the question, as a line of
# choices (prompts.choices_line), and the turn's Stop passes them on to Confirm, which takes a
# click on one as the question's answer. The Stop that reads the question takes it, and it
# stays for that Stop alone: the same Stop again, which Claude Code may send, finds the same
# question and labels, so it reads nothing twice and tells Confirm the same.

def _plain(text):
    """Letters and digits only, in any writing system, for comparing wording."""
    return re.sub(r"[\W_]+", " ", (text or "").lower()).strip()


# Where a text ends a sentence or a line: the pieces that a question must match whole.
_PIECE_ENDS = re.compile(r"[.!?;:…。！？；：\n]+")


def _pieces(text):
    return [piece for piece in (_plain(part) for part in _PIECE_ENDS.split(text or "")) if piece]


def _said_whole(stem, pieces):
    """True when the words of a question are a run of whole pieces of the text.

    A question that only sits inside a longer sentence is not asked: "Go?" is not
    asked by "Good, going ahead."
    """
    words = _plain(stem)
    for start in range(len(pieces)):
        run = ""
        for piece in pieces[start:]:
            run = (run + " " + piece).strip()
            if run == words:
                return True
            if len(run) >= len(words):
                break
    return False


def unasked(text, question):
    """What of a question the text does not already ask, as one text. Empty when it asks all of it."""
    stems = [part for part in (question or "").split("\n\n") if part.strip()]
    pieces = _pieces(text)
    return "\n\n".join(stem for stem in stems if _plain(stem) and not _said_whole(stem, pieces))


def add_question(text, question):
    """Append a question unless the text already asks it."""
    missing = unasked(text, question)
    return (text.rstrip() + "\n\n" + missing).strip() if missing else text


# The marks that end a label: the colon of "Question: ...", and the wide one of Chinese and Japanese lines.
_LABEL_COLONS = (":", "：")


def _with_beat(line, key, **fields):
    """A line of the word list `key`, as `prompts` made it, said with a beat of its own after its label.

    "Question: Which name?" has a comma and 250 ms between its label and its words, which a listener hears as one
    breath with them. A label in bold at the start of a paragraph ("**Push:** it works") gets a comma and the
    rulebook's PAUSE_LABEL, 400 ms, so the label is put in bold: that is how the pause is asked for. A pause command
    of our own, `[[slnc 400]]`, would not do: the rulebook opens up every `[[` it is given as written text, so that
    nothing written is ever obeyed (render._guard_source), and it would be said, with the 250 ms still there.
    The mark is for the voice alone: the lines of `prompts` are shown as well (the `waits` of the app) and stay as
    they are.

    The label is what the word list says before the first of the line's fields, `fields`, which are filled with
    a mark that no language has: that way every language and every theme has its own. The colon after it is an
    ASCII one inside the bold, in every language: it is the only one the rulebook finds. A label that does not end
    in a colon ends in a stop of its own already (the Japanese "質問です。") and stays as it is, and so does a line
    that does not begin with its label.
    """
    from vc_agents import prompts
    label = re.split(r"[\x00\x01]", prompts.words.say(key, **fields), maxsplit=1)[0]
    name = label.rstrip()
    if not (line.startswith(label) and name.endswith(_LABEL_COLONS)):
        return line
    name = name[:-1].rstrip()
    if not 0 < len(name) <= 60 or re.search(r"[*_\n]", name):
        return line  # a label that the rulebook's bold cannot carry
    return "**%s:** %s" % (name, line[len(label):].lstrip())


def _with_question(text, question, replies=(), heard=None):
    """The text, then the question that ends the turn as a question line, unless the text asks it already, then the
    choices of the reply buttons under that question, unless the voice says them all before: `heard` makes speech
    of a text as the voice does (see hearing).

    This is what the voice reads, and nothing shows it: each of the two lines is said with a beat after its label
    (see _with_beat). The choices are judged on the plain words of the lines, as a listener hears them.
    """
    from vc_agents import prompts
    missing = unasked(text, question)
    asked = prompts.question_line(missing) if missing else ""
    choices = prompts.choices_line(replies, (text.rstrip() + "\n\n" + asked).strip() if missing else text, heard)
    said = (text.rstrip() + "\n\n" + _with_beat(asked, "prompt.question", question="\x00")).strip() if missing else text
    if not choices:
        return said
    return (said.rstrip() + "\n\n" + _with_beat(choices, "prompt.choices", choices="\x00", last="\x01")).strip()


def remember_question(session_id, question, turn=None, replies=()):
    """Keep the question a tool put at the end of the turn `turn` (its `prompt_id`), for that turn's end, with the
    labels of the reply buttons under it, `replies`."""
    kept = {"text": question, "at": time.time()}
    if isinstance(turn, str) and turn:
        kept["turn"] = turn
    if replies:
        kept["replies"] = list(replies)
    with _state_lock() as lock:
        platforms.lock(lock)
        state = load_state()
        pending = state.get("questions")
        if not isinstance(pending, dict):
            pending = {}
        pending[vc_state.session_key(session_id)] = kept
        if len(pending) > MAX_PENDING_QUESTIONS:
            for key in sorted(pending, key=lambda k: pending[k].get("at", 0))[:-MAX_PENDING_QUESTIONS]:
                pending.pop(key, None)
        state["questions"] = pending
        save_state(state)


def forget_question(session_id):
    """Drop a question that was kept for the end of a turn that never came."""
    key = vc_state.session_key(session_id)
    if key not in (load_state().get("questions") or {}):
        return
    with _state_lock() as lock:
        platforms.lock(lock)
        state = load_state()
        pending = state.get("questions")
        if isinstance(pending, dict) and pending.pop(key, None) is not None:
            save_state(state)


def _kept_for(entry, turn, said=None):
    """The words of a kept question when it belongs to the turn `turn` that ends (its `prompt_id`); None otherwise.

    A question asked in a turn that never stopped, ended with Esc or by an error, is not the
    question of a later turn, such as one a task notice starts. A question kept for the very
    turn that ends is its question however long that turn took, as one Brief went on with
    may. A turn that is not known is no sign either way, and then a question older than the
    turn it belonged to is not worth reading. A question that a Stop of its turn took is that
    Stop's alone: only a Stop of the same turn that ended on the same words, `said`, finds it.
    """
    if not isinstance(entry, dict):
        return None
    asked_in = entry.get("turn")
    known = isinstance(turn, str) and turn and isinstance(asked_in, str) and asked_in
    if "taken" in entry:
        if not known or asked_in != turn or entry["taken"] != _digest(said or ""):
            return None
    elif known:
        if asked_in != turn:
            return None
    elif time.time() - float(entry.get("at") or 0) > 600:
        return None
    return entry.get("text") or None


def _question_of(entry, turn, said=None):
    """The words of a kept question and the labels of the reply buttons under it, when it belongs to the turn `turn`
    that ends (see _kept_for): (None, []) otherwise."""
    question = _kept_for(entry, turn, said)
    replies = entry.get("replies") if question else None
    return question, ([reply for reply in replies if isinstance(reply, str)] if isinstance(replies, list) else [])


def peek_question(session_id, turn=None, said=None):
    """The question kept for the end of this session's turn `turn`, without taking it, and the labels of the reply
    buttons under it: (None, []) when there is none. `said` are the words the turn ended on, which find the question
    again when a Stop that ended on them took it already (see _take_question)."""
    pending = load_state().get("questions")
    return _question_of(pending.get(vc_state.session_key(session_id)) if isinstance(pending, dict) else None, turn,
                        said)


def _take_question(state, session_id, turn=None, said=None):
    """Take the question kept for the end of this session's turn `turn`, with the labels of its reply buttons. (None,
    []) when there is none for this turn.

    It goes, whichever turn it was kept for, except for the Stop that takes it: when the turn
    is known it stays, marked with a digest of the words that Stop ended on, `said`, so that
    the same Stop again finds the same question (see _kept_for). Claude Code may send a Stop
    twice, and the second must neither read the reply again nor tell Confirm that the turn
    asked nothing. Any other Stop finds nothing, and the user's next message forgets it.
    """
    pending = state.get("questions")
    if not isinstance(pending, dict):
        return None, []
    key = vc_state.session_key(session_id)
    entry = pending.pop(key, None)
    found = _question_of(entry, turn, said)
    if found[0] is not None and isinstance(turn, str) and turn and entry.get("turn") == turn:
        entry["taken"] = _digest(said or "")
        pending[key] = entry
    return found


# --- speaking ------------------------------------------------------------------

def _languages(text, config, session_id=None):
    """(the language a text is written in, the language of the voice that reads it).

    A text too short to tell — "Listo." — is read in the language this session
    was last in, not in English: a bare word holds no evidence of its own.
    """
    from voice_companion import prepare
    fallback = "en"
    if session_id:
        from vc_agents.claude_code import sessions
        fallback = sessions.session_language(session_id)
    return prepare.languages_of(text, config, fallback=fallback)


def _enqueue_text(session_id, text, reading_id, kind, config, language="en", segments=None, follows=None):
    """Hand a reading to the playback controller. Return True when it was handed over or spoken.

    `segments` say the same reading in pieces, some of them cues (see cues.py); `text` is the
    reading without its cues. `follows` is the id of the reading a final reply is said right
    after, with nothing between them (the engine's controller._place).
    """
    if not text.strip():
        return False
    if vc_state.is_disabled():
        return False
    # The voice may have moved while this was being prepared. Starting a
    # controller now would let two sessions talk at once.
    holder = ownership.owner()
    if holder and holder != vc_state.session_key(session_id):
        return False
    import subprocess
    from voice_companion import client
    from voice_companion import voices
    from voice_companion import words
    from vc_agents.claude_code import sessions
    voice = config.get("voice") or voices.AUTO
    rate = vc_state.speech_rate(config)
    sessions.note_language(session_id, language)
    words.LANGUAGE = language if isinstance(language, str) and language else "en"
    result = client.enqueue(session_id, text, reading_id, voice, rate, kind=kind, language=language,
                            segments=segments, follows=follows)
    if result.get("ok"):
        return True
    if result.get("error") == "disabled" or vc_state.is_disabled():
        return False
    if result.get("sent") is False and client.is_available(session_id):
        # A controller of another version is still reading, and was asked to
        # leave. Speaking directly now would talk over it.
        vc_state.log("HOOK a controller of another version is still reading; this reading was not played")
        return False
    # A live controller may have accepted the reading but timed out before
    # replying. Never fall back to direct speech then; that would play it twice.
    if client.is_available(session_id):
        return False
    vc_state.log("HOOK controller unavailable, speaking directly")
    try:
        subprocess.run(
            voices.speech_command(voice, rate, language, config.get("voices")),
            input=text.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return True


# --- where a turn stands -------------------------------------------------------
# Kept for each session in the hook state, as counts and times and never words: which
# turn it is in, how many updates were read in it, whether a run of updates is open, and
# until when the voice has something to say. A run of updates is announced once, with
# "Update.", and a new run starts with a new turn, after a final reply, or after two
# minutes in which nothing was said.

MAX_SESSIONS = 20
RUN_GAP = 120.0


def _entry(state, session_id, now):
    """What the hook state keeps of one session."""
    sessions = state.get("sessions")
    if not isinstance(sessions, dict):
        sessions = state["sessions"] = {}
    entry = sessions.get(vc_state.session_key(session_id))
    if not isinstance(entry, dict):
        entry = sessions[vc_state.session_key(session_id)] = {}
    entry["at"] = now
    if len(sessions) > MAX_SESSIONS:
        for key in sorted(sessions, key=lambda k: sessions[k].get("at", 0))[:-MAX_SESSIONS]:
            sessions.pop(key, None)
    return entry


def _enter_turn(entry, turn_id, now):
    """A new prompt starts a new turn: nothing has been read in it yet, and what was still being read was stopped."""
    if turn_id and entry.get("turn") != turn_id:
        entry.update(turn=turn_id, updates=0, run=False)
        entry["until"] = min(float(entry.get("until") or 0), now)


def _opens_run(entry, now):
    """True when an update read now opens a run of updates, which is announced."""
    return not entry.get("run") or now - float(entry.get("until") or 0) > RUN_GAP


def _count_update(entry):
    """Count an update that is read: the run is open, and the turn has had one more."""
    entry["run"] = True
    entry["updates"] = int(entry.get("updates") or 0) + 1


def _spoke(session_id, seconds):
    """Remember that the voice has this long to go, for the quiet that ends a run of updates."""
    now = time.time()
    with _state_lock() as lock:
        platforms.lock(lock)
        state = load_state()
        entry = _entry(state, session_id, now)
        entry["until"] = max(float(entry.get("until") or 0), now) + max(0.0, seconds)
        save_state(state)


def remember_turn_blocks(state, blocks, turn_id):
    """Mark the latest turn's text blocks spoken after Stop handles them.

    Stop reads `last_assistant_message` directly, which does not mark the
    transcript UUIDs. Without this, a later PreToolUse (for example from
    background work) can see the same block as new and enqueue the reply again.
    """
    if not blocks:
        return
    if turn_id:
        state["turn"] = turn_id
    spoken = state.get("spoken", [])
    spoken_set = set(spoken)
    new = [uuid for uuid, _text, _stamp in blocks if uuid and uuid not in spoken_set]
    if new:
        state["spoken"] = (spoken + new)[-MAX_REMEMBERED:]


def mark_turn_read(session_id, transcript_path, drop_question=False, turn=None, said=None):
    """Mark the turn's text as read without reading it, as Brief does with a reply it has a spoken version of.

    The answer closes the run of updates, as a final reply that is read does. With
    `drop_question`, a question kept for the end of the turn `turn` goes too: the spoken
    version ends on the question itself when the user must decide something. `said` are the
    words the Stop ended on (see _take_question). Return the labels of the reply buttons
    under the question that went, for the line of choices said after the spoken version:
    [] when none went.
    """
    turn_id, blocks = (None, [])
    if transcript_path and os.path.exists(transcript_path):
        turn_id, blocks = collect_turn(transcript_path)
    replies = []
    with _state_lock() as lock:
        platforms.lock(lock)
        state = load_state()
        remember_turn_blocks(state, blocks, turn_id)
        _entry(state, session_id, time.time())["run"] = False
        if drop_question:
            replies = _take_question(state, session_id, turn, said)[1]
        save_state(state)
    return replies


def _finish_turn(message, session_id, transcript_path=None, turn_key=None, said=None):
    """What a turn's end needs before anything is said of it. None for a turn that has ended already.

    The question kept for the end of the turn is taken, the turn's text is marked as read, and
    the end is remembered, so that a second Stop of the very same turn says nothing: `said`
    are the words that Stop ended on, `message` when not given (see _take_question). Return
    (the question, the labels of the reply buttons under it, the reading's id, True when
    updates of the turn were read before it).
    """
    reply = (message or "").strip()
    turn_id, blocks = (None, [])
    if transcript_path and os.path.exists(transcript_path):
        turn_id, blocks = collect_turn(transcript_path)
    now = time.time()
    with _state_lock() as lock:
        platforms.lock(lock)
        state = load_state()
        question, replies = _take_question(state, session_id, turn_key, message if said is None else said)
        # The same words in a later turn are a new reply. Key on the turn so
        # only a second Stop for the very same turn counts as a duplicate.
        reading_id = _digest("\0".join((str(session_id), str(turn_key or turn_id or ""),
                                        add_question(reply, question))))
        stops = state.get("stops", [])
        duplicate = reading_id in stops
        after_updates = False
        if not duplicate:
            state["stops"] = (stops + [reading_id])[-MAX_REMEMBERED:]
            entry = _entry(state, session_id, now)
            after_updates = bool(turn_id) and entry.get("turn") == turn_id and int(entry.get("updates") or 0) > 0
            entry["run"] = False  # the answer closes the run of updates
        remember_turn_blocks(state, blocks, turn_id)
        save_state(state)
    return None if duplicate else (question, replies, reading_id, after_updates)


def _final_reading(reply, question, config, after_updates=False, replies=(), session_id=None):
    """The final reply as a voice reads it: (text, segments to send, the voice's language, seconds), or None.

    The question goes at the end, unless the reply asked it itself, and the choices of its reply
    buttons `replies` after it, unless the voice says them all in the reply or the question:
    judged on what it says, so that labels only a table or a code block holds are said.
    """
    from vc_agents import cues
    language, voice_language = _languages(reply, config, session_id)
    heard = hearing(reply, config) if replies else None
    whole = say_commands(_with_question(reply, question, replies, heard))
    text = prepare_text(whole, language, voice_language, config)
    if not text.strip():
        return None
    seconds = cues.speaking_seconds(text, vc_state.speech_rate(config), voice_language)
    segments = cues.final(whole, language, voice_language, config, after_updates=after_updates, seconds=seconds)
    return text, cues.sent(segments), voice_language, seconds


def read_final(message, session_id, transcript_path=None, turn_key=None, config=None, said=None):
    """Read the final reply whole, after its label when it needs one, and a question kept for the end of the turn,
    with the choices of its reply buttons. `said` are the words the Stop ended on (see _finish_turn)."""
    config = config or settings.load()
    finished = _finish_turn(message, session_id, transcript_path, turn_key, said)
    if finished is None or vc_state.is_disabled():
        return
    question, replies, reading_id, after_updates = finished
    made = _final_reading((message or "").strip(), question, config, after_updates, replies, session_id)
    if made is None:
        return
    text, segments, voice_language, seconds = made
    if _enqueue_text(session_id, text, reading_id, kinds.FINAL, config, voice_language, segments=segments):
        _spoke(session_id, seconds)


def read_aloud(text, session_id, reading_id, config):
    """Read a text the user asked Claude Code to show, such as /recap's summary, as a final reply is read.
    Return True when it was handed over."""
    made = _final_reading((text or "").strip(), None, config, session_id=session_id)
    if made is None or vc_state.is_disabled():
        return False
    spoken, segments, voice_language, seconds = made
    if _enqueue_text(session_id, spoken, reading_id, kinds.FINAL, config, voice_language, segments=segments):
        _spoke(session_id, seconds)
        return True
    return False


def ping_final(message, session_id, target, name, transcript_path=None, turn_key=None, config=None, said=None):
    """Say the end of a turn as a ping through the voice of `target`: who replied, and its first paragraph.

    What the user needs to do follows: the question kept for the end of the turn, or the one
    the reply ends on. The reply goes with the ping, prepared as a final reply is, so that Play
    reads it. `target` is the session that owns the voice; a session at the rung of ping is its own.

    The choices of the question's reply buttons are not in the ping, which stays short:
    it tells a listener away from the screen who is done and what they ask, between other
    readings, and past three pings they merge into one. The choices matter once the user
    answers, and the reply that goes with the ping has them after its question, so Play reads
    them. `said` are the words the Stop ended on (see _finish_turn).
    """
    config = config or settings.load()
    finished = _finish_turn(message, session_id, transcript_path, turn_key, said)
    if finished is None or vc_state.is_disabled():
        return
    question, replies, reading_id, _after_updates = finished
    reply = (message or "").strip()
    line = say_commands(pings.ping_line(name, reply, question))
    language, voice_language = _languages(line, config, session_id)
    text = prepare_text(line, language, voice_language, config)
    made = _final_reading(reply, question, config, replies=replies) if reply or question else None
    attached = None
    if made is not None:
        attached = {"reading_id": "reply-" + reading_id, "text": made[0], "language": made[2]}
        if made[1]:
            attached["segments"] = made[1]
    sessions.deliver(target, text, "ping-" + reading_id, kinds.PING, config, voice_language, reply=attached,
                     sender=session_id)


def read_updates(transcript_path, session_id, config=None, updates=True, since=None):
    """Read what the agent wrote since the last reading.

    The updates are read when `updates` is on: the ladder is at updates or above.
    Text that is passed over is marked as read all the same, so it is not read
    later. The first update of a run is announced with "Update." Return True when
    something was handed to the voice, so that the step of the same tool call is
    not said too.
    """
    from vc_agents import cues
    config = config or settings.load()
    audible, opens = [], False
    now = time.time()
    if transcript_path and os.path.exists(transcript_path):
        wait_until_stable(transcript_path)
        if updates and _waits_for_user(session_id):
            # A permission or a form for this call was asked meanwhile, and its line said: the text that led up to
            # it is passed over, as it is before a question or a plan (see main), so that the wait is the last
            # thing heard and the same thing is not said twice.
            updates = False
        with _state_lock() as lock:
            platforms.lock(lock)
            turn_id, blocks = collect_turn(transcript_path)
            state = load_state()
            spoken = state.get("spoken", [])
            spoken_set = set(spoken)
            new = [block for block in blocks if block[0] and block[0] not in spoken_set]
            if new:
                state["turn"] = turn_id
                state["spoken"] = (spoken + [uuid for uuid, _t, _s in new])[-MAX_REMEMBERED:]
            entry = _entry(state, session_id, now)
            _enter_turn(entry, turn_id, now)
            # Text written before this session owned the voice is not read back.
            for uuid, text, stamp in new:
                if updates and (since is None or stamp is None or stamp >= since - 1):
                    audible.append((uuid, text))
            if audible:
                opens = _opens_run(entry, now)
                _count_update(entry)
            save_state(state)
    body = say_commands("\n\n".join(said for _uuid, said in audible))
    language, voice_language = _languages(body, config, session_id)
    text = prepare_text(body, language, voice_language, config)
    if not text:
        return False
    segments = (cues.label("update", voice_language) if opens else []) + cues.body(
        body, language, voice_language, config)
    reading_id = _digest(",".join(uuid for uuid, _said in audible))
    if _enqueue_text(session_id, text, reading_id, kinds.UPDATE, config, voice_language,
                     segments=cues.sent(segments)):
        _spoke(session_id, cues.speaking_seconds(text, vc_state.speech_rate(config), voice_language))
    return True


def _last_reply(transcript_path, since):
    """The final reply read from the transcript, for a Claude Code that does not hand it over: its last text.

    Earlier text that was not read is left out: the answer has arrived, and
    updates still waiting are stale. Nothing comes back when that text was read already.
    """
    if not (transcript_path and os.path.exists(transcript_path)):
        return ""
    wait_until_stable(transcript_path)
    blocks = collect_turn(transcript_path)[1]
    if not blocks:
        time.sleep(0.5)
        blocks = collect_turn(transcript_path)[1]
    if not blocks:
        return ""
    uuid, text, stamp = blocks[-1]
    if not uuid or uuid in set(load_state().get("spoken", [])):
        return ""
    if since is not None and stamp is not None and stamp < since - 1:
        return ""  # written before this session owned the voice
    return text


def _from_elsewhere(data, session_id, cwd, last_message, waits, name, config):
    """A session that does not own the voice speaks through the owner's: a ping at Stop, a question or a plan at once.

    Its updates are never read, and it never takes the voice: only what the user does moves it.
    While nobody owns the voice, the lines go to the voice sessions.voice_for finds.
    """
    is_stop = data.get("hook_event_name") == "Stop"
    if not is_stop and not waits:
        return
    transcript_path = data.get("transcript_path")
    if platforms.IS_WINDOWS:
        try:
            call_in_background(_elsewhere_work, (data, session_id, cwd, last_message, waits, name, config))
            return
        except OSError:
            pass  # no detached worker could start: do the work here, below
    try:
        in_worker = detach()
    except OSError:
        in_worker = True
    if not in_worker:
        os.wait()
        return
    try:
        _elsewhere_work(data, session_id, cwd, last_message, waits, name, config)
    finally:
        os._exit(0)


def _elsewhere_work(data, session_id, cwd, last_message, waits, name, config):
    """What `_from_elsewhere` does after the hook has returned: the ping or the line through the voice that says pings."""
    transcript_path = data.get("transcript_path")
    if data.get("hook_event_name") == "Stop":
        # The turn ends here even while the voice is off: its question and its text are taken.
        message = last_message if last_message.strip() else _last_reply(transcript_path, None)
        ping_final(message, session_id, sessions.voice_for(session_id), name, transcript_path,
                   data.get("prompt_id"), config, said=last_message)
    else:
        # The same question can be put twice: each asking is a reading of its own.
        sessions.say_elsewhere(session_id, cwd, transcript_path, waits,
                               data.get("tool_use_id") or int(time.time() // 20), config)


def detach():
    if platforms.IS_WINDOWS:
        # Windows has no fork: the work after a hook is a detached copy of this script (see call_in_background).
        raise OSError("os.fork is not available on Windows")
    if os.fork() > 0:
        return False
    os.setsid()
    if os.fork() > 0:
        os._exit(0)
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    return True


# --- Brief mode (see brief.py) ----------------------------------------------------------

def _write(output):
    """Write the hook's answer for Claude Code on standard output."""
    sys.stdout.write(json.dumps(output, ensure_ascii=False))
    sys.stdout.flush()


def _answer_speak(data):
    """Allow Brief's own call of the speak tool, or refuse a second one. True when Brief decided.

    Before the call is allowed, this session's controller is made to listen, so
    that the spoken version goes into its list, where Previous and Next reach it.
    A session that lost the voice meanwhile is refused: the speak tool reads into
    the controller of the session that has it, and the reply is pinged instead.
    Brief is told the labels of the reply buttons under the question of the turn's
    next-step box, still kept here, to note whether the spoken version names them, as the
    voice says it.
    """
    session_id = data.get("session_id") or "unknown"
    try:
        config = settings.load()
    except Exception:
        config = {}  # the decision does not wait on a broken setting: the words are compared as written
    try:
        owns = ownership.is_owner(session_id, data.get("cwd"), claim=False)
        replies = peek_question(session_id, data.get("prompt_id"))[1]
        tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
        spoken = tool_input.get("text") if isinstance(tool_input.get("text"), str) else ""
        decision = brief.before_speak(data, owns=owns, replies=replies,
                                      heard=hearing(spoken, config) if replies else None)
    except OSError:
        return False  # the records cannot be read: Claude Code's permissions decide
    if decision is None:
        return False
    if decision == "allow":
        try:
            brief.ready(data.get("session_id") or "unknown", config, patience=2.5)
        except Exception:
            pass  # the tool reads all the same, in the shared controller
    _write(brief.permission_output(decision))
    return True


def _stop_words(data):
    """The words a Stop says the turn ended on, as Claude Code sent them: what finds a question that Stop took."""
    said = data.get("last_assistant_message")
    return said if isinstance(said, str) else ""


def _brief_stop(outcome, data, config, replies=()):
    """Brief has the Stop: write its request when it asks, and do the rest after the hook has answered.

    `replies` are the labels of the reply buttons under the question of the turn's next-step
    box: the request asks the agent to name them in its spoken version. The Stop at which Brief
    asked, sent again ("again"), does nothing at all: the request runs, and the box, which is
    read at the turn's end, stays for it, as does the turn's heartbeat.
    """
    if outcome == "again":
        return
    session_id = data.get("session_id") or "unknown"
    transcript_path = data.get("transcript_path")
    if outcome == "asked":
        # Before the turn goes on, the reply is marked as read: its spoken version is coming, and nothing
        # may read it as an update meanwhile. A question kept for the end of the turn stays until that end,
        # so that a reply read as written after all still has it.
        try:
            mark_turn_read(session_id, transcript_path)
        except OSError:
            pass
        _write(brief.stop_output(replies, hearing(" ".join(replies), config) if replies else None))
    if platforms.IS_WINDOWS:
        try:
            call_in_background(_brief_stop_work, (outcome, data, config))
            return
        except OSError:
            pass  # no detached worker could start: do the work here, below
    try:
        in_worker = detach()
    except OSError:
        in_worker = True
    if not in_worker:
        os.wait()
        return
    try:
        _brief_stop_work(outcome, data, config)
    finally:
        os._exit(0)


def _brief_stop_work(outcome, data, config):
    """What `_brief_stop` does after the hook has answered: watch for the spoken version, or read what Brief held."""
    if isinstance(outcome, list):  # a tuple of the outcome, after the trip through the worker's JSON
        outcome = tuple(outcome)
    session_id = data.get("session_id") or "unknown"
    transcript_path = data.get("transcript_path")
    if outcome == "asked":
        brief.ready(session_id, config)
    else:
        if outcome == "spoken":
            taken = mark_turn_read(session_id, transcript_path, drop_question=True, turn=data.get("prompt_id"),
                                   said=_stop_words(data))
            since = _brief_call(brief.take_choices, data)
            if since:
                _say_choices(session_id, taken, config, data.get("prompt_id"), since)
        else:
            _brief_missed(outcome[1], data, config, why=outcome[0] == "off")
        from vc_agents.claude_code import step_hook
        step_hook.turn_ends(data, config)  # the turn is over: its heartbeat ends with it


def _say_choices(session_id, replies, config, turn, since):
    """Say the choices of the reply buttons after the spoken version Brief asked for, which did not name them.

    Brief's request asks the agent to end its spoken version on the box's question with its
    choices, as the buttons word them; this line is for an agent that did not. It is a final
    reply that names the spoken version in `follows`: said right after it, with no prompt line
    or ping between them, which would make the choices sound like the answers to another
    question, and not at all when something else was said after it (the engine's
    controller._place). The spoken version is the first final reply the speak tool added to
    this session's list at or after `since`, the time of its call; when there is none, the
    line has nothing to follow and is not said. It goes into the list after the spoken
    version, so a replay of that plays on into it. Once for the turn: Brief's flag goes when it
    is taken (brief.take_choices), and the reading's id is the turn's.
    """
    from vc_agents import prompts
    line = say_commands(prompts.choices_line(replies, heard=hearing(" ".join(replies), config) if replies else None))
    spoken = _spoken_version(session_id, since) if line else None
    if spoken is None:
        return
    language, voice_language = _languages(line, config, session_id)
    _enqueue_text(session_id, prepare_text(line, language, voice_language, config),
                  "choices-" + _digest("%s\0%s" % (session_id, turn)), kinds.FINAL, config, voice_language,
                  follows=spoken)


def _spoken_version(session_id, since):
    """The id of the first final reply in this session's list that came at or after `since`, or None. Never fails."""
    try:
        from voice_companion import client
        listed = client.command(session_id, "history").get("history") if client.is_available(session_id) else None
    except Exception:
        return None
    for entry in listed if isinstance(listed, list) else ():
        if (isinstance(entry, dict) and entry.get("kind") == kinds.FINAL and isinstance(entry.get("id"), str)
                and isinstance(entry.get("created"), (int, float)) and entry["created"] >= since):
            return entry["id"]
    return None


def say_brief_choices(data, config, since):
    """The turn Brief went on with ended on an error after its spoken version (StopFailure): its line of choices is
    said all the same, when that version did not name them (see _say_choices). Called by step_hook.py in its worker."""
    session_id = data.get("session_id") or "unknown"
    taken = mark_turn_read(session_id, data.get("transcript_path"), drop_question=True, turn=data.get("prompt_id"),
                           said=_stop_words(data))
    _say_choices(session_id, taken, config, data.get("prompt_id"), since)


def _waits_for_user(session_id):
    """True when the session's record says that something of its turn waits for the user now (see sessions.py).

    During a tool call that is a permission or a form asked after the call started: the call's
    own start wrote that the session works. Never fails.
    """
    return sessions.waiting(session_id)


def _brief_call(function, *args):
    """Ask Brief's records something; None when they cannot be read or kept, as Brief then has nothing to say."""
    try:
        return function(*args)
    except OSError:
        return None


def _confirm_waits(session_id, config):
    """True while Confirm waits for the user's answer to a restatement (see confirm.py). Never fails."""
    try:
        from vc_agents import confirm
        return confirm.enabled(config) and confirm.is_waiting(session_id)
    except Exception:
        return False


def _confirm_turn_ended(session_id, asked, config, replies=(), again=False):
    """Tell Confirm whether the main agent's turn ended on a question for the user, and the labels of the reply
    buttons under it (confirm.turn_ended). Never fails.

    It is written here, with the session's record, before anything goes to the background: the
    user's next message finds it. While Confirm is off nothing is kept, and a question kept from
    before is forgotten. `again` is a Stop that comes again in its turn, after a hook made the
    agent go on: one that asks nothing leaves what the turn's first Stop kept.
    """
    try:
        from vc_agents import confirm
        confirm.turn_ended(session_id, asked and confirm.enabled(config), replies, again=again)
    except Exception:
        pass


def _confirm_forget_question(session_id):
    """Tell Confirm that the next-step box was shown again with no question (confirm.forget_question). Never fails."""
    try:
        from vc_agents import confirm
        confirm.forget_question(session_id)
    except Exception:
        pass


def _brief_missed(reply, data, config, why=True):
    """No spoken version came: read the reply that was held as Read reads it.

    With `why`, Brief is set aside in the session from now on, and a line says so first, once.
    """
    session_id = data.get("session_id") or "unknown"
    if why:
        from voice_companion import words
        line = words.say("brief.unavailable")
        language, voice_language = _languages(line, config, session_id)
        _enqueue_text(session_id, prepare_text(line, language, voice_language, config),
                      "brief-off-" + _digest("%s\0%s" % (session_id, data.get("prompt_id"))), kinds.PROMPT, config,
                      voice_language)
    read_final(reply, session_id, data.get("transcript_path"), data.get("prompt_id"), config, said=_stop_words(data))


# --- the speak tool of an older setup (see brief.py) ------------------------------------------------
# The Claude app's own server gave Code-tab sessions a speak tool, with the order to call it at the end of each
# reply, until the app is quit and opened again. The call is refused on every rung (brief.RETIRED), and nothing is
# read for it then. What the agent writes after the refusal is a comment on it, not its reply: when nothing but
# text came after the refusal, the turn's reply is the text the agent wrote with the call. The hook state keeps
# only which turn of a session had such a call, never words: the text is read from the transcript at Stop.

def _note_retired(data):
    """Remember that the main agent called the speak tool of an older setup in this turn (see _before_retired)."""
    prompt_id = data.get("prompt_id")
    if not prompt_id:
        return
    with _state_lock() as lock:
        platforms.lock(lock)
        state = load_state()
        found = state.get("retired")
        turns = found if isinstance(found, dict) else {}
        turns[vc_state.session_key(data.get("session_id") or "unknown")] = {"turn": str(prompt_id), "at": time.time()}
        if len(turns) > MAX_SESSIONS:
            def seen(key):
                return float(turns[key].get("at") or 0) if isinstance(turns[key], dict) else 0.0
            for key in sorted(turns, key=seen)[:-MAX_SESSIONS]:
                turns.pop(key, None)
        state["retired"] = turns
        save_state(state)


def _before_retired(session_id, prompt_id, transcript_path):
    """The reply of a turn whose agent called the speak tool of an older setup with it; None for any other turn.

    The reply is the text of the message that made the call, when the agent called no other tool
    with it or after it. A turn that went on with other work after the call had the text read as
    an update, if at all, and ends on its own final reply.
    """
    found = load_state().get("retired")
    entry = found.get(vc_state.session_key(session_id)) if isinstance(found, dict) else None
    if not (isinstance(entry, dict) and prompt_id and entry.get("turn") == str(prompt_id)):
        return None
    if not (transcript_path and os.path.exists(transcript_path)):
        return None
    wait_until_stable(transcript_path)
    from vc_agents.claude_code import transcript
    turn = transcript.read_turn(transcript_path)
    reply = None
    for message in (turn.messages if turn is not None else []):
        names = [name for _call, name, _input in message.tools]
        if not names:
            continue  # text alone, after the call: a comment on the refusal
        if all(brief.retired(name) for name in names):
            texts = [text for _uuid, text, _stamp in message.texts]
            if texts:
                reply = "\n\n".join(texts)
        else:
            reply = None  # the turn went on with other work: the text with an earlier call was an update
    return reply


def read_held(reply, data, config):
    """Read a reply Brief held as written, when its turn ended on an error: here, or as a ping elsewhere.

    Called by step_hook.py at StopFailure, in its worker. The session that has the voice reads it as a
    final reply; any other pings it through the voice, as its Stop would have.
    """
    session_id = data.get("session_id") or "unknown"
    cwd, transcript_path = data.get("cwd"), data.get("transcript_path")
    if ownership.is_owner(session_id, cwd, claim=False):
        read_final(reply, session_id, transcript_path, data.get("prompt_id"), config, said=_stop_words(data))
    else:
        ping_final(reply, session_id, sessions.voice_for(session_id), sessions.name(session_id, cwd, transcript_path),
                   transcript_path, data.get("prompt_id"), config, said=_stop_words(data))


def main():
    platforms.utf8_stdio()
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        return
    if harness.codex(data):
        from vc_agents.codex import hooks as codex_hooks
        return codex_hooks.run("reply", data)  # Codex runs this script too: its events are told apart there
    event = data.get("hook_event_name")
    if event not in ("Stop", "PreToolUse"):
        return
    if event == "PreToolUse" and brief.retired(data.get("tool_name")):
        _write(brief.permission_output("retired"))
        if not data.get("agent_id"):
            try:
                _note_retired(data)  # the reply written with the call is read at Stop, not a comment on the refusal
            except OSError:
                pass
        return  # the speak tool of an older setup, whoever calls it: refused, and nothing is read (see brief.py)
    if data.get("agent_id"):
        if event == "PreToolUse" and context.attended():
            # A helper that goes on to its next call was answered, or refused, if its last call waited for the user.
            try:
                sessions.note_tool_done(data.get("session_id") or "unknown", data.get("agent_id"))
            except Exception:
                pass
        return  # a subagent's activity is not the conversation the user hears
    if event == "PreToolUse" and data.get("tool_name") == brief.SPEAK_TOOL and _answer_speak(data):
        return  # Brief's own call of the speak tool: allowed, or refused as a second one; nothing to read
    is_stop = event == "Stop"
    session_id = data.get("session_id") or "unknown"
    cwd = data.get("cwd")
    transcript_path = data.get("transcript_path")
    has_transcript = bool(transcript_path and os.path.exists(transcript_path))
    last_message = data.get("last_assistant_message")
    if not isinstance(last_message, str):
        last_message = ""

    if not context.attended():
        return  # a scripted run: nobody is listening
    config = settings.load()
    ownership.touch(session_id, cwd)
    # Never claimed here: only what the user does moves the voice (sessions.follow), and a
    # session that does not have it pings, even while nobody has it.
    owner = ownership.is_owner(session_id, cwd, claim=False)
    if is_stop and not data.get("stop_hook_active"):
        # The agent called the speak tool of an older setup with its reply and may have commented on the refusal
        # since: the turn ends on the reply it wrote with the call. That is what is read, asked of in Brief, or pinged.
        try:
            before = _before_retired(session_id, data.get("prompt_id"), transcript_path)
        except OSError:
            before = None
        if before:
            last_message = data["last_assistant_message"] = before
    if is_stop:
        # What will wake the session later, as the end of the turn lists it: kept, and what is gone from the
        # list is the user's to type again (sessions.note_crons).
        sessions.note_crons(session_id, data.get("session_crons"))
    else:
        # A prompt this call of the main agent sets to come later, or in a new session, comes back as plain
        # text: its digest is kept, so that it moves nothing then (sessions.SCHEDULING_TOOLS).
        sessions.note_scheduled(data.get("tool_name"), data.get("tool_input"), session_id, cwd)

    # Where the session stands, for Next: written here, before anything is handed to the
    # background, so that the next event of the session always finds it written.
    from vc_agents import prompts
    line, waits, name, refused = None, None, None, False
    if is_stop:
        # A turn Brief went on with ended on the reply Brief held, not on what the agent wrote after the request.
        kept = _brief_call(brief.held_reply, data)
        box, replies = peek_question(session_id, data.get("prompt_id"), last_message)
        asked = box or pings.ending_question(last_message if kept is None else kept)
        waits = prompts.question_line(" ".join(asked.split())) if asked else None
        name = sessions.name(session_id, cwd, transcript_path)
        sessions.note_stop(session_id, name, waits)
        # The same question tells Confirm that a plain yes or no to come is its answer, not a message to read back, and
        # so is the label of one of the next-step box's reply buttons, which a click sends. So does a question that
        # only the spoken version Brief asked for ends on, which the user heard; but not in a session that lost the
        # voice meanwhile, whose reading of it stopped before its end. A Stop that comes again in the turn, after a
        # hook made the agent go on, may find no box, which the first Stop took to read: unless it asks something
        # itself, Confirm keeps what that Stop told it. The same Stop sent twice finds the box it took (see
        # _take_question), so it tells Confirm the same.
        aloud = owner and bool(_brief_call(brief.asked_aloud, data))
        _confirm_turn_ended(session_id, bool(asked) or aloud, config, replies, again=bool(data.get("stop_hook_active")))
    else:
        tool_name, tool_input = data.get("tool_name"), data.get("tool_input")
        if _brief_call(brief.continuing, session_id, data.get("prompt_id")):
            return  # Brief's request runs: its tool search is not the session's work, nor an update, nor a step
        # While Confirm waits on a restatement, its hook refuses every call of the main agent (confirm_hook.py runs
        # beside this one): a refused call never runs, so it puts no question, waits for nobody and takes no step.
        # The two it lets run, its unlock tool and the tool search, put no question and take no step either.
        refused = _confirm_waits(session_id, config)
        if not refused:
            line = prompts.dialog_line(tool_name, tool_input)  # a question or a plan waits for the user: said at once
            ask = prompts.end_question(tool_name, tool_input)  # the app's question at the end of a turn: read after the reply
            if ask:
                remember_question(session_id, ask, data.get("prompt_id"), prompts.end_replies(tool_name, tool_input))
            elif prompts.next_step_box(tool_name):
                # The box shown again with no question: the one it had is gone. So is Confirm's copy, kept at a Stop of
                # this turn when a hook made the agent go on after it.
                forget_question(session_id)
                _confirm_forget_question(session_id)
            waits = line
            sessions.note_tool(session_id, cwd, tool_name, tool_input, waits, transcript_path)

    if not owner:
        if is_stop:
            # The user moved on while Brief's request ran here: the turn ends with a ping of the reply Brief held.
            ended = _brief_call(brief.ends_elsewhere, data)
            if ended == "":
                return  # its spoken version was handed over while it had the voice, or this Stop came once more
            last_message = last_message if ended is None else ended
        _from_elsewhere(data, session_id, cwd, last_message, waits, name, config)
        return

    # Brief is the owner's: a session without the voice pings at its Stop on every rung. A restatement that
    # Confirm waits on is read as written: the user checks their dictation against the agent's own words.
    if is_stop:
        try:
            outcome = None if _confirm_waits(session_id, config) else brief.at_stop(data, config)
        except OSError:
            outcome = None  # Brief's records cannot be kept: the reply is read as written
        if outcome is not None:
            _brief_stop(outcome, data, config, replies)
            return

    updates = modes.reads_updates(config)
    reads_steps = modes.reads_steps(config) and not refused
    if is_stop:
        if not last_message and not has_transcript:
            return
    elif not (updates and has_transcript) and not line and not reads_steps:
        return

    owner_since = vc_state.read_json(ownership.OWNER).get("since")
    if platforms.IS_WINDOWS:
        try:
            call_in_background(_owner_work, (is_stop, last_message, transcript_path, owner_since, session_id, name,
                                             data, config, line, updates, reads_steps))
            return
        except OSError:
            pass  # no detached worker could start: do the work here, below
    try:
        in_worker = detach()
    except OSError:
        in_worker = True
    if not in_worker:
        os.wait()
        return
    try:
        _owner_work(is_stop, last_message, transcript_path, owner_since, session_id, name, data, config, line,
                    updates, reads_steps)
    finally:
        os._exit(0)


def _owner_work(is_stop, last_message, transcript_path, owner_since, session_id, name, data, config, line, updates,
                reads_steps):
    """What the owner's hook does after it has returned: read the reply, the updates or the step, and end a heartbeat."""
    if is_stop:
        # Read through even when the reply is empty: a question kept for this turn is said at its end.
        message = last_message if last_message.strip() else _last_reply(transcript_path, owner_since)
        if modes.pings(config):
            ping_final(message, session_id, session_id, name, transcript_path, data.get("prompt_id"), config,
                       said=last_message)
        else:
            read_final(message, session_id, transcript_path, data.get("prompt_id"), config, said=last_message)
        from vc_agents.claude_code import step_hook
        step_hook.turn_ends(data, config)  # the heartbeat of the turn ends with it
    else:
        handed = False
        try:
            if line:
                # A question or a plan waits for the user, so its line is said at once. The same call
                # seen twice is one asking, and a call of its own is another: `seed` is the call's id,
                # or the time when there is none.
                from vc_agents.claude_code import prompt_hook
                prompt_hook.say_line(session_id, line, data.get("tool_use_id") or int(time.time() // 20), config)
        finally:
            # The update that leads up to the dialog is not read: the line cuts a playing update after
            # one sentence, which is often only the label "Update.", and one that still waits would be
            # said after the question. It is marked as read all the same.
            handed = read_updates(transcript_path, session_id, config, updates=updates and not line,
                                  since=owner_since)
        if reads_steps:
            # The step this call starts, unless the agent's own words before it, or a prompt line, were said: a
            # call that waits for the user has its line (a permission's or a form's, said by prompt_hook.py).
            from vc_agents.claude_code import step_hook
            step_hook.before_tool(data, config, speak=not (handed or line or _waits_for_user(session_id)))


# --- Windows: the work after a hook, in a detached copy of this script -------------------------------------------
# macOS and Linux fork the hook: the child goes on with everything the hook had in memory. Windows has no fork, so
# the hook starts a detached copy of itself with the work's name, module and arguments as JSON on its standard input.
# That worker does what the forked child would have done, and the hook returns at once.

BACKGROUND_ARGUMENT = "--background"


def call_in_background(work, args=(), kwargs=None, module=None):
    """Windows: a detached worker runs `work(*args, **kwargs)` after the hook has returned.

    `module` names the module the worker finds `work` in; it is needed when the hook itself runs as `__main__` (a
    function of step_hook.py, say) and the worker is this script. Raises OSError when no worker could be started.
    """
    module = module or getattr(work, "__module__", "") or "__main__"
    request = {"module": module, "name": work.__name__, "args": list(args or ()), "kwargs": dict(kwargs or {})}
    blob = json.dumps(request, ensure_ascii=False)
    worker = platforms.spawn_detached([sys.executable, os.path.abspath(__file__), BACKGROUND_ARGUMENT],
                                      stdin=subprocess.PIPE)
    try:
        worker.stdin.write(blob.encode("utf-8"))
        worker.stdin.close()
    except OSError:
        try:
            worker.stdin.close()
        except OSError:
            pass
        raise
    return False


def run_background_request():
    """The worker's side of `call_in_background`: read the request on standard input and do it."""
    raw = sys.stdin.buffer.read()
    request = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else {}
    if not isinstance(request, dict):
        return
    module = request.get("module") or "__main__"
    if module == "__main__":
        target = sys.modules[__name__]
    else:
        import importlib
        target = importlib.import_module(module)
    work = getattr(target, str(request.get("name") or ""))
    args = request.get("args") if isinstance(request.get("args"), list) else []
    kwargs = request.get("kwargs") if isinstance(request.get("kwargs"), dict) else {}
    work(*args, **kwargs)


if __name__ == "__main__":
    # A hook that fails shows an error in the session and helps nobody: a
    # state folder that cannot be written, or a broken setting, means silence.
    try:
        if len(sys.argv) > 1 and sys.argv[1] == "--background":
            run_background_request()
            raise SystemExit(0)
        main()
    except SystemExit:
        raise
    except Exception:
        pass
    raise SystemExit(0)
