#!/usr/bin/env python3
"""The ladder and the brief switch: how much of a turn you hear, and whose words.

The ladder says how much of a turn is read, least first. Ping is for being away from the
screen: the first paragraph when a turn ends ("Voice companion engine replied: ...") and one
line when something waits for you, and Play reads the whole reply. Above it come the final
reply alone; the final reply and the updates the agent writes between tool calls; and all
that with the steps it takes, which is true verbose (see steps.py). `/vc more` and `/vc less`
move one rung, `/vc hear` sets one by its name (HEAR: pings, replies, updates, everything), and
each rung is one line of RUNGS: its name and what is read there.

Brief is a switch: while it is on, at the end of each turn the agent is asked once for a
spoken version of its final reply, which is what you hear of it (see claude_code/brief.py).
It has no effect at the rung of ping, whose lines cost nothing and ask the agent for nothing.

This module only names things and words them. What is read at each rung is the
hooks' (see claude_code/reply_hook.py and claude_code/step_hook.py).
"""

# The rungs of the ladder, least first: name -> what is read there.
RUNGS = (
    ("ping", "the first paragraph when a turn ends, and one line when something waits for you"),
    ("final", "only the final reply is read"),
    ("updates", "the final reply and the updates between tool calls are read"),
    ("steps", "the final reply, the updates and the steps are read"),
)
LADDER = tuple(name for name, _what in RUNGS)
DEFAULT_RUNG = "updates"
# What each rung is called when it is heard, and typed: the four words of `vc hear`, in the order of the ladder.
HEAR = ("pings", "replies", "updates", "everything")
# With Brief on, the final reply on the ladder is the agent's spoken version of it.
BRIEF_FINAL = "the spoken version of the final reply"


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
    """The rung in one line of words, such as: Hear replies: only the final reply is read.

    With Brief on, the final reply is the agent's spoken version of it; at Ping, Brief waits.
    """
    name = rung(config)
    what = dict(RUNGS)[name]
    if briefs(config):
        what = what.replace("the final reply", BRIEF_FINAL, 1)
    line = "Hear %s: %s." % (hearing(config), what)
    if config.get("brief") and name == "ping":
        line += " Brief is on, and waits for a rung above pings."
    return line
