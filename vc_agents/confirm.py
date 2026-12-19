#!/usr/bin/env python3
"""Confirm: what the user sends is restated and confirmed before the agent acts on it.

Dictation can get a word wrong in a way that is easy to miss. With Confirm on, each
message is restated by the agent in its own words, with no tools and no research, and
the restatement ends with one short yes-or-no question of the agent's own whose yes
means go ahead. It names no replies: the user answers as they would answer a person.

A clear answer is settled here, at once: a reply made only of the phrases of one list,
the replies that confirm or those that decline, in any order, repeated, with "and" or
the marks of dictation between them ("Yes, go ahead."). The lists are the settings
confirm_words and decline_words, whose defaults are lines of the engine's word list
(confirm.confirm_words, confirm.decline_words, and confirm.and for the joining word),
so that another language has its own. A phrase counts only as whole words: "yesterday"
is no "yes", and "go ahead and delete everything" settles nothing. Capitals and the
marks dictation adds do not count. An empty Enter cannot answer, since an empty send
does not reach the hook reliably; "y" can.

Any other reply goes to the agent, which judges it: a yes in any words; a change or an
addition, even after a yes or a no (the request is restated again, unless the same
message ends by clearly saying to go ahead); a request about something else, which
drops the one that waited and is a new message; or a no. The agent passes its judgment
on with the unlock tool of the plugin's server, "go" or "drop", and the hook releases
the request when it sees that call in the turn of the user's message; a turn the user
did not start, such as a task notice or a wake-up, releases nothing. A new message that
clearly says to act without a read-back ("..., go ahead") is judged by the agent the
same way, and carried out at once. A reply comes soon: a message more than
ANSWER_WITHIN after the restatement is a new one. A command typed while a request waits
(a message that starts with "/", but not a `/vc` line the start hook answers, and so
`/vc setup` too, which runs in a turn) is left alone, and the request is dropped: the
user moved on, the agent is told so, and the command's tools run.

A plain answer to a question the agent asked of its own accord is no new message (the
owner's request of 2026-11-29). When nothing waits and the main agent's last turn in the
session ended on a question for the user, a message that one list makes up, as it would
settle a reply, answers that question: nothing is restated, nothing waits, and the agent
is told that the user said a plain yes or a plain no, which it takes as its answer.
Anything else, such as "yes, but use baz", is a new message, read back as ever. Whether
a turn ended on a question is what the reply hook reads at its Stop for the session's
record, passed on with `turn_ended`: the question of the desktop app's next-step box of
that turn, else the one the reply ends on (in a turn Brief went on with, the reply Brief
held), or the one that the spoken version Brief asked for ends on. A helper agent's
question never reaches it, and a turn that ended while a request waited is a read-back,
whose question is answered as above. Every message the user sends, and any other prompt
that starts a turn, forgets the question, so only the last turn's counts, in the session
it was asked in; turning Confirm off and the end of the session forget it too, and so
does the clean-up of old records, two weeks after it was asked (FORGET_AFTER) or once
MAX_SESSIONS other sessions were written since. Until then it counts however long the
user takes (the owner's word of 2026-11-29, after a click three hours later was
read back): the question stays on the screen, and nothing waits on it, so the hour that
guards a read-back does not apply. A Stop that comes again in the same turn, after
another hook made the agent go on, leaves the question of the turn's first Stop unless
it asks one itself; the same Stop sent twice tells it the same. While a question or a
wait of another session that came after it still waits for the user, that is the last
thing the user was asked: a plain answer may be meant for that one, so it is read back.
Once that one is answered, the agent's own question counts again.

So is a click on one of the reply buttons that the desktop app's next-step box shows under
its question (the owner's request of 2026-11-29): the click sends the button's label as
the user's message, such as "Yes, skip it" or "Keep themes later". The reply hook passes
the labels on with the question, and a message that is one of them answers the question
under the same conditions as a plain yes: nothing is restated and nothing waits, and the
agent is told which option the user picked, as the agent wrote it, and acts on it, a yes,
a choice or a no. Like a plain yes, it is read back while a later question of another
session waits (the owner's choice on 2026-11-29: "No, read it back"). A message is a label when it is the label as written, spaces
aside, or else the whole of one label compared as a reply is: capitals and the marks
dictation adds do not count. Labels that differ only in marks, such as "+1" and "-1", are
the same words then, and a message that could be either is read back. A label is matched
before the lists, so a "No" button is the option it names. A message that only starts with
a label, or adds words to it, is a new message. Typing a label counts as clicking it: the
hook cannot tell them apart, and either way it is the answer the user chose.

This module is the rules and the state. The hook that applies them is
claude_code/confirm_hook.py: on a message it asks `decide` what the message is and
`context_for` what to tell the agent, and before a tool call it asks `refusal` whether
the call may run; the reply hook tells it at each Stop whether the turn ended on a
question. Confirm is a switch of its own, not a rung: it works on any rung, and with
the voice off, since it checks what was said to the agent and not what the agent says.
It never applies to scripted runs, which have nobody to answer. Nothing the user wrote
is kept: only whether a request waits, what set it waiting, the turn, and when a turn
ended on a question, with the labels of the reply buttons under it, which the agent wrote.
"""
import contextlib
import os
import re
import time
import unicodedata

from voice_companion import platforms
from voice_companion import state as vc_state
from voice_companion import words
from vc_agents import settings

# Where the sessions that wait are kept, and the lock around it: hooks run in parallel.
STATE = os.path.join(vc_state.VC_HOME, "confirm-state.json")
LOCK = os.path.join(vc_state.VC_HOME, "confirm-state.lock")
MAX_SESSIONS = 50
FORGET_AFTER = 14 * 24 * 3600.0
# A reply comes soon after the restatement it answers. A message this much later is a new one: the user walked away,
# worked in another session or came back days later, and a "..., go ahead" then is no answer to the old request.
# Only a request that waits has this hour: the agent's own question counts until the next turn (see decide).
ANSWER_WITHIN = 3600.0

# What a judged message is.
RESTATE = "restate"      # a message with nothing waiting: restated, unless it says to act at once
REPLY = "reply"          # a message while a request waits that no list settles: the agent judges it
CONFIRMED = "confirmed"  # a reply made only of the phrases that confirm: the request is carried out
CANCELLED = "cancelled"  # a reply made only of the phrases that decline: the request is dropped
RETRACTED = "retracted"  # Confirm is off, and the session was told about it earlier
DROPPED = "dropped"      # a command typed while a request waited: the request is dropped, the command runs
YES = "yes"              # nothing waits, the last turn ended on the agent's question, the message is a plain yes to it
NO = "no"                # the same, a plain no: the agent does not do what it asked about
CHOSEN = "chosen"        # the same, the label of one of the question's reply buttons: the agent does as it says

# The answers the agent passes on with the unlock tool (the engine's mcp_server.py): carry the request out, or not.
GO = "go"
DROP = "drop"

# A notice that Claude Code sends by itself starts so; it is not the user's words. Markup is the session rule's to
# judge (sessions.automated, which the hook asks first): a message the user starts with a tag of their own, such as
# "<div> is misaligned", is theirs, and is restated. A prompt that says where it came from is judged by that: the
# user's own are "user", "sdk" (an app that drives the command line for the user) or leave it out.
AUTOMATED_PREFIXES = ("[SYSTEM NOTIFICATION",)
AUTOMATED_SOURCES = ("system", "loop_wakeup", "schedule_wakeup", "poll_event")
# What is no word: every mark, the apostrophe and the underscore too.
_MARKS = re.compile(r"[\W_]+")


# --- the words -----------------------------------------------------------------

def normalize(text):
    """The words of a text the way Confirm compares them: in lower case, without marks.

    Dictation adds capitals, a full stop at the end, commas and question marks, and
    may leave extra spaces; none of that is part of what was said. An apostrophe is a
    mark too, so "you're" is "you re", in a reply and in a phrase of a list alike.
    """
    folded = unicodedata.normalize("NFKC", text or "").casefold()
    return " ".join(_MARKS.sub(" ", folded).split())


def _said(text):
    """The words of a text, compared as a reply is, one by one."""
    return tuple(normalize(text).split())


def _phrases(listed):
    """The phrases of a setting's list, each as its words; a phrase of nothing but marks is left out."""
    found = []
    for phrase in listed if isinstance(listed, (list, tuple)) else ():
        said = _said(phrase) if isinstance(phrase, str) else ()
        if said and said not in found:
            found.append(said)
    return tuple(found)


def _made_of(said, phrases, joiner):
    """True when the words `said` are one or more of `phrases`, one after another, with `joiner` between some.

    Phrases are matched as whole words, so "yesterday" is no "yes", and every word must
    belong to one: "go ahead and delete everything" is not made of "go ahead".
    """
    ends = [False] * (len(said) + 1)  # ends[i]: the first i words are phrases, one after another
    for start in range(len(said)):
        after_joiner = start - len(joiner)
        if start and not ends[start] and not (
                joiner and after_joiner > 0 and ends[after_joiner] and said[after_joiner:start] == joiner):
            continue  # a phrase starts only where the reply starts, where one ended, or after the joiner
        for phrase in phrases:
            if said[start:start + len(phrase)] == phrase:
                ends[start + len(phrase)] = True
    return bool(said) and ends[-1]


def settled(message, config):
    """CONFIRMED or CANCELLED for a reply made only of the phrases of one list, else None.

    The lists are the settings confirm_words and decline_words (read with their defaults,
    the lines of the word list, by settings.load). A reply that both lists make up, as a
    phrase in both would, settles nothing: the agent judges it.
    """
    said = _said(message)
    joiner = _said(words.say("confirm.and"))
    confirms = _made_of(said, _phrases(config.get("confirm_words")), joiner)
    declines = _made_of(said, _phrases(config.get("decline_words")), joiner)
    if confirms != declines:
        return CONFIRMED if confirms else CANCELLED
    return None


def _as_written(text):
    """A text as a click sends it, spaces aside: a label compared as written."""
    return " ".join(text.split()) if isinstance(text, str) else None


def chosen(message, replies):
    """The label of `replies` that a message is, as the agent wrote it, or None.

    `replies` are the labels of the reply buttons under the question the agent's last turn
    ended on; a click on one sends its label as the user's message, as the agent wrote it. So a
    label that the message is, spaces aside, is the one. Otherwise the message must be the whole
    of a label compared as a reply to a read-back is: capitals and the marks dictation adds do
    not count, a word more or less does. Labels that differ only in marks, such as "+1" and
    "-1", are the same words then, and a message that could be either answers nothing: it is
    read back, since the note would name the wrong one. A label of nothing but marks is never
    matched.
    """
    said = _said(message)
    if not said:
        return None
    labels = [reply for reply in (replies if isinstance(replies, (list, tuple)) else ()) if isinstance(reply, str)]
    sent = _as_written(message)
    for label in labels:
        if _as_written(label) == sent:
            return label
    alike = [label for label in labels if _said(label) == said]
    return alike[0] if len(alike) == 1 else None


# --- which messages are the user's -----------------------------------------------

def is_request(prompt, source=None):
    """True when a prompt is something the user wrote for the agent to act on.

    Not an empty prompt, an automated one (a task notice, a hand-back, a scheduled
    wake-up), a command, or a skill: a prompt that starts with "/" is one of those,
    and `/vc` is the first of them.
    """
    if not isinstance(prompt, str) or not prompt.strip():
        return False
    text = prompt.strip()
    if text.startswith("/") or text.startswith(AUTOMATED_PREFIXES):
        return False
    return source not in AUTOMATED_SOURCES


def is_command(prompt, source=None):
    """True when a prompt is a command or a skill that the user typed: it starts with "/" and nobody else sent it."""
    text = prompt.strip() if isinstance(prompt, str) else ""
    return text.startswith("/") and source not in AUTOMATED_SOURCES


def judge(message, waiting, config, asked=False, replies=()):
    """What a message is (RESTATE, REPLY, CONFIRMED, CANCELLED, YES, NO or CHOSEN), given whether a request waits and,
    when none does, whether the agent's last turn ended on a question of its own (`asked`), with the labels of the
    reply buttons under it (`replies`).

    A message that is one of those labels is the option it names (see chosen). Any other
    plain answer to the question is settled by the same lists as a reply: one that both lists
    make up, or neither, is a new message.
    """
    if waiting:
        return settled(message, config) or REPLY
    if asked:
        if chosen(message, replies) is not None:
            return CHOSEN
        return {CONFIRMED: YES, CANCELLED: NO}.get(settled(message, config), RESTATE)
    return RESTATE


# --- what the agent is told ------------------------------------------------------
# Plain statements of fact about the conversation, in the third person: text that
# reads as an order from the system can set off a model's defences against injected
# instructions, and statements do not. The agent reads one on every message, so they
# stay short. `tool` is the unlock tool as the agent sees it, which the hook names.
# Each note that names the tool says it comes from Voice Companion, which the tool's
# own description names; that the call needs no word, since a word about it would be
# read aloud as an update; that the tool search may load it, since Claude Code holds a
# server's tools back; and what to do in a session whose server has no such tool.
# The question the restatement ends with is free, but its yes must mean go ahead: a
# bare yes or no is settled by the lists, so "Anything to change?" would turn a "No."
# meaning no change into a cancel.

def _restate_context(tool):
    return ("Voice Companion's Confirm is on in this session. The agent restates the user's latest message in its own "
            "words, briefly and in plain text (not with a question tool), ending with one short yes-or-no question of "
            "its own whose yes means go ahead, and no list of replies; until the user answers, it does no research and "
            'changes nothing. If the message itself clearly says to act without a read-back, as a closing "go ahead" '
            'or "no need to confirm" does, the agent instead first calls %s with "%s", even if it needs no other tool '
            "and without a word about it, then carries the message out. No other tool runs before that call but the "
            "tool search that loads it; without such a tool, the agent restates and asks." % (tool, GO))


def _reply_context(tool):
    # A change is read back even after a yes, since it was dictated too, unless the message ends by saying to go
    # ahead. A request about something else never carries out the one that waited: only a yes to that one does.
    return ("Voice Companion's Confirm is on in this session: the request the agent restated waits for the user's "
            "answer, which the agent judges from the latest message. A plain yes in any words: the agent calls %s "
            'with "%s", without a word about it, and carries the request out. A change or an addition, even after a '
            'yes or a no ("yes, but ...", "no, instead ..."): it restates the request as it now stands and asks '
            'again, unless the message ends by clearly saying to go ahead, as a closing "go ahead" does; then it '
            'calls the tool with "%s" and carries out the changed request. A request about something else: the '
            "earlier one is dropped, and the message is restated as a new one, or carried out alone after the call "
            'with "%s" when it says to act without a read-back. A no: it calls the tool with "%s" and says in one '
            "short sentence that the request is dropped. No other tool runs before that call but the tool search "
            "that loads it; without such a tool, the agent asks the user for a plain yes or no."
            % (tool, GO, GO, GO, DROP))


def _confirmed_context():
    return ("The user confirmed the request that the agent restated. Tool calls are allowed again, "
            "and the agent carries the request out now, without asking for confirmation again.")


def _cancelled_context():
    return ("The user cancelled the request that the agent restated. The agent does nothing for it "
            "and says in one short sentence that it is dropped.")


def _dropped_context():
    return ("The request that the agent restated earlier is dropped: the user moved on to the command in the latest "
            "message. Tool calls are allowed again, and the agent carries the command out now, without restating it. "
            "Confirm stays on for the user's next messages.")


def _retracted_context():
    return ("Confirm is off now. The earlier notes about restating requests and waiting for the user's answer no "
            "longer apply: the agent carries out each request as the user writes it.")


# Read in place of a restatement's note: nothing waits and no tool is held, so neither names the unlock tool. The
# question may be no yes-or-no offer ("Push it, or wait for CI?", "Does the page load now?"), so the answer is taken as
# given: a yes picks no option, and a no stops only what was offered.
def _yes_context():
    return ("The user's latest message is a plain yes to the question the agent asked at the end of its last turn, so "
            "Voice Companion's Confirm asks for no read-back: the agent takes that yes as its answer and carries on; "
            "if its question offered a choice that a yes does not settle, it asks which one.")


def _no_context():
    return ("The user's latest message is a plain no to the question the agent asked at the end of its last turn, so "
            "Voice Companion's Confirm asks for no read-back: the agent takes that no as its answer; if it asked "
            "whether to do something, it does not do it and says so in one short sentence.")


# A reply button says what to do in the agent's own words, so the note names it as the agent wrote it, never as the
# user typed it: the message "picks" it, which is true of a click and of typed words alike. The agent acts on the
# option, a yes ("Yes, skip it"), a choice ("Keep themes later") or a no ("Not now"), and a no gets one short sentence,
# as after a plain no.
def _chosen_context(option):
    return ('The user\'s latest message picks "%s", a reply button under the question that ended the agent\'s last '
            "turn, so Voice Companion's Confirm asks for no read-back: the agent acts on that option, and if the "
            "option declines the offer, it does not do it and says so in one short sentence." % _quoted(option))


def _quoted(label):
    """A label on one line, its own straight double quotes made typographic so that none closes the note's quote."""
    flat = " ".join(label.split())
    return re.sub(r'"([^"]*)"', "“\\1”", flat).replace('"', "”")


def context_for(kind, tool, option=None):
    """What the agent is told for a kind of message, on every rung. `tool` is the unlock tool's name, and `option` the
    label of the reply button that a CHOSEN message is, as the agent wrote it (see decide)."""
    if kind == RESTATE:
        return _restate_context(tool)
    if kind == REPLY:
        return _reply_context(tool)
    if kind == CHOSEN:
        return _chosen_context(option)
    return {CONFIRMED: _confirmed_context, CANCELLED: _cancelled_context, RETRACTED: _retracted_context,
            DROPPED: _dropped_context, YES: _yes_context, NO: _no_context}[kind]()


_TURN_IT_OFF = "The user can turn Confirm off by typing /vc confirm."


def refusal_reason(asked, tool):
    """Why a tool call is refused while a request waits: the agent gets it, and may pass it on.

    The words follow what set the request waiting, `asked`: a new message is not read back
    yet, and a yes the user gave to an earlier request is none to it; a reply is answered
    by the user's latest message, not by anything said before it.
    """
    if asked == RESTATE:
        return ("Voice Companion's Confirm is on: the user's latest message waits to be read back, so no tool runs "
                "yet. The agent restates it and asks whether to go ahead, unless that message itself clearly says to "
                'act without a read-back: then it first calls %s with "%s" (the tool search loads it). A yes to an '
                "earlier request does not count. Without such a tool, the agent restates and asks. %s"
                % (tool, GO, _TURN_IT_OFF))
    return ("Voice Companion's Confirm is on: the request the agent restated waits for the user's answer, so no tool "
            'runs yet. If the user\'s latest message says to go ahead, the agent first calls %s with "%s", or with '
            '"%s" after a no (the tool search loads it); otherwise it restates the request as it now stands and asks '
            "again. Without such a tool, the agent asks the user for a plain yes or no. %s"
            % (tool, GO, DROP, _TURN_IT_OFF))


def elsewhere_reason():
    """Why a tool call is refused in a turn the user's message did not start (a task notice, a wake-up) while a
    request waits: no answer can come from it, so the unlock tool is not named."""
    return ("Voice Companion's Confirm is on: a request of the user's waits for their own answer, so no tool runs in "
            "this turn, which no message of theirs started. The agent says so in one short sentence. " + _TURN_IT_OFF)


# --- what waits ----------------------------------------------------------------
# Kept for each session as flags, ids and times, never the user's words: whether a request
# waits for its confirmation (`pending`), what set it waiting (`asked`: RESTATE or REPLY), the
# turn of the user's message that did (`turn`, Claude Code's `prompt_id`, when it gives one),
# whether the session was told about Confirm, and when; and when the main agent's last turn
# ended on a question for the user (`question`, the time of that Stop), with the labels of
# the reply buttons under it (`replies`), the agent's words, which go whenever it goes.

@contextlib.contextmanager
def _locked():
    vc_state.ensure_dirs()
    descriptor = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    handle = os.fdopen(descriptor, "a+", encoding="utf-8")
    try:
        platforms.lock(handle)
        yield
    finally:
        try:
            platforms.unlock(handle)
        finally:
            handle.close()  # closing releases the lock too


def _read():
    found = vc_state.read_json(STATE).get("sessions")
    return found if isinstance(found, dict) else {}


def _stamp(entry):
    try:
        return float(entry.get("at") or 0)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return 0.0


def _write(sessions, now):
    """Save the sessions, leaving out those long untouched and keeping the most recent few."""
    keep = {key: entry for key, entry in sessions.items()
            if isinstance(entry, dict) and now - _stamp(entry) < FORGET_AFTER}
    if len(keep) > MAX_SESSIONS:
        newest = sorted(keep, key=lambda key: _stamp(keep[key]))[-MAX_SESSIONS:]
        keep = {key: keep[key] for key in newest}
    vc_state.write_json(STATE, {"sessions": keep})


def _entry(session_id):
    entry = _read().get(vc_state.session_key(session_id))
    return entry if isinstance(entry, dict) else {}


def _turn(turn):
    """A turn's id as it is kept: Claude Code's `prompt_id`, or "" when there is none."""
    return turn if isinstance(turn, str) else ""


def _another_turn(entry, turn):
    """True when both turns are known and differ: the call was not made in the turn of the user's message that set
    the request waiting or answered it. A turn that is not known is no sign either way."""
    return bool(_turn(turn)) and bool(_turn(entry.get("turn"))) and _turn(turn) != entry.get("turn")


def _can_write():
    """True when the lock can be taken. A state that cannot be written cannot release what waits, so it holds
    nothing back, as one that cannot be read holds nothing."""
    try:
        os.close(os.open(LOCK, os.O_WRONLY | os.O_CREAT, 0o600))
    except OSError:
        return False
    return True


def _waits_no_more(entry, now):
    entry.update(pending=False, at=now)
    entry.pop("asked", None)
    entry.pop("turn", None)


def _drop_question(entry):
    """Forget the question the last turn ended on, and the labels of its reply buttons with it. True when one was
    kept."""
    entry.pop("replies", None)
    return entry.pop("question", None) is not None


def is_waiting(session_id):
    """True when a request of this session waits for its confirmation. A state that cannot be read says no."""
    return bool(_entry(session_id).get("pending"))


def _asked(entry):
    """True when the entry says that the last turn ended on a question of the agent's: the time of that Stop is kept.

    However long ago: the question is forgotten when the next turn starts, when Confirm is
    turned off and when the session ends, not after ANSWER_WITHIN; only the clean-up of
    records two weeks old (FORGET_AFTER) goes by the clock. A request that waits is held back
    from the agent until it is answered, so its answer must come soon; nothing waits on the
    agent's own question, which stays on the screen, often in the next-step box with its
    buttons, until the user answers it.
    """
    asked = entry.get("question")
    return not isinstance(asked, bool) and isinstance(asked, (int, float))


def decide(session_id, message, config, turn=None, now=None, asked_since=None):
    """Judge the user's message, remember whether a request waits, and return what the message is (see judge), with
    the label of the reply button it is, as the agent wrote it, when it is CHOSEN, else None: (kind, option).

    `config` holds the lists that settle a reply at once, as settings.load reads them, and
    `turn` is the message's `prompt_id`. A request that waited longer than ANSWER_WITHIN is
    not answered by the message: it is a new one. The question the last turn ended on has no
    such limit (see _asked): it is answered or passed over by the message, whatever it is,
    and is forgotten with the labels of its reply buttons. `asked_since`, when given, is asked
    with the time of that question: True while a question or a wait of another session that
    came after it still waits for the user, so that a plain yes or no may be meant for that
    and is read back, and so is a click on one of the question's reply buttons (the owner's word).
    """
    now = time.time() if now is None else now
    key = vc_state.session_key(session_id)
    with _locked():
        sessions = _read()
        entry = sessions.get(key) if isinstance(sessions.get(key), dict) else {}
        waiting = bool(entry.get("pending")) and now - _stamp(entry) < ANSWER_WITHIN
        asked = not entry.get("pending") and _asked(entry)
        if asked and asked_since is not None and asked_since(entry["question"]):
            asked = False
        replies = entry.get("replies") if asked else ()
        kind = judge(message, waiting, config, asked, replies)
        _drop_question(entry)
        if kind in (RESTATE, REPLY):
            entry.update(pending=True, asked=kind, turn=_turn(turn), at=now)
        else:
            _waits_no_more(entry, now)
        entry["told"] = True
        sessions[key] = entry
        _write(sessions, now)
    return kind, (chosen(message, replies) if kind == CHOSEN else None)


def _keep_question(session_id, asked, now, replies=()):
    """Remember that the main agent's last turn ended on a question for the user (`asked`), with the labels of the
    reply buttons under it (`replies`), or that it did not.

    Never while a request waits: the turn was its read-back, or one in which every tool was
    held. Nothing is written when nothing changes, so a session that asks nothing costs a read.
    """
    key = vc_state.session_key(session_id)
    found = _read().get(key)
    if not asked and not (isinstance(found, dict) and "question" in found):
        return
    with _locked():
        sessions = _read()
        entry = sessions.get(key) if isinstance(sessions.get(key), dict) else {}
        if asked and not entry.get("pending"):
            _drop_question(entry)  # the labels of an earlier question's buttons are no answer to this one
            entry.update(question=now, at=now)
            labels = [reply for reply in (replies if isinstance(replies, (list, tuple)) else ())
                      if isinstance(reply, str)]
            if labels:
                entry["replies"] = labels
        elif not _drop_question(entry):
            return
        sessions[key] = entry
        _write(sessions, now)


def turn_ended(session_id, asked, replies=(), now=None, again=False):
    """The main agent's turn ended (Stop): remember whether it ended on a question for the user, and the labels of the
    reply buttons under it.

    `asked` is what the reply hook reads for the session's record at the same Stop: the question
    of the desktop app's next-step box of that turn, else the one the reply ends on; or else the
    one that the spoken version Brief asked for ends on, which the user heard. `replies` are the
    labels of the box's reply buttons, when its question is the one the turn ended on: a click
    on one sends its label as the user's message. The hook passes False while Confirm is off,
    so nothing is kept then. A turn that ended while a request waited keeps nothing: its
    question is the read-back's, which `decide` answers as a reply.

    `again` is a Stop that comes again in the same turn, after a hook made the agent go on
    (Claude Code's `stop_hook_active`). When it asks nothing itself, what the turn's first Stop
    kept stays: the question that Stop saw is still the last one the user was asked, and a box's
    buttons still show under it, though that Stop took the box to read its question. A box
    shown again with no question meanwhile forgot it (forget_question). Whatever is kept then is
    this turn's: the prompt that started the turn forgot any older question.
    """
    if again and not asked:
        return
    _keep_question(session_id, asked, time.time() if now is None else now, replies)


def turn_started(session_id, now=None):
    """A turn starts that is no message of the user's to judge: a task notice, a wake-up, a command or a skill.

    The question the last turn ended on is not the last thing the agent said any more, even
    if this turn never ends with a Stop, as one stopped with Esc or by an error does.
    """
    _keep_question(session_id, False, time.time() if now is None else now)


def forget_question(session_id, now=None):
    """Forget the question the session's last turn ended on, with the labels of its reply buttons.

    The session hook calls this when the session ends, as it drops the reply hook's copy of the
    box then. The reply hook calls it when the next-step box is shown again with no question,
    which matters only after a Stop in a turn that went on after it (see turn_ended): in any
    other turn the user's message, or the prompt that started the turn, forgot the question
    already. A request that waits stays: it is answered as a reply, in a session resumed later
    too.
    """
    _keep_question(session_id, False, time.time() if now is None else now)


def elsewhere(session_id, turn):
    """True when a request of the session waits and `turn` is another turn than the one of the user's message that
    set it waiting or answered it: a task notice, a wake-up or another prompt the user did not send."""
    entry = _entry(session_id)
    return bool(entry.get("pending")) and _another_turn(entry, turn)


def release(session_id, turn=None, now=None):
    """Nothing waits in the session any more: the agent passed on the user's answer, or the user moved on.

    The agent's answer is its call of the unlock tool, "go" or "drop", which the hook sees
    before the tool runs, with the call's `turn`: a call from another turn than the one of
    the user's message releases nothing, since nothing the user said there answers the
    request. Moving on is a command typed while the request waited, and the agent is then
    told (context_for(DROPPED)), since its last note said that every tool is refused until
    the user answers. Return True when a request waited and no longer does. Nothing is
    written when none waited.
    """
    now = time.time() if now is None else now
    if not is_waiting(session_id):
        return False
    key = vc_state.session_key(session_id)
    with _locked():
        sessions = _read()
        entry = sessions.get(key)
        if not (isinstance(entry, dict) and entry.get("pending")) or _another_turn(entry, turn):
            return False
        _waits_no_more(entry, now)
        _write(sessions, now)
    return True


def retract(session_id, now=None):
    """A message arrives while Confirm is off: forget the session, and say so once if it was told about Confirm.

    Returns RETRACTED, or None when the session never had anything to do with Confirm.
    """
    now = time.time() if now is None else now
    key = vc_state.session_key(session_id)
    if key not in _read():
        return None
    with _locked():
        sessions = _read()
        entry = sessions.pop(key, None)
        if entry is None:
            return None
        _write(sessions, now)
    if isinstance(entry, dict) and entry.get("told"):
        return RETRACTED
    return None


def forget(session_id, now=None):
    """Drop a session's entry: the conversation it belonged to was cleared."""
    now = time.time() if now is None else now
    key = vc_state.session_key(session_id)
    if key not in _read():
        return
    with _locked():
        sessions = _read()
        if sessions.pop(key, None) is not None:
            _write(sessions, now)


def drop_waiting(now=None):
    """Nothing waits for confirmation any more, in any session: Confirm was turned off.

    The questions that turns ended on go too, with the labels of their reply buttons: nothing
    is kept while Confirm is off, so when it is on again a question from before cannot be
    known to be the last turn's.
    """
    now = time.time() if now is None else now

    def kept(entry):
        return isinstance(entry, dict) and (entry.get("pending") or "question" in entry)

    if not any(kept(entry) for entry in _read().values()):
        return
    with _locked():
        sessions = _read()
        for entry in sessions.values():
            if kept(entry):
                if entry.get("pending"):
                    _waits_no_more(entry, now)
                _drop_question(entry)
        _write(sessions, now)


def refusal(session_id, tool, turn=None):
    """Why a tool call may not run now, or None when it may: while a request waits, no tool runs but `tool`.

    The hook asks this for every tool but the unlock tool `tool` and the tool search that loads
    it, with the call's `turn`. In another turn than the one of the user's message the unlock
    tool releases nothing, so the reason does not name it there. A state that cannot be written
    refuses nothing: no unlock could release it.
    """
    entry = _entry(session_id)
    if not entry.get("pending") or not _can_write():
        return None
    if _another_turn(entry, turn):
        return elsewhere_reason()
    return refusal_reason(entry.get("asked"), tool)


# --- the switch ----------------------------------------------------------------

def enabled(config):
    """True when Confirm is on."""
    return bool(config.get("confirm"))


def explain(on):
    """The line `/vc confirm` shows: what Confirm does now, and how to change it."""
    if not on:
        return "Confirm is off. Your messages go to the agent as you send them."
    # The words a user says are the word list's, in their language: the skip is described, not quoted.
    # A question asked while Confirm was off was not kept, so the plain answer is promised from now on only.
    # The agent's own question has no hour, unlike a read-back (see _asked), so the line says so; a click on its
    # button is read back as a plain answer is while another session's later question waits (the owner's word).
    return ("Confirm is on. The agent restates each message you send, asks whether to go ahead, and does nothing until "
            "you answer: yes or no in your own words, or what to change. To skip the read-back for one message, say "
            "so in it, for example by telling the agent at its end to go ahead. From now on, when the agent ends a "
            "turn on a question of its own, a plain yes or no answers it with no read-back, however long you take, "
            "unless a question another session asked you since still waits. A reply button under it in the desktop "
            "app, clicked or typed as it stands, answers it too, on the same terms. "
            "Type /vc confirm to turn Confirm off.")


def status_note():
    """One line for `/vc` while Confirm is on."""
    return ("Confirm is on: the agent restates each new message and waits for your answer. Type /vc confirm to turn it "
            "off.")


def command(args):
    """`vc confirm [on | off]`: turn Confirm on or off; with no word it turns the other way."""
    wanted = getattr(args, "state", None)
    on = (not enabled(settings.load())) if wanted is None else wanted == "on"
    vc_state.save_config({"confirm": on})
    if not on:
        drop_waiting()
    print(explain(on))
    return 0
