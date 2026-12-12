#!/usr/bin/env python3
"""The fixed words Voice Companion says, from a word list that a theme can replace.

Whatever Voice Companion says in words of its own, and never the agent's or the
user's, comes from one word list per language: the renderer's few words ("this",
"Here's some code."), the labels of blocks and their hints, how long a reading
takes, the prompt line, the line of a ping, the words of a step, the first-run line,
the words of Confirm and the line of Brief. Each line has a key, and a line may
hold fields in braces that the caller fills:

    words.say("prompt.approval", action="stop the old controller")
    -> "Approval needed: stop the old controller."

The lines live in themes/<theme>/<language>.json, one flat JSON object of keys and
lines. The default theme has a list for English, Japanese, Simplified Chinese and
Spanish; every list holds the same keys. A front end does not pass a language yet,
so the English lines are the ones said, and the other lists are data for it.
docs/words.md says what every key is for. A theme is a file of its own that holds
the lines it changes. Every line it
leaves out, and every line of its own that does not fit (a field the caller does not
give, a brace out of place), is the default theme's. A theme cannot add keys.

Two small rules make a filled line read as a sentence. A line that begins with a
field begins with a capital letter, unless the first word of the field has a capital
inside it: a name such as "iOS" or "macOS" keeps its form. And a field that ends with
a mark that ends a sentence (".", "!", "?", "…", or the Japanese and Chinese "。",
"！", "？") takes the place of a full stop right after it in the line, so that
"Approval needed: push it now?" never becomes "...now?."

Nothing in a field is checked here: a front end passes the line it composed through
`prepare`, as it does any text, before a voice says it.
"""
import json
import os
import string

THEMES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "themes")
DEFAULT = "default"
LANGUAGE = "en"  # the language asked for when the caller names none
THEME = DEFAULT  # the theme in use
_ENDS = ".!?…。！？"  # marks that end a sentence: a full stop after one is dropped
_FORMATTER = string.Formatter()
_files = {}  # (theme, language) -> the lines of that file
_merged = {}  # (theme, language) -> the default lines with the theme's own over them


def reload():
    """Forget the files read so far, so that the next line is read from disk again."""
    _files.clear()
    _merged.clear()


def _read(theme, language):
    """The lines of one file: a flat JSON object of text. A theme's file that is missing or broken has none.

    The default theme's file is part of the engine: a problem with it is raised, never hidden.
    """
    path = os.path.join(THEMES, theme, language + ".json")
    if (theme, language) not in _files:
        try:
            with open(path, encoding="utf-8") as handle:
                found = json.load(handle)
            if not isinstance(found, dict) or not all(
                    isinstance(key, str) and isinstance(line, str) for key, line in found.items()):
                raise ValueError("%s is not a flat object of lines" % path)
        except (OSError, ValueError):
            if theme == DEFAULT:
                raise
            found = {}
        _files[(theme, language)] = found
    return _files[(theme, language)]


def _spoken(language):
    """The language asked for when its list is there; None when it is not (English is then said)."""
    if not language or language == LANGUAGE:
        return language or None
    try:
        _read(DEFAULT, language)
    except (OSError, ValueError):
        return None
    return language


def lines(theme=None, language=LANGUAGE):
    """Every line of a theme in a language, by key: the default theme's, with the theme's own over them."""
    theme = theme or THEME
    if (theme, language) not in _merged:
        merged = dict(_read(DEFAULT, language))
        if theme != DEFAULT:
            merged.update((key, line) for key, line in _read(theme, language).items() if key in merged)
        _merged[(theme, language)] = merged
    return _merged[(theme, language)]


def keys(language=LANGUAGE):
    """Every key of the word list, in order."""
    return sorted(_read(DEFAULT, language))


def fields(key, language=LANGUAGE):
    """The names of the fields of a line, in the order they come in the default theme."""
    return [name for _literal, name, _spec, _conversion in _FORMATTER.parse(_read(DEFAULT, language)[key])
            if name is not None]


def _fill(line, given):
    """A line with its fields filled. A field it names and `given` lacks is a KeyError."""
    out, after_end = [], False
    for literal, name, spec, conversion in _FORMATTER.parse(line):
        if after_end and literal.startswith("."):
            literal = literal[1:]  # the field ended the sentence already
        out.append(literal)
        if name is None:
            continue
        if not name or name.isdigit() or spec or conversion:
            raise ValueError("a field is a name in braces and nothing more: %r" % line)
        value = " ".join(str(given[name]).split())
        out.append(value)
        after_end = bool(value) and value[-1] in _ENDS
    text = "".join(out)
    first = text.split(" ", 1)[0]
    if line.startswith("{") and not line.startswith("{{") and not any(mark.isupper() for mark in first[1:]):
        text = text[:1].upper() + text[1:]  # a line that begins with a field begins as a sentence does
    return text


def say(key, language=None, **given):
    """The line `key` of the theme in use, with its fields filled from `given`. An unknown key is a KeyError.

    `language` asks for another language's list (the front end passes the session's). A
    language without a file falls back to English rather than crash, as the old behaviour did.
    """
    language = _spoken(language) or LANGUAGE
    default = _read(DEFAULT, language)[key]
    line = lines(language=language)[key]
    if line != default:
        try:
            return _fill(line, given)
        except (KeyError, IndexError, ValueError):
            pass  # a theme's line that does not fit what the caller gives: the default's is said
    return _fill(default, given)


def number(count, language=None):
    """A count in words of the list ("two"), or in figures where the list has no word for it ("12")."""
    try:
        return say("number.%d" % count, language=language)
    except KeyError:
        return "%d" % count
