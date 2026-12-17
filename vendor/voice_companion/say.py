#!/usr/bin/env python3
"""Read any text aloud. The entry every front-end shares.

Text in, speech out, through the same rules, voices and playback for every
front-end. The `vc say` command, the Quick Action and the speak tool all end
here.
"""
import hashlib
import os
import sys
import time

from voice_companion import client
from voice_companion import ownership
from voice_companion import prepare
from voice_companion import sounding
from voice_companion import state
from voice_companion import voices

SESSION = "vc-say"  # the reader's own session: every reading a reader front end starts plays here
NO_VOICE = ("No voice is installed, so nothing can be read. Install one with `vc setup piper` (neural), "
            "`vc setup kokoro` (neural, larger) or `vc setup espeak` (small, robotic).")
# Why the controller did not take a reading (`why` in its answer), in words for the user.
NOT_TAKEN = {"held": "a microphone is in use, and nothing is read while it is"}


def silent_reason(config, voice_language):
    """Why nothing can be read on this machine, in words that say what to do, or None when a voice can.

    A machine with no system voices (Linux) reads with an engine. With none installed, the voice a reading
    would get is one that is not there, and the reading would fail after the one who asked had been told it
    was read. With an engine and no way to play sound, it fails the same way. A server that answers has
    opened its sound output, so only a machine with no server running is asked.
    """
    if sys.platform == "darwin" or voices.STUBBED:
        return None
    from voice_companion import engines
    from voice_companion.engines import sound
    chosen = voices.resolve_voice(config.get("voice"), voice_language, config.get("voices"))
    name = engines.split(chosen)[0]
    if name is None or name == "fake":
        return None
    if not engines.usable(chosen):
        return NO_VOICE
    if os.environ.get("VC_ENGINE_SINK") or engines.running(name):
        return None
    ok, what, fix = sound.check(portaudio=name != "espeak")
    return None if ok else "%s %s" % (what, fix)


def target_session(by="reader"):
    """Where to play.

    A reading that a reader front end starts (`by` "reader": `vc say`, the Quick Action, the
    reader bridge) plays in a session of its own, SESSION, whether or not an agent session has
    the voice. It is one-time: it never joins the agent's queue or list, and the agent's readings
    and pings wait for the voice in their own controller while it sounds. An agent's own reading
    (`by` "agent", the speak tool) keeps the session that has the voice, whether or not its
    controller runs now: a controller that is not running is started (client.enqueue does), and
    the text is in the same queue as that session's replies. While nobody has the voice, and
    while a reading begun there then is still going and the owner's controller is not running,
    the text waits in SESSION: starting the owner's controller would talk over it.
    """
    if by != "agent":
        return SESSION
    owner = ownership.owner()
    if not owner:
        return SESSION
    if client.is_available(owner) or not _going_on(SESSION):
        return owner
    return SESSION


def _going_on(session):
    """True when the session's controller runs and has a reading playing, paused or waiting."""
    try:
        if not client.is_available(session):
            return False
        status = client.command(session, "status")
    except (OSError, ValueError):
        return False
    return bool(status.get("current") or status.get("queue"))


def read_aloud(source, now=False, kind="final", by="reader", label=None):
    """Speak `source`. Return (ok, a line for the user).

    The user asked for this reading, and it is read as a final reply unless the caller
    says otherwise (see controller.KINDS): it cuts an update or a step that plays in its
    controller and drops the ones that wait. `now` stops what is being read first, wherever
    it sounds, and the reading takes the voice (see sounding.py). Without it the reading
    waits its turn: behind what waits in its session, and for the voice while the controller
    of another session has it.

    `by` says who started the reading, for the state every front end shows (sounding.now) and
    for the session it plays in (target_session): a reader front end, as the command and the
    Quick Action are, unless the caller says "agent", as the speak tool does. A reader
    front end's reading is one-time: it plays in `SESSION`, is in the list while it goes on,
    and leaves it when it ends, finished or stopped. An agent's reading plays in the session
    that has the voice and is in its list as a final reply is. `label` is what a reader front
    end calls what it reads.
    """
    if state.is_disabled():
        return False, "Voice Companion is off. Run `vc on` first."
    if not (source or "").strip():
        return False, "There is nothing to read."
    config = state.load_config()
    language, voice_language = prepare.languages_of(source, config)
    silent = silent_reason(config, voice_language)
    if silent:
        return False, silent
    text = prepare.prepare(source, language, voice_language, config)
    if not text.strip():
        return False, "There is nothing to read once code and tables are left out."
    # A sentence that introduced a block is followed by a short label, "Table on
    # screen." The hint that a reader may pause is offered with the first one; the
    # controller says it while it is due.
    segments = prepare.segments(source, language, voice_language, config, hint="pause")
    labelled = any(segment.get("cue") for segment in segments)
    slow = False
    if now:
        # The listener takes the voice, and says so before anything is ended: the stop lets the voice
        # go for a moment, and what waits for it elsewhere does not start in that moment.
        sounding.take_begins()
    try:
        if now:
            stop()  # first: what was going on in a session of our own no longer keeps the text there
        session = target_session(by)
        reading_id = "say-" + hashlib.sha1(("%s|%f" % (text, time.time())).encode("utf-8")).hexdigest()[:12]
        result = client.enqueue(session, text, reading_id, config.get("voice"), state.speech_rate(config),
                                kind=kind, language=voice_language, segments=segments if labelled else None,
                                take=now, by=by, label=label)
        slow = bool(result.get("unanswered"))
    finally:
        if now and not slow:  # a controller that was slow to answer may still take it: the mark runs out
            sounding.take_ends()
    # A controller that is alive but slow to answer has the text and will read it. One that
    # answered no (switched off a moment ago, say) did not take it.
    if not result.get("ok") and not (result.get("unanswered") and client.is_available(session)):
        return False, "Could not start playback: %s" % result.get("error", "unknown error")
    why = NOT_TAKEN.get(result.get("why"), result.get("why") or "it was not taken")
    if result.get("ok") and result.get("listed"):
        # A final reply that came while a microphone is in use goes into the list unheard. It was
        # taken: an agent that called the speak tool has nothing to retry or to explain.
        return True, "Kept in the list, where Previous reaches it: %s." % why
    if result.get("ok") and not result.get("added") and not result.get("duplicate"):
        return False, "Not read: %s." % why
    voice = voices.label(voices.resolve_voice(config.get("voice"), voice_language, config.get("voices")), voice_language)
    if result.get("voice") == "elsewhere":
        # One voice at a time: it was taken, and is read when the reading that sounds ends or is paused.
        return True, "Waiting for the voice: another reading has it. %d characters with %s." % (
            len(source.strip()), voice)
    return True, "Reading %d characters with %s." % (len(source.strip()), voice)


def stop(session=None):
    """Stop what is being read. Return True when something was told to stop.

    In `session`, or the session that has the voice, and in our own as well: a
    reading begun there while nobody had the voice goes on after a session takes
    it, and nothing else would end it (`vc say --now`, the reader bridge and the
    speak tool's stop_speaking all stop here). And in the session whose controller
    is sounding now, whichever it is (sounding.holder): Stop ends what is heard.

    What only waits for the voice in one of those sessions is left there
    (`unless_waiting`): a ping that came while another controller was sounding was
    not being read, and it is said when the voice is free again.
    """
    stopped = False
    for name in dict.fromkeys(filter(None, (session or ownership.owner() or SESSION, SESSION, sounding.holder()))):
        try:
            if client.is_available(name):
                client.command(name, "interrupt", unless_waiting=True)
                stopped = True
        except (OSError, ValueError):
            pass
    return stopped
