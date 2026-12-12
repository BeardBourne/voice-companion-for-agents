#!/usr/bin/env python3
"""The labels said before a run of updates and before a final reply that needs one.

A listener cannot see where one reading ends and the next begins. So a run of
updates opens with "Update.", and a final reply that comes after updates opens
with "Final reply.", where the answer starts. A final reply that takes a minute
or more to say says so in its label, "Final reply, about two minutes.", and
offers the hint "Press next twice to skip." The words of the labels are this
module's: it is the plugin, not the engine, that knows the parts of an agent's
turn. How a label is said (a little quieter than the text, and not a
stop for the previous and next keys), the hint, and how long a text takes to
say are the engine's: see voice_companion.cues.

A reading is handed over as segments (see voice_companion.prepare). Each label is a cue
segment of its own, the text is a segment or more, and a block that a sentence
introduced is followed by the engine's own label of it, "Table on screen." Nothing of a label
is put into the text, which stays the reading without its cues, so that a controller that does
not know cues still reads all of it. The controller says the hint while it is due and counts
it, so none of that is kept here.

A language that this module has no words for gets no labels: a label in the wrong language
helps nobody.
"""
from voice_companion import cues as engine
from voice_companion import prepare

# About how long a prepared text takes to say. The engine measured it.
speaking_seconds = engine.speaking_seconds

# The words of the labels, with the stop of the language.
WORDS = {
    "en": {"update": "Update", "final": "Final reply", "stop": "."},
    "ja": {"update": "アップデート", "final": "最終回答", "stop": "。"},
    "zh": {"update": "进展", "final": "最终回复", "stop": "。"},
    "es": {"update": "Actualización", "final": "Respuesta final", "stop": "."},
}
# Simplified Chinese only. Traditional Chinese has no words yet, so it gets no labels.
_SIMPLIFIED = {"zh", "zh-cn", "zh-hans", "zh-sg"}


def words(language):
    """The label words of a language, or None when it has none."""
    tag = (language or "").replace("_", "-").lower()
    base = tag.split("-")[0]
    if base == "zh":
        return WORDS["zh"] if tag in _SIMPLIFIED else None
    return WORDS.get(base)


def label(kind, voice_language, seconds=None):
    """The segment of the label before a reading, as a list: empty when the language has no words.

    `kind` is update or final. A label says how long the reading takes, in
    `seconds`, once that is a minute or more, and then offers the hint to skip it.
    """
    found = words(voice_language)
    if not found or kind not in found:
        return []
    length = engine.duration(voice_language, seconds)
    text = found[kind] + length + found["stop"]
    segment = {"text": text, "cue": True}
    sentence = engine.hint("skip", voice_language) if length else ""
    if sentence:
        segment["hint"] = "skip"
        segment["with_hint"] = engine.join(text, sentence, voice_language)
    return [segment]


def body(text, language, voice_language, config):
    """The segments of a reading's text: its words, and a label after each block that a sentence introduced."""
    return prepare.segments(text, language, voice_language, config)


def final(text, language, voice_language, config, after_updates=False, seconds=None):
    """The segments of a final reply: its label when it needs one, then its text.

    It needs one after updates of the same turn, so that the listener hears where
    the answer starts, and when it takes a minute or more to say, so that the
    listener hears how long it is and how to skip it. A short reply on its own is
    read as it is.
    """
    long = bool(engine.duration(voice_language, seconds))
    made = label("final", voice_language, seconds) if after_updates or long else []
    return made + body(text, language, voice_language, config)


def sent(segments):
    """What to hand over as `segments`: the list when it holds a cue, else None, as the reading is its text."""
    return segments if any(segment.get("cue") for segment in segments) else None
