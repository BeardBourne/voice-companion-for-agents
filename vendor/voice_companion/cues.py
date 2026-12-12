#!/usr/bin/env python3
"""The words of the reader's own labels, the hints that fade, and how long a text takes.

A cue is a few words in the language of the reading, said a little quieter
than the text, at the same speed, so that a listener can tell a label from what is being
read: "Table on screen." after the sentence that introduced a table. A cue is
not a sentence of the reading: the previous and next keys do not stop at it, and
it is not in the history or in the Now Playing title. The controller gives a cue
its delivery (see controller.py); this module holds the words of the labels of
the rulebook's blocks, the rule for when a hint is due, and an estimate of
speaking time.

A front end has parts of its own and labels of its own for them: the plugin that
reads agent replies says "Brief." and "Answer, about two minutes.", words it
carries itself. It composes them with `join` and `duration` here and hands the
reading to `client.enqueue` as segments, where a cue is a segment with
`"cue": True`:

    cue = {"text": "Answer, about two minutes.", "cue": True}
    client.enqueue(session, text, reading_id, voice, rate, segments=[{"text": brief}, cue, {"text": detail}])

`prepare.cue` and `prepare.segments` build such segments for the labels this
module knows.

A language that has no cue words gets no cues. An English label read by a
Japanese voice would help nobody, as with the phrases of a language pack. The
English words are lines of the word list (words.py, docs/words.md); Japanese and
Chinese keep theirs here for now.

The words are fixed text of our own and never come from what was read, so a cue
can carry no control sequence a voice might obey.
"""
import re
import time

from voice_companion import languages
from voice_companion import state
from voice_companion import words as vc_words

# The silence before the label of a block, after the sentence that introduced it, and the
# silence after it: long enough to look, and to press pause.
BLOCK_LEAD_MS = 600
BLOCK_SILENCE_MS = 1200
# A hint is said this many times, then never, until the media keys have gone
# unused for this many days.
HINT_TIMES = 3
HINT_RETURN_DAYS = 14

LABELS = ("table", "code", "diagram", "formula")
HINTS = ("skip", "pause")


def _about_en(minutes):
    if minutes == 1:
        return vc_words.say("duration.one")
    return vc_words.say("duration.more", count=vc_words.number(minutes))


# stop and comma end a label and join its parts. `about` says a number of minutes.
# English is read from the word list each time it is asked for, so a theme is
# heard as soon as it is chosen; the other languages are words of this module.
WORDS = {
    "ja": {
        "stop": "。", "comma": "、", "about": lambda minutes: "約%d分" % minutes,
        "table": "画面に表があります", "code": "画面にコードがあります",
        "diagram": "画面に図があります", "formula": "画面に数式があります",
        "skip": "次へを2回押すと、スキップできます。", "pause": "見たいときは一時停止してください。",
    },
    "zh": {
        "stop": "。", "comma": "，", "about": lambda minutes: "约%d分钟" % minutes,
        "table": "屏幕上有表格", "code": "屏幕上有代码",
        "diagram": "屏幕上有图表", "formula": "屏幕上有公式",
        "skip": "按两次“下一个”可以跳过。", "pause": "想看的话请暂停。",
    },
    "es": {
        "stop": ".", "comma": ", ", "about": lambda minutes: "un minuto" if minutes == 1 else "unos %d minutos" % minutes,
        "table": "Tabla en pantalla", "code": "Código en pantalla",
        "diagram": "Diagrama en pantalla", "formula": "Fórmula en pantalla",
        "skip": "Pulsa Siguiente dos veces para saltar.", "pause": "Pausa si quieres mirar.",
    },
}
# Simplified Chinese only. Traditional Chinese has no words yet, so it gets no cues.
_SIMPLIFIED = {"zh", "zh-cn", "zh-hans", "zh-sg"}


def _english():
    """The cue words of English, from the word list, in the shape of the other languages' words."""
    words = {name: vc_words.say("cue." + name) for name in LABELS}
    words.update((name, vc_words.say("hint." + name)) for name in HINTS)
    words.update(stop="", comma=", ", about=_about_en)  # an English line ends with its own stop
    return words


def words(language):
    """The cue words of a language, or None when it has none."""
    tag = (language or "").replace("_", "-").lower()
    base = tag.split("-")[0]
    if base == "zh":
        return WORDS["zh"] if tag in _SIMPLIFIED else None
    if base == "en":
        return _english()
    return WORDS.get(base)


def label(name, language):
    """The words of a label, with the stop that ends it; empty when the language has none."""
    found = words(language)
    if not found or name not in LABELS:
        return ""
    return found[name] + found["stop"]


def duration(language, seconds):
    """How long the reading that follows takes, in the words of the language: "" or ", about two minutes".

    A front end puts this between its own label word and the stop of the language,
    so that "Answer" becomes "Answer, about two minutes." once a minute or more.
    """
    if seconds is None or seconds < 60:
        return ""
    found = words(language)
    if not found:
        return ""
    return found["comma"] + found["about"](int(seconds / 60.0 + 0.5))


def hint(name, language):
    """The sentence of a hint, or "" when the language has none."""
    found = words(language)
    return found[name] if found and name in HINTS else ""


def join(first, second, language):
    """Two sentences of a cue, spaced the way the language is written."""
    found = words(language)
    if not first or not second:
        return first or second
    return first + (" " if found and found["comma"].endswith(" ") else "") + second


# --- hints that fade ------------------------------------------------------------
# "Press next twice to skip." and "Pause if you want to look." are said the first
# few times, so that a new listener learns the keys, and then never, so that
# nobody hears them for ever. They come back once the media keys have gone unused
# for a fortnight: someone who has not touched them for that long may have
# forgotten. A front end always offers its hint (the segment of a cue names it and
# carries the words); the controller asks `hint_due` when the cue is about to be
# said, says the hint if it is due, and counts it with `hint_given`. So a reading
# that is never played, or is declined, or is played by a controller that does not
# know cues, uses up nothing. The controller also notes every press of a key
# (state.note_keys_used); the counts are kept in the state folder, which holds
# numbers and times and never any text.

def _counts():
    record = state.read_json(state.HINTS)
    return record if isinstance(record, dict) else {}


def hint_due(name, now=None):
    """True when a hint should be said now. Asking does not count: see hint_given.

    It is for the controller; a front end offers its hint and does not ask.
    """
    now = time.time() if now is None else now
    entry = _counts().get(name)
    entry = entry if isinstance(entry, dict) else {}
    try:
        count, last = int(entry.get("count", 0)), float(entry.get("last", 0))
    except (TypeError, ValueError):
        count, last = 0, 0.0
    if count < HINT_TIMES:
        return True
    quiet_since = max(state.keys_last_used() or 0.0, last)
    return now - quiet_since >= HINT_RETURN_DAYS * 86400.0


def hint_given(name, now=None):
    """Count a hint that was said. After the return, the count starts again from one."""
    now = time.time() if now is None else now
    record = _counts()
    entry = record.get(name)
    entry = entry if isinstance(entry, dict) else {}
    try:
        count = int(entry.get("count", 0))
    except (TypeError, ValueError):
        count = 0
    if count >= HINT_TIMES:
        count = 0
    record[name] = {"count": count + 1, "last": now}
    try:
        state.ensure_dirs()
        state.write_json(state.HINTS, record)
    except OSError:
        pass  # a folder that cannot be written must not stop the voice


# --- how long a text takes ------------------------------------------------------
# Measured on this Mac with `say -o` at the default rate (204), and checked in
# tests/test_cues.py. A neural engine is set in words per minute too, so the same
# numbers serve as an estimate for it; they are an estimate, not a promise.
#   English: the corpus of tests/corpus said 184 words a minute of speech in 554
#   words (Samantha); single texts ran from 160 to 226.
#   Japanese: 6.0 characters a second (Kyoko), Chinese: 4.5 (Tingting).
ENGLISH_SHARE = 0.9  # of the rate in words per minute
CHARS_PER_SECOND = {"ja": 6.0, "zh": 4.5}  # at rate 204
_PAUSE = re.compile(r"\[\[slnc (\d+)\]\]")


def speaking_seconds(text, rate=204, language="en"):
    """About how long a prepared text takes to say at `rate`, words per minute, pauses included."""
    text = text or ""
    pauses = sum(int(number) for number in _PAUSE.findall(text)) / 1000.0
    spoken = _PAUSE.sub(" ", text)
    try:
        rate = max(1.0, float(rate))
    except (TypeError, ValueError):
        rate = 204.0
    base = languages.base(language)
    if base in CHARS_PER_SECOND:
        letters = len(re.findall(r"[^\W_]", spoken))
        return letters / (CHARS_PER_SECOND[base] * rate / 204.0) + pauses
    return len(spoken.split()) * 60.0 / (rate * ENGLISH_SHARE) + pauses
