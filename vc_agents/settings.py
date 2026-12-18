#!/usr/bin/env python3
"""The settings of this plugin, kept in the same file as the engine's own.

The engine knows `voice`, `rate`, `languages`, `media_keys` and `now_playing_title`. These are the
ones that only make sense for an agent's replies. They are registered with the engine, which reads
them from the file, checks them in `vc config` and saves them, and which keeps a setting it does
not know when it saves another. A setting is a switch, a whole number (the smallest it may be) or
one of a few words.

`ladder` and `brief` decide what is read aloud: see modes.py. They are set with `/vc more`,
`/vc less` and `/vc brief`. What the plugin always does has no setting: a new prompt
stops what is still being read, a typed `/vc` command runs at once without a model turn, scripted
runs such as `claude -p` are never read, and the engine's labels and microphone rule are always
on. A key in the file that is none of these, such as a setting of an earlier version, is not read,
so it changes nothing. `confirm` is a switch of its own: while it is on, each message the user sends
is restated before the agent acts (see confirm.py). `confirm_words` and `decline_words` are the
replies that settle a restated message at once, and that answer a question the agent just asked
of its own accord with no read-back, lists typed with commas between them; their defaults are
lines of the engine's word list, words the user says, read when the settings are, and an empty or
broken list is its default again. `read_commands` names the commands of Claude Code itself, such as /recap,
whose output is read aloud (see claude_code/command_output.py); a word that is no command, such as none, reads none.
"""
from voice_companion import state
from voice_companion import words
from vc_agents import modes


def _word_list(key):
    """A default from the word list: its line `key`, a list with commas, read when the setting is read."""
    return lambda: words.say(key)


# name -> (default, kind, what it does). The kind is "switch", "phrases", the smallest whole
# number the setting may have, or the words it takes.
SETTINGS = {
    "ladder": (modes.DEFAULT_RUNG, modes.LADDER,
               "how much of a turn is read: ping, the final reply, the updates between tool calls too, or the "
               "steps too"),
    "brief": (False, "switch", "the agent gives a short spoken version of each final reply, which is what is read"),
    "confirm": (False, "switch", "each new message is restated, and the agent waits for your answer before it acts"),
    "confirm_words": (_word_list("confirm.confirm_words"), state.PHRASES,
                      "the replies that confirm a restated message at once, or say yes to the agent's own question"),
    "decline_words": (_word_list("confirm.decline_words"), state.PHRASES,
                      "the replies that drop a restated message at once, or say no to the agent's own question"),
    "read_commands": (["recap"], state.PHRASES,
                      "the commands of Claude Code itself whose output is read aloud, such as recap; none reads none"),
}


def register():
    """Teach the engine's load_config these settings. Cheap; safe to call again."""
    state.add_settings({name: (default, kind) for name, (default, kind, _what) in SETTINGS.items()})


def defaults():
    """Every setting at its default: the engine's and this plugin's."""
    register()
    return state.default_config()


def load():
    """The settings of the engine and of this plugin, with defaults filled in."""
    register()
    _migrate()
    return state.load_config()


def _migrate():
    """Once: the `mode` of an earlier version becomes the rung of ping or the brief switch, and goes."""
    data = state.read_json(state.CONFIG)
    old = data.pop("mode", None)
    if old is None:
        return
    old = str(old).strip().lower()  # read as the words of a setting always were: whatever their case
    if old == "ping":
        data["ladder"] = "ping"
    elif old == "brief":
        data["brief"] = True
    try:
        state.write_json(state.CONFIG, data)
    except OSError:
        pass  # a home that cannot be written: the old mode is read as Read, as any unknown key is
