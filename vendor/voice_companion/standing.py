#!/usr/bin/env python3
"""Where the sessions stand: one small record per session, and the line Next says about them.

A front end that runs sessions (the plugin of a coding agent) keeps one record for each of them
in VC_HOME/status, a JSON file named after the session. It writes the record again at each
event of the session and removes it when the session ends. A record holds:

  name    what the session is called, in words: "Voice companion engine"
  state   "working" while a turn runs; "waiting" while something waits for the user, a prompt
          or a question the turn ended on; "done" when the turn ended and nothing waits. A
          record with no state is a session where nothing has happened yet.
  since   when the work began, in seconds since 1970: the user's last message
  step    the words of the step the session took last, while it works: "Running the tests."
  waits   the line of what waits for the user: "Approval needed: run the tests."
  at      when the record was written

Next, pressed when nothing plays, nothing waits and nothing newer is in the list, says one line
built from these records (see controller.py): how the current session stands, then how the
others do. The line is made of the `status.` lines of the word list, by rules; nobody is asked
anything. A record holds no reply: only a name, the words of a step and the line of a prompt.

No hook tells of a turn stopped with Esc, or of a session that crashed, so a record may say
"working" when nothing works any more. The line says only what is known: a record written before
the Mac started is over, and a session that works but has sent no event for QUIET seconds is
said to have sent no news for that long, and is not counted among the sessions that work.
"""
import os
import time

from voice_companion import ownership
from voice_companion import platforms
from voice_companion import state
from voice_companion import words

DIR = os.path.join(state.VC_HOME, "status")
LOCK = os.path.join(DIR, ".lock")
STATES = ("working", "waiting", "done")
# A record nobody has written for this long is from a session that ended without a word: it
# crashed, or the Mac went off. It is left out of the line, and removed. A day, as long as a
# session may keep the voice without a word (ownership.idle_seconds): a prompt that waits all
# night is still named in the morning. A record written before the Mac started goes as well.
STALE = 24 * 3600.0
# A session that works and has sent no event for this long may have been stopped with Esc, or
# may run one long step: Next says how long it has been quiet, not how long it works.
QUIET = 600.0
# The longest a field of a record is said: a record is a file anybody could write.
LIMITS = {"name": 80, "step": 160, "waits": 400}


def path(session_id):
    """The file of a session's record."""
    return os.path.join(DIR, state.session_key(session_id) + ".json")


def read(session_id):
    """A session's record, or {} when it has none."""
    return state.read_json(path(session_id))


class _Locked:
    """One writer at a time: two tool calls of one session can start together."""

    def __enter__(self):
        os.makedirs(DIR, mode=0o700, exist_ok=True)
        self.handle = open(LOCK, "a+", encoding="utf-8")
        platforms.lock(self.handle)
        return self

    def __exit__(self, *_exc):
        try:
            platforms.unlock(self.handle)
        finally:
            self.handle.close()
        return False


def update(session_id, **fields):
    """Write a session's record: the fields given, over the ones it had. A field given as None goes.

    Return the record as it was written. A folder that cannot be written loses the record,
    never the event: the record is a courtesy.
    """
    try:
        state.ensure_dirs()
        with _Locked():
            record = read(session_id)
            for key, value in fields.items():
                if value is None:
                    record.pop(key, None)
                else:
                    record[key] = value
            record["at"] = time.time()
            state.write_json(path(session_id), record)
            return record
    except OSError:
        return {}


def name(session_id):
    """What a session is called, in words, as its record says it; "" when it has no record or no name."""
    return _text(read(session_id), "name")


def forget(session_id):
    """Remove a session's record: the session has ended."""
    try:
        os.unlink(path(session_id))
    except OSError:
        pass


def _number(value):
    """A time from a record, or None when it is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


def _text(record, field):
    """A field of a record as words: a string, folded into one line and at most as long as LIMITS says."""
    value = record.get(field)
    if not isinstance(value, str):
        return ""
    value = " ".join(value.split())
    return value[:LIMITS.get(field, 200)].strip()


def records(now=None):
    """Every record that is not stale, by the key of its session. A stale one is removed.

    Stale: nobody wrote it for STALE seconds, or it was written before the Mac started.
    """
    now = time.time() if now is None else now
    try:
        names = os.listdir(DIR)
    except OSError:
        return {}
    boot = ownership.boot_time()
    found = {}
    for name in names:
        if not name.endswith(".json") or name.startswith("."):
            continue
        file = os.path.join(DIR, name)
        record = state.read_json(file)
        at = _number(record.get("at"))
        if at is None or now - at > STALE or (boot and at < boot - ownership.BOOT_SLACK):
            try:
                os.unlink(file)
            except OSError:
                pass
            continue
        found[name[:-len(".json")]] = record
    return found


def duration(seconds):
    """How long something has run, in words of the list: "less than a minute", "about three minutes"."""
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return words.say("status.less_than_a_minute")
    minutes = int(seconds / 60.0 + 0.5)
    if minutes < 60:
        return words.say("status.minute") if minutes == 1 else words.say("status.minutes",
                                                                          count=words.number(minutes))
    hours = int(minutes / 60.0 + 0.5)
    return words.say("status.hour") if hours == 1 else words.say("status.hours", count=words.number(hours))


def _quiet_for(record, now):
    """How long a working session has sent no event, past QUIET; None while it sends them."""
    at = _number(record.get("at"))
    return now - at if at is not None and now - at > QUIET else None


def _own(record, now):
    """How the current session stands, in a sentence or two; "" when its record says nothing."""
    found = record.get("state")
    if found == "working":
        quiet = _quiet_for(record, now)
        if quiet is not None:
            said = words.say("status.quiet", duration=duration(quiet))
        else:
            since = _number(record.get("since")) or _number(record.get("at")) or now
            said = words.say("status.working", duration=duration(now - since))
        step = _text(record, "step")
        return said + (" " + words.say("status.step", step=step) if step else "")
    if found == "waiting":
        waits = _text(record, "waits")
        return words.say("status.waiting") + (" " + waits if waits else "")
    if found == "done":
        return words.say("status.done")
    return ""


def _names(names):
    """Names said as one: "A", "A and B", "A, B and C"."""
    if len(names) == 1:
        return names[0]
    return words.say("status.and", names=", ".join(names[:-1]), last=names[-1])


def _counted(names):
    """Each name once, in order: several sessions of one name are counted ("two web app sessions")."""
    order, count = [], {}
    for name in names:
        same = " ".join(name.split()).lower()
        if same not in count:
            order.append((same, name))
            count[same] = 0
        count[same] += 1
    said = []
    for same, name in order:
        if count[same] == 1:
            said.append(name)
            continue
        number = words.number(count[same])
        label = words.say("status.same_name", count=number, name=name)
        if said and label.startswith(number[:1].upper() + number[1:]):
            label = number + label[len(number):]  # a count inside the line is no start of a sentence
        said.append(label)
    return said


def line(current, now=None):
    """Where things stand, in one line of words: the current session first, then the others.

    `current` is the session the user last sent a message in. Of the others, the line says how
    many are working and names those that wait for the user, the one that has waited longest
    first, and counts those of one name ("two web app sessions"); one that waits alone says what
    it waits for. With nothing to say of anybody it says that nothing is running.
    """
    now = time.time() if now is None else now
    found = records(now)
    mine = found.pop(state.session_key(current), None) if current else None
    parts = [_own(mine, now)] if mine else []
    working = sum(1 for record in found.values()
                  if record.get("state") == "working" and _quiet_for(record, now) is None)
    if working == 1:
        parts.append(words.say("status.one_working"))
    elif working > 1:
        parts.append(words.say("status.more_working", count=words.number(working)))
    waiting = [record for _key, record in sorted(found.items(), key=lambda item: _number(item[1].get("at")) or 0)
               if record.get("state") == "waiting"]
    names = [_text(record, "name") or words.say("ping.another_session") for record in waiting]
    if len(waiting) == 1:
        waits = _text(waiting[0], "waits")
        parts.append(words.say("status.one_waits", name=names[0]) + (" " + waits if waits else ""))
    elif waiting:
        parts.append(words.say("status.more_wait", names=_names(_counted(names))))
    parts = [part for part in parts if part]
    return " ".join(parts) if parts else words.say("status.idle")
