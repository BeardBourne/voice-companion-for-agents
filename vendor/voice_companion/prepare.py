#!/usr/bin/env python3
"""The one door text goes through on its way to a voice.

Every front-end hands its text to `prepare` and speaks what comes back. None of
them calls the rulebook (`render.py`) itself. Today `prepare` runs the local
rules and nothing else. It is the place where a different way of preparing
text can be chosen later, with the local rules kept as the fallback, without
any front-end changing.

The rulebook stays a pure function: it reads no file and asks nobody. So does
`prepare`. Only `languages_of` may look at the voices this Mac has.

A front end that wants cues (see cues.py) asks for `segments` instead of one
string. A segment is a small dictionary the controller understands:

    {"text": "words to say"}                              the text, said as it is
    {"text": "Table on screen.", "cue": True, "after": 700}   a label: a little
        quieter than the text, then a silence of `after` milliseconds.
        It is not a sentence of the reading: the keys do not stop at it.
    {"text": "Table on screen.", "cue": True, "after": 700, "hint": "pause",
     "with_hint": "Table on screen. Pause if you want to look."}   the same, with
        a hint to say after the label while it is due

`prepare` never decides whether a hint is due: that needs the state folder. The
controller decides, when the label is about to be said.
"""
from voice_companion import cues
from voice_companion import languages
from voice_companion import render
from voice_companion import voices


def languages_of(text, config, fallback="en"):
    """(the language the text is written in, the language of the voice that reads it).

    With detection off, the configured voice reads every text, and its
    language decides how the text is prepared. See voices.reading_language.
    `fallback` is the language returned when the text holds no evidence of one
    (see languages.detect): the language the conversation was last in.
    """
    language = languages.detect(text, fallback) if config.get("languages", True) else languages.DEFAULT
    return language, voices.reading_language(config, language)


def prepare(text, language, voice_language, config):
    """What a voice should say for `text`, with a pause marker where one belongs.

    `language` is the language the text is written in, `voice_language` the
    language of the voice that will read it, and `config` the settings (see
    state.load_config). Today the config does not change the result. A block
    that a sentence introduced is a pause here; for a label said after it, see
    `segments`.
    """
    return render.render(text, language, voice_language)


def cue(name, voice_language, hint=None, after=0, before=0):
    """The segment of one label of the rulebook's blocks, as a list: empty when the language has none.

    `name` is one of cues.LABELS (table, code, diagram or formula). `hint` is the
    name of a hint (cues.HINTS) to offer after the label. The segment then
    carries the name as "hint" and the label with the hint as "with_hint": the
    controller says that one while the hint is due, and the label alone after
    that.
    """
    text = cues.label(name, voice_language)
    if not text:
        return []
    segment = {"text": text, "cue": True}
    sentence = cues.hint(hint, voice_language) if hint else ""
    if sentence:
        segment["hint"] = hint
        segment["with_hint"] = cues.join(text, sentence, voice_language)
    if after:
        segment["after"] = after
    if before:
        segment["before"] = before
    return [segment]


def segments(text, language, voice_language, config, hint=None):
    """The segments of a reading of `text`: its words, and a label after each block a sentence introduced.

    Where the language has no cue words, this is one segment
    holding what `prepare` returns. `hint` names a hint ("pause") to offer after
    the first label only: a reading with three tables is told once.
    """
    parts = render.render_parts(text, language, voice_language)
    made = []
    wanted = hint
    for piece, value in parts:
        if piece == "say":
            made.append({"text": value})
            continue
        label = cue(value, voice_language, hint=wanted, after=cues.BLOCK_SILENCE_MS,
                    before=cues.BLOCK_LEAD_MS)  # value: the kind
        if not label:
            return [{"text": prepare(text, language, voice_language, config)}]
        if label[0].get("hint"):
            wanted = None
        made.extend(label)
    return made
