#!/usr/bin/env python3
"""The ladder and the brief switch: how much of a turn you hear, and whose words.

The ladder says how much of a turn is read, least first. Ping is for being away from the
screen: the first paragraph when a turn ends ("Voice companion engine replied: ...") and one
line when something waits for you, and Play reads the whole reply. Above it come the final
reply alone; the final reply and the updates the agent writes between tool calls; and all
that with the steps it takes, which is true verbose (see steps.py). `/vc more` and `/vc less`
move one rung, `/vc hear` sets one by its name (HEAR: pings, replies, updates, everything), and
each rung is one line of RUNGS: its name and what is read there. The rung of the steps is
experimental, and every line that names it says so.

Brief is a switch: while it is on, at the end of each turn the agent is asked once for a
spoken version of its final reply, which is what you hear of it (see claude_code/brief.py).
It has no effect at the rung of ping, whose lines cost nothing and ask the agent for nothing.

The reader apps show the two as one menu, Agent Replies: How Much You Hear (Pings Only,
Replies, Replies and Updates, Everything (Experimental)) and How a Reply Is Read (In Full,
In Brief: Brief off and on). The lines here use the menu's words (HEARD, and a reply "read
in full" or "read in brief"), and `vc hear --json` gives the apps both settings (state).

This module only names things and words them. What is read at each rung is the
hooks' (see claude_code/reply_hook.py and claude_code/step_hook.py).
"""

# Brief needs the speak tool's server, which the plugin's manifest starts with `sh` outside the hook shell: on
# Windows that command is not there, so Brief is not on Windows yet (see cli.py and the README).
BRIEF_NOT_WINDOWS = "Brief is not on Windows yet, so a reply is read in full."

# The rungs of the ladder, least first: name -> what is read there, with the final reply read in {how}: full or brief.
RUNGS = (
    ("ping", "the first paragraph when a turn ends, and one line when something waits for you"),
    ("final", "the final reply of each turn, read in {how}"),
    ("updates", "the updates between tool calls and the final reply, read in {how}"),
    ("steps", "the steps, the updates and the final reply, read in {how}"),
)
LADDER = tuple(name for name, _what in RUNGS)
DEFAULT_RUNG = "updates"
# What each rung is called when it is heard, and typed: the four words of `vc hear`, in the order of the ladder.
HEAR = ("pings", "replies", "updates", "everything")
# How a line names each rung: as the reader apps' menu does, "You hear replies and updates".
HEARD = {"ping": "pings only", "final": "replies", "updates": "replies and updates",
         "steps": "everything (experimental)"}
# Said after the line of ping while Brief is on: it waits for a rung that reads a reply.
BRIEF_WAITS = "Above pings, a reply is read in brief."


def rung(config):
    """The rung of the ladder that is set; an unknown one is read as the default."""
    found = config.get("ladder")
    return found if found in LADDER else DEFAULT_RUNG


def hearing(config):
    """The name of the rung that is set, as `vc hear` takes it: pings, replies, updates or everything."""
    return HEAR[LADDER.index(rung(config))]


def rung_named(word):
    """The rung that a word of `vc hear` names, or None for any other word."""
    return LADDER[HEAR.index(word)] if word in HEAR else None


def pings(config):
    """True at the rung of ping: a turn ends with a ping, and nothing of the turn is read before it."""
    return rung(config) == "ping"


def briefs(config):
    """True when the agent is asked for a spoken version of its final reply: Brief is on, above the rung of ping."""
    return bool(config.get("brief")) and not pings(config)


def reads_updates(config):
    """True when the updates between tool calls are read: at the rung of updates and above."""
    return LADDER.index(rung(config)) >= LADDER.index("updates")


def reads_steps(config):
    """True when the steps the agent takes are read too: at the rung of steps."""
    return rung(config) == "steps"


def step(config, by):
    """The rung `by` rungs up (1) or down (-1) from the one that is set, or None past either end."""
    index = LADDER.index(rung(config)) + by
    return LADDER[index] if 0 <= index < len(LADDER) else None


def describe(config):
    """The rung in one line of words, and how a reply is read there, such as:
    You hear replies: the final reply of each turn, read in full.

    With Brief on, the final reply is read in brief: the agent's spoken version of it. At Ping, Brief waits.
    """
    name = rung(config)
    line = "You hear %s: %s." % (HEARD[name], dict(RUNGS)[name].format(how="brief" if briefs(config) else "full"))
    if config.get("brief") and name == "ping":
        line += " " + BRIEF_WAITS
    return line


def state(config):
    """Both settings as data, for a program such as the reader apps' menu: what `vc hear --json` prints.
    `hear` is the word of `vc hear` for the rung, and `brief` whether Brief is on (also at Ping, where it waits)."""
    return {"hear": hearing(config), "brief": bool(config.get("brief"))}
