#!/usr/bin/env python3
"""One voice at a time: which controller has a reading sounding.

Every session has a playback controller of its own (controller.py). The rules of a controller
keep its own readings from talking over each other. This is the rule between controllers: at
any moment at most one controller on the machine has a reading sounding.

The rule is a lock, not a convention. A controller takes the file LOCK with `flock` before it
starts a speech process, and lets it go when nothing of it sounds any more: its readings have
ended and nothing waits there, or the listener paused it. The kernel frees the lock of a
controller that dies. A controller that has something to say while another one has the voice
does not start. It keeps the reading in line, asks again from its serving loop, and starts
when the voice is free.

What comes by itself never takes the voice from another controller: a reply, an update, a
prompt line, a ping, a step, the heartbeat line. What the listener does takes it: a key that
starts speech (Play on a paused reading, Previous, Next), a `read` of the reader bridge,
`vc say --now`, the switch. The controller that acts for the listener asks the one that has
the voice to give way, with `interrupt`, and starts when the voice is free
(Controller._take_voice).

The controller that has the voice writes its session and its process number into the lock
file, and takes them out when it lets go. So anybody can read who has the voice without
locking anything: `holder`. Nothing of what is read is ever in that file.

What the voice is doing now is one object and one sentence, made here for every front end:
`now`. It adds no record of its own. It reads what is already written: the master switch, the
record each controller keeps of its own session (control/KEY.media.json, which the Now Playing
helper and a menu read too), the names in the records of the sessions (standing.py) and the
settings. `key_session` says from the same records which session a key acts on, so what the
sentence names is what Play, Previous, Next and Stop steer.
"""
import fcntl
import json
import os
import time

from voice_companion import ownership
from voice_companion import standing
from voice_companion import state

LOCK = os.path.join(state.VC_HOME, "voice.lock")
# What a reading is called in the sentence when nothing names it: a reader front end's that came
# without a title, and an agent's whose session has no name.
SELECTION = "a selection"
REPLY = "a reply"
TITLE_LENGTH = 80  # the longest a title is shown
_RECORD = ".media.json"
_ENDS = ".!?\u2026\u3002\uff01\uff1f"  # marks that end a sentence: no full stop is put after one


class OneVoice:
    """The one voice of the machine, as one controller takes it and lets it go."""

    def __init__(self, session):
        self.session = state.session_key(session)
        self.handle = None  # the lock file, kept open for as long as the controller lives
        self.mine = False  # this controller has the voice
        self.complained = False

    def _open(self):
        """The lock file, opened once. None when it cannot be opened.

        A file that was removed since (the state folder was cleared) is opened again: a lock on
        the file that is gone would shut nobody out.
        """
        if self.handle is not None:
            try:
                if os.fstat(self.handle.fileno()).st_ino == os.stat(LOCK).st_ino:
                    return self.handle
            except OSError:
                pass
            self.close()
        try:
            os.makedirs(os.path.dirname(LOCK), mode=0o700, exist_ok=True)
            self.handle = open(LOCK, "a+", encoding="utf-8")
            os.chmod(LOCK, 0o600)
        except OSError as error:
            self._complain(error)
        return self.handle

    def _complain(self, error):
        if not self.complained:
            self.complained = True
            state.log("VOICE lock cannot be used: %s: %s" % (type(error).__name__, str(error)[:120]))

    def take(self):
        """Take the voice when it is free. True when this controller has it, now or already.

        It never waits. Where the lock cannot be used at all (a folder that cannot be written, a
        file system without locks), nothing is shut out and nothing waits: every controller
        speaks, as before there was a rule.
        """
        if self.mine:
            return True
        handle = self._open()
        if handle is None:
            return True
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False  # another controller has it
        except OSError as error:
            self._complain(error)
            return True
        self.mine = True
        self._write({"session": self.session, "pid": os.getpid(), "since": time.time()})
        return True

    def free(self):
        """Let the voice go. The record goes first, so that nobody reads a name that no longer has it."""
        if not self.mine:
            return
        self.mine = False
        self._write(None)
        try:
            fcntl.flock(self.handle, fcntl.LOCK_UN)
        except (OSError, ValueError):
            pass

    def _write(self, record):
        """Say in the lock file who has the voice, or with None that nobody does."""
        try:
            number = self.handle.fileno()
            os.ftruncate(number, 0)
            if record is not None:
                os.write(number, json.dumps(record, separators=(",", ":")).encode("utf-8"))
        except (OSError, ValueError):
            pass  # the lock is what counts: the record is for those who look

    def close(self):
        """Let the voice go and close the file: the controller leaves."""
        self.free()
        if self.handle is not None:
            try:
                self.handle.close()
            except OSError:
                pass
            self.handle = None


def holder():
    """The key of the session whose controller has the voice now, or None.

    None when the voice is free, and when nobody can tell: the record is read in the instant
    between a controller taking the lock and writing its name. A controller that died left its
    record behind: its process is gone, so the voice is free. Nothing is locked to find this out.
    """
    record = state.read_json(LOCK)
    session = record.get("session")
    if not isinstance(session, str) or not session or not state.pid_alive(record.get("pid")):
        return None
    return session


# --- what the voice is doing now ------------------------------------------------

def title(value):
    """A title as it is shown: what a front end gave, on one line, at most TITLE_LENGTH long. "" for anything else."""
    if not isinstance(value, str):
        return ""
    shown = "".join(mark if mark.isprintable() else " " for mark in value)
    return " ".join(shown.split())[:TITLE_LENGTH].strip()


def record(session):
    """What the controller of one session says of it, or {} when no controller runs for that session.

    A controller writes one small record at every change (Controller._media): whether a reading
    plays there or is paused, how many readings wait, and who started the reading. The record
    of a controller that is gone counts for nothing: the process number in the file beside it
    names no process any more.
    """
    try:
        with open(state.pid_path(session), encoding="utf-8") as handle:
            alive = state.pid_alive(handle.read().strip())
    except OSError:
        alive = False
    return state.read_json(state.media_path(session)) if alive else {}


def records():
    """What every controller that runs says of its own session (see record), by the key of the session."""
    try:
        names = os.listdir(state.CONTROL_DIR)
    except OSError:
        return {}
    found = {}
    for name in sorted(names):
        if name.endswith(_RECORD):
            said = record(name[:-len(_RECORD)])
            if said:
                found[name[:-len(_RECORD)]] = said
    return found


def key_session():
    """The key of the session a key acts on, or None when there is none.

    It is the session whose reading sounds, whichever it is. With nothing sounding, it is the
    session that read last while its reading is paused; else the session the keys are pinned to
    (`vc keys --session`); else the session that read last. A controller marks its session as
    the last when it takes the voice, and a front end marks the session the user writes in.
    The media keys, the keys typed as commands and the keys of the reader bridge all go by
    this, and so does the sentence of `now`.
    """
    with_voice = holder()
    if with_voice and record(with_voice).get("state") == "playing":
        return with_voice
    last = state.current_session()
    if last and record(last).get("state") in ("playing", "paused"):
        return last  # paused; or playing in a controller that could take no lock
    return state.keys_pin() or last


def active(found=None):
    """(session key, its record) of the reading that sounds, or is paused where the keys act; None with neither.

    At most one reading sounds. Several may be paused, each in a controller of its own: the one
    meant is the one Play takes up (see key_session). `found` is what `records` gave, for a
    caller that has it.
    """
    key = key_session()
    said = (record(key) if found is None else found.get(key)) if key else None
    if said and said.get("state") in ("playing", "paused"):
        return key, said
    return None


def _waiting(found):
    """The sessions whose readings wait, as {session, name, count}: the session with the voice first, then by name.

    A reading waits in a controller, and speaks for a session: its controller's own, or the
    one that sent it there, as a ping of another session waits where the voice is. The records
    say for which sessions readings wait (`waiting_by`); one that only says how many (`waiting`,
    a controller from before) is taken to mean the session of its controller.
    """
    counts = {}
    for key, said in found.items():
        by = said.get("waiting_by")
        if not isinstance(by, dict):
            by = {key: said.get("waiting")}
        for session, count in by.items():
            if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                session = state.session_key(session)
                counts[session] = counts.get(session, 0) + count
    owner = ownership.owner()
    rows = [{"session": session, "name": standing.name(session) or session, "count": count}
            for session, count in counts.items()]
    rows.sort(key=lambda row: (row["session"] != owner, row["name"].lower(), row["session"]))
    return rows


def now():
    """What the voice is doing now: one object, the same for every front end, with one sentence that says it.

      voice     "on" or "off": the master switch
      sounding  None, or the reading that sounds or is paused: `session` (the key of the session
                whose controller has it), `title` (what to show: see below), `paused`, and `by`:
                "reader" when a reader front end started it (the bridge, `vc say`), "agent" when
                an agent's session did
      waiting   the sessions whose readings wait, each with `session`, `name` and `count`: a ping
                counts for the session that sent it, wherever it waits
      speed     the multiple of the normal speed, and `rate`, the normal speed in words a minute
      sentence  the sentence of `sentence`, below

    The title of a reader's reading is the title its front end gave (the name of the app the
    text is in, say), or "a selection". The title of an agent's reading is the name of its
    session, or of the session a line speaks for, or "a reply" when that session has no name.
    A title is never text of the reading.
    """
    config = state.load_config()
    found = records()
    sounding = None
    reading = active(found)
    if reading is not None:
        key, record = reading
        by = "reader" if record.get("by") == "reader" else "agent"
        if by == "reader":
            shown = title(record.get("label")) or SELECTION
        else:
            shown = standing.name(record.get("sender") or key) or REPLY
        sounding = {"session": key, "title": shown, "paused": record.get("state") == "paused", "by": by}
    answer = {"voice": "off" if state.is_disabled() else "on", "sounding": sounding, "waiting": _waiting(found),
              "speed": config.get("speed"), "rate": config.get("rate")}
    answer["sentence"] = sentence(answer)
    return answer


def sentence(found):
    """The one sentence for what `now` found, the same wherever it is shown:

      Voice off.  |  Reading TITLE.  |  Paused: TITLE.  |  NAME has a reply waiting.  |
      NAME has N replies waiting.  |  Ready.

    The first that is true is said. Of several sessions with readings that wait, the first is named.
    """
    if found.get("voice") == "off":
        return "Voice off."
    sounding = found.get("sounding")
    if sounding:
        said = ("Paused: %s" if sounding.get("paused") else "Reading %s") % sounding.get("title")
        return said if said[-1:] in _ENDS else said + "."
    waiting = found.get("waiting") or []
    if waiting:
        if waiting[0]["count"] == 1:
            return "%s has a reply waiting." % waiting[0]["name"]
        return "%s has %d replies waiting." % (waiting[0]["name"], waiting[0]["count"])
    return "Ready."
