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
(Controller._take_voice). Whoever lets the voice go in order to take it says so first
(`take_begins`): until that take has come, nothing that comes by itself starts.

A reading that a reader front end starts (`vc say`, the Quick Action, the reader bridge) is
one-time and sounds in a controller of its own (`vc-say`), whether or not an agent session
has the voice: the agent's readings and pings wait for it in their own controller, and that
controller gives the `arrived` sound once for each reading that comes to wait. While it sounds
`key_session` gives it the keys, and the controller that holds the voice keeps the pointer
the keys follow on its session, so that whoever stops what the voice was reading (the
add-on's follow, when the user writes in a session) finds it. When it ends its controller
puts that pointer back to the session with the voice (`ownership.owner`), or to nobody when
there is none, and keeps no place of the reading in any list (see Controller._forget_reader).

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
import json
import os
import time

from voice_companion import ownership
from voice_companion import platforms
from voice_companion import standing
from voice_companion import state

LOCK = os.path.join(state.VC_HOME, "voice.lock")
# The listener's own action is taking the voice: the file is there, and young (see take_begins).
TAKING = os.path.join(state.VC_HOME, "voice.taking")
# A take that has not come this long after it was said to be on its way is not coming: whoever said
# so is gone. A controller that had to be started for it is there well within this time.
TAKE_SECONDS = float(os.environ.get("VC_TAKE_SECONDS") or "3.0")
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
            if platforms.IS_WINDOWS:
                return self.handle  # the file is not unlinked under a holder on Windows (it cannot be)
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

    def take(self, asked=False):
        """Take the voice when it is free. True when this controller has it, now or already.

        It never waits. Where the lock cannot be used at all (a folder that cannot be written, a
        file system without locks), nothing is shut out and nothing waits: every controller
        speaks, as before there was a rule. `asked` says that the listener's own action takes
        it; the record says so, for whoever asks how a reading elsewhere came to its end (took).
        """
        if self.mine:
            return True
        handle = self._open()
        if handle is None:
            return True
        try:
            if not platforms.try_lock(handle):
                return False  # another controller has it
        except OSError as error:
            self._complain(error)
            return True
        self.mine = True
        self._write({"session": self.session, "pid": os.getpid(), "since": time.time(), "asked": bool(asked)})
        return True

    def clear_stale(self):
        """Take a record out of the lock file that names a holder though nobody has the lock. True when one was taken out.

        A controller that died left its record behind, and whoever reads it (holder) goes by
        whether its process still runs. Once that process number has gone to another process,
        the record would name a holder for ever, and what waits for the voice elsewhere would
        never find it free. The lock itself knows better: when it can be taken, nobody has the
        voice. It is taken for the moment it takes to empty the record, and let go again; no name
        is written, so nobody is told to give way to a controller that only looked.
        """
        if self.mine:
            return False
        handle = self._open()
        if handle is None:
            return False
        try:
            if not platforms.try_lock(handle):
                return False
        except OSError:  # the lock cannot be used
            return False
        try:
            if not self._held_record():
                return False
            self._write(None)
            state.log("VOICE record of a holder that is gone taken out")
            return True
        finally:
            platforms.unlock(handle)

    def _held_record(self):
        """The record in the lock file while this object holds its lock.

        On Windows the lock on byte 0 keeps every other handle, this process's own others included, from reading
        that byte; the record of a file written by hand starts there (see _record). So it is read through the
        handle that holds the lock.
        """
        if not platforms.IS_WINDOWS or self.handle is None:
            return _record()
        try:
            number = self.handle.fileno()
            record = None
            for start in (1, 0):
                os.lseek(number, start, os.SEEK_SET)
                data = os.read(number, 1 << 20)
                try:
                    record = json.loads(data.decode("utf-8")) if data else None
                except ValueError:
                    record = None
                if isinstance(record, dict):
                    return record
            return {}
        except OSError:
            return {}

    def free(self):
        """Let the voice go. The record goes first, so that nobody reads a name that no longer has it."""
        if not self.mine:
            return
        self.mine = False
        self._write(None)
        platforms.unlock(self.handle)

    def _write(self, record):
        """Say in the lock file who has the voice, or with None that nobody does.

        On Windows the lock is on byte 0 of the file, which no other process may read: the
        record is written from byte 1 on, and read from there (see _record).
        """
        try:
            number = self.handle.fileno()
            keep = 1 if platforms.IS_WINDOWS else 0
            os.ftruncate(number, keep)
            if record is not None:
                if platforms.IS_WINDOWS:
                    os.lseek(number, keep, os.SEEK_SET)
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
    return _holding().get("session")


def _record():
    """The record in the lock file, or {} when there is none or it cannot be read.

    On Windows byte 0 is locked by the holder, and reading it from another process is refused:
    the record is read from byte 1 on. A state folder written by hand (a test, a tool) holds
    plain JSON from byte 0, and is read so when the record from byte 1 is not JSON.
    """
    if not platforms.IS_WINDOWS:
        return state.read_json(LOCK)
    try:
        with open(LOCK, "rb") as handle:
            handle.seek(1)
            data = handle.read()
            try:
                record = json.loads(data.decode("utf-8")) if data else None
            except ValueError:
                record = None
            if record is None:
                handle.seek(0)
                data = handle.read()
                try:
                    record = json.loads(data.decode("utf-8")) if data else None
                except ValueError:
                    record = None
            return record if isinstance(record, dict) else {}
    except OSError:
        return {}


def _holding():
    """The record of the controller that has the voice now, or {} (see holder)."""
    record = _record()
    session = record.get("session")
    if not isinstance(session, str) or not session or not state.pid_alive(record.get("pid")):
        return {}
    return record


def took(session=None):
    """True when the listener's own action took the voice for the controller that has it now, of another
    session than `session`.

    Whoever watches a reading of its own (the reader bridge) asks this when that reading was cut
    short: another reading took its place then. A reading that had only waited, and started a
    beat after the voice was let go, took nobody's place.
    """
    record = _holding()
    other = record.get("session")
    mine = state.session_key(session) if session else None
    return bool(other and other != mine and record.get("asked") is True)


def take_begins():
    """Say that the listener's own action is taking the voice. Until that take has come, nothing that comes by itself starts.

    The listener's action often lets the voice go before it takes it: a `read` of the reader
    bridge and `vc say --now` end what sounds first, and only then hand their text to a
    controller, which may have to be started for it. What waited for the voice elsewhere would
    start in between, say a word and be cut off, and the take would drop it with everything
    else that controller had in line. So whoever is about to take the voice says so before it
    ends anything, with a file whose age counts (TAKING), and says when the take has come
    (take_ends). A controller that acts for the listener says so too while it asks another one
    to give way (Controller._ask_for_voice). One that never says the end is forgotten after
    TAKE_SECONDS.
    """
    try:
        os.makedirs(os.path.dirname(TAKING), mode=0o700, exist_ok=True)
        with open(TAKING, "a", encoding="utf-8"):
            pass
        os.utime(TAKING, None)
    except OSError:
        pass  # nothing waits for a take then, as before there was a mark


def take_ends():
    """The take has come, or will not come: what waits for the voice goes by the lock alone again."""
    try:
        os.unlink(TAKING)
    except OSError:
        pass


def take_under_way():
    """True while the listener's own action is taking the voice (see take_begins)."""
    try:
        age = time.time() - os.stat(TAKING).st_mtime
    except OSError:
        return False
    return -TAKE_SECONDS < age < TAKE_SECONDS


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
    except (OSError, ValueError):  # no file; or one that is no text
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


def key_session(found=None):
    """The key of the session a key acts on, or None when there is none.

    It is the session whose reading sounds, whichever it is. With nothing sounding, it is the
    session whose reading was paused last, in whichever controller that is; else the session
    the keys are pinned to (`vc keys --session`); else the session that read last. A controller
    marks its session as the last when it takes the voice, and a front end marks the session
    the user writes in. The media keys, the keys typed as commands and the keys of the reader
    bridge all go by this, and so does the sentence of `now`.

    A paused reading lets the voice go, and what waited elsewhere is said meanwhile and makes
    its own session the last. The paused reading is still the one Play takes up when that is
    over: the last session alone would leave it paused where no key reaches it. A reader's
    reading marks its session current only while it sounds: when it ends, its controller puts
    the pointer back to the session with the voice, the one pinned or the one the user last
    wrote in, or to nobody when there is none. `found` is what `records` gave, for a caller
    that has it.
    """
    def said(session):
        return (record(session) if found is None else found.get(session)) or {}

    with_voice = holder()
    if with_voice and said(with_voice).get("state") == "playing":
        return with_voice
    last = state.current_session()
    if last and said(last).get("state") == "playing":
        return last  # it plays in a controller that could take no lock
    paused = _paused_last(records() if found is None else found)
    if paused:
        return paused
    return state.keys_pin() or last


def _paused_last(found):
    """The key of the session whose reading was paused last, or None when no reading is paused.

    A controller says since when its reading is paused (`paused_since`); one from before that
    says only when it last wrote its record (`updated`).
    """
    def since(key):
        for name in ("paused_since", "updated"):
            value = found[key].get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return value
        return 0.0

    paused = [key for key, said in found.items() if said.get("state") == "paused"]
    return max(paused, key=lambda key: (since(key), key)) if paused else None


def active(found=None):
    """(session key, its record) of the reading that sounds, or is paused where the keys act; None with neither.

    At most one reading sounds. Several may be paused, each in a controller of its own: the one
    meant is the one Play takes up (see key_session). `found` is what `records` gave, for a
    caller that has it.
    """
    key = key_session(found)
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
