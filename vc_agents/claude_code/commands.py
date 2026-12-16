#!/usr/bin/env python3
"""A typed `/vc` line in Claude Code: the words of a command to Voice Companion.

The start hook runs such a line at once, without a model turn (start_hook.py);
Confirm leaves it alone, since it is no request for the agent (confirm_hook.py); and
the session rule does not count it as a message of the user's, so it moves nothing
(sessions.py). All three ask this module, so they agree on every line.

A line is matched without regard to capitals, the marks dictation adds at its end, or
the slash (): "/VC Less." is `/vc less`. Without the slash,
a line is a command only when it is `vc` and one word that is a command the start hook
runs, such as "vc help" or "VC less."; anything longer, such as "vc say hello" or
"vc test fails again", stays a message for the agent, as it always was. The words after
a command are put in lower case and lose the closing marks too, except where they are
text to read aloud, a voice's name or a setting and its value, which keep their capitals.
Only the text to read aloud keeps its closing marks: no voice's name or setting's value
ends in one, so "/vc voice Samantha." is the voice Samantha. A word that is empty because
it was typed so, in quotes, stays after `config`: `/vc config confirm-words ""` brings the
setting's default back.
"""
import re
import shlex

# `/vc` or `/voice-companion:vc`, then what is typed after it, or only the marks of dictation: "/vc."
_SLASHED = re.compile(r"^/(?:voice-companion:)?vc(?:[ \t]+(.*)|[.,!?]+)?$", re.I)
# `vc` and one word, without the slash.
_BARE = re.compile(r"^vc[ \t]+(\S+)$", re.I)
# The marks dictation adds at the end of what was said.
MARKS = ".,!?"
# Commands whose words keep their capitals: text to read aloud, a voice's name, a setting and its value.
AS_TYPED = ("say", "test", "voice", "config")
# Of those, the commands whose words are text to read aloud, which keep the closing marks as well.
READ_ALOUD = ("say", "test")
# Commands that take longer than a hook may: the start hook leaves them to the skill and the model. `setup` downloads an
# engine; of `voice`, only `voice add` is slow, which downloads a voice, and its engine first where it is missing.
SLOW = ("setup",)
SLOW_VOICE = ("add",)


def _split(line):
    try:
        return shlex.split(line)
    except ValueError:
        return line.split()  # an apostrophe, as in `/vc say it's fine`


def _command_index(typed):
    """Where the command is in the typed words, past any options written before it; None when there is none."""
    skip = False
    for index, word in enumerate(typed):
        if skip:
            skip = False
        elif word == "--session":
            skip = True
        elif not word.startswith("-"):
            return index
    return None


def _normal(typed):
    """The typed words with the command in lower case and without the marks of dictation at its end, as the words
    after it are too, except for the capitals of AS_TYPED's words and the marks of READ_ALOUD's. Options before the
    command stay as they are."""
    index = _command_index(typed)
    if index is None:
        return typed
    name = typed[index].rstrip(MARKS).casefold()
    rest = typed[index + 1:]
    if name not in AS_TYPED:
        rest = [word.casefold() for word in rest]
    if rest and name not in READ_ALOUD:
        last = rest[-1].rstrip(MARKS)
        if last or (name == "config" and not rest[-1]):
            rest[-1] = last  # a value typed empty, "", is a setting's value: its default again
        else:
            rest.pop()  # nothing but the closing marks of dictation
    return typed[:index] + ([name] if name else []) + rest


def slow(typed):
    """True for the words of a typed line whose command is one of SLOW, or `voice add`: the start hook leaves it to the
    skill, so it starts a turn in which the agent runs it."""
    index = _command_index(typed or [])
    if index is None:
        return False
    if typed[index] == "voice":
        return len(typed) > index + 1 and typed[index + 1].casefold() in SLOW_VOICE
    return typed[index] in SLOW


def _commands():
    """The commands `vc help` lists, and the old names that still work."""
    from voice_companion import cli as engine
    from vc_agents import cli
    return engine.command_names(cli.PROFILE) + list(cli.ALIASES)


def words(prompt):
    """The words of a typed `vc` line as the `vc` command takes them, or None when the prompt is no such line."""
    text = prompt.strip() if isinstance(prompt, str) else ""
    found = _SLASHED.match(text)
    if found:
        return _normal(_split(found.group(1) or ""))
    found = _BARE.match(text)
    if found:
        typed = _normal([found.group(1)])
        if typed and typed[0] in _commands() and not slow(typed):
            return typed  # a command the start hook runs; "vc setup" stays a message, which the skill takes
    return None
