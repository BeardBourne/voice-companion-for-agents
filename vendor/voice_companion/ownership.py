#!/usr/bin/env python3
"""Which session Voice Companion speaks for.

A front-end that reads in sessions (one conversation, one window) lets one of
them own the voice: the session the user last sent a message in. The front end
moves the voice there with `move` when the user sends one, silently, by the plan of record. While nobody owns it, after the Mac
started or when the owner ended, a session that starts may take it with
`is_owner`, as the window that goes on after /clear does; a session that only
has something to say asks with `claim=False` and takes nothing. Every other
session only pings, through the owner's voice. This keeps two sessions from
talking over each other. A reading a reader front end starts (`vc say`, the Quick
Action, the reader bridge) has a session of its own and is one-time: it neither
owns nor moves the voice, and sounds in its own controller (`vc-say`, see say.py
and sounding.py). Owning the voice is about whose replies are read. That no two
controllers sound at once, whatever they read, is another rule: see sounding.py.

Files, all in VC_HOME and all free of the text that is read:
  owner.json     the owning session, or a short hand-off note after /clear
  sessions.json  sessions seen recently: folder, title and last activity
"""
import fcntl
import os
import time

from voice_companion import state

OWNER = os.path.join(state.VC_HOME, "owner.json")
SESSIONS = os.path.join(state.VC_HOME, "sessions.json")
LOCK = os.path.join(state.VC_HOME, "owner.lock")
MAX_SESSIONS = 50
TOUCH_INTERVAL = 60.0
# After /clear or /resume the same window continues under a new session id.
# For a moment only that session may pick the voice up: the one that starts in
# the same folder and says it comes from a clear or a resume.
HANDOFF_SECONDS = 15.0
HANDOFF_REASONS = ("clear", "resume")
# Two readings of the start-up time of this Mac that differ by more than this
# are two different starts. The clock may be set a little in between.
BOOT_SLACK = 120.0


def idle_seconds():
    """How long an owner may stay silent before another session may claim.

    A session that crashed never says goodbye, so ownership cannot last
    forever. Zero means it never expires.
    """
    try:
        hours = float(os.environ.get("VC_OWNER_IDLE_HOURS") or 24)
    except ValueError:
        hours = 24.0
    return max(0.0, hours) * 3600.0


class _Locked:
    def __enter__(self):
        state.ensure_dirs()
        self.handle = open(LOCK, "a+", encoding="utf-8")
        try:
            os.chmod(LOCK, 0o600)
        except OSError:
            pass
        fcntl.flock(self.handle, fcntl.LOCK_EX)
        return self

    def __exit__(self, *_exc):
        try:
            fcntl.flock(self.handle, fcntl.LOCK_UN)
        finally:
            self.handle.close()
        return False


def _sessions():
    data = state.read_json(SESSIONS)
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def _save_sessions(data):
    if len(data) > MAX_SESSIONS:
        keep = sorted(data, key=lambda key: data[key].get("seen", 0))[-MAX_SESSIONS:]
        data = {key: data[key] for key in keep}
    state.write_json(SESSIONS, data)


def touch(session_id, cwd=None, title=None, source=None):
    """Remember that a session exists. Cheap enough to call on every event.

    `source` is how the session started ("startup", "clear", "resume", ...),
    known only when it starts.
    """
    key = state.session_key(session_id)
    now = time.time()
    data = _sessions()
    entry = data.get(key) or {}
    fresh = now - float(entry.get("seen") or 0) < TOUCH_INTERVAL
    if fresh and not source and (not cwd or entry.get("cwd") == cwd) and (not title or entry.get("title") == title):
        return
    with _Locked():
        data = _sessions()
        entry = data.get(key) or {}
        entry["seen"] = now
        if cwd:
            entry["cwd"] = cwd
        if title:
            entry["title"] = title
        if source:
            entry["source"] = str(source)
            entry["started"] = now
        data[key] = entry
        _save_sessions(data)


def last_seen(session_id):
    """When this session last made itself known, or None if it never did."""
    entry = _sessions().get(state.session_key(session_id))
    stamp = entry.get("seen") if entry else None
    return float(stamp) if stamp else None


def forget(session_id):
    key = state.session_key(session_id)
    with _Locked():
        data = _sessions()
        if data.pop(key, None) is not None:
            _save_sessions(data)


def boot_time():
    """When this Mac started, in seconds since 1970, or None if unknown."""
    try:
        return time.time() - time.clock_gettime(time.CLOCK_MONOTONIC)
    except (AttributeError, OSError):
        return None


def _restarted(record):
    """True when the Mac has restarted since the voice was claimed."""
    then, now = record.get("boot"), boot_time()
    try:
        return bool(then and now and abs(float(then) - now) > BOOT_SLACK)
    except (TypeError, ValueError):
        return False


def _claim(key, now):
    record = {"session": key, "since": now}
    boot = boot_time()
    if boot:
        record["boot"] = round(boot, 1)
    return record


def _continues(record, entry, cwd):
    """True when a session is the one a hand-off note was left for."""
    if not record.get("handoff_cwd") or record.get("handoff_cwd") != cwd:
        return False
    entry = entry or {}
    if entry.get("source") not in HANDOFF_REASONS:
        return False
    try:
        return float(entry.get("started") or 0) >= float(record.get("released") or 0) - HANDOFF_SECONDS
    except (TypeError, ValueError):
        return False


def _stale(record, sessions, now):
    owner = record.get("session")
    if not owner:
        return True
    if _restarted(record):
        # No session outlives a restart, and none says goodbye before one.
        return True
    limit = idle_seconds()
    if limit <= 0:
        return False
    seen = float((sessions.get(owner) or {}).get("seen") or record.get("since") or 0)
    return now - seen > limit


def owner():
    """The owning session's key, or None when the voice is free."""
    record = state.read_json(OWNER)
    if _stale(record, _sessions(), time.time()):
        return None
    return record.get("session")


def is_owner(session_id, cwd=None, claim=True):
    """True when this session owns the voice; claim it when it is free."""
    key = state.session_key(session_id)
    record = state.read_json(OWNER)
    now = time.time()
    if record.get("session") == key:
        if claim and _restarted(record):
            # The owner is back after a restart of the Mac: it keeps the voice,
            # under a fresh stamp, so nobody takes it for a session that is gone.
            with _Locked():
                record = state.read_json(OWNER)
                if record.get("session") == key and _restarted(record):
                    state.write_json(OWNER, dict(record, **_claim(key, record.get("since") or now)))
        return True
    known = _sessions()
    if not _stale(record, known, now):
        return False
    if not claim:
        return False
    with _Locked():
        record = state.read_json(OWNER)
        if record.get("session") == key:
            return True
        known = _sessions()
        if not _stale(record, known, now):
            return False
        if (
            not record.get("session")
            and float(record.get("handoff_until") or 0) > now
            and not _continues(record, known.get(key), cwd)
        ):
            return False  # the voice is on its way to the session that continues
        state.write_json(OWNER, _claim(key, now))
        state.log("OWNER claim session=%s" % key)
        return True


def release(session_id, reason=None, cwd=None):
    """Give the voice up when the owning session ends. Return True if it did."""
    key = state.session_key(session_id)
    with _Locked():
        record = state.read_json(OWNER)
        if record.get("session") != key:
            return False
        note = {"session": None, "released": time.time()}
        if reason in HANDOFF_REASONS and cwd:
            note["handoff_cwd"] = cwd
            note["handoff_until"] = time.time() + HANDOFF_SECONDS
        state.write_json(OWNER, note)
        state.log("OWNER release session=%s reason=%s" % (key, reason or "-"))
        return True


def move(session_id):
    """Hand the voice to a session. Return the previous owner's key, if any."""
    key = state.session_key(session_id)
    with _Locked():
        record = state.read_json(OWNER)
        previous = record.get("session")
        if previous == key:
            return previous
        state.write_json(OWNER, _claim(key, time.time()))
        state.log("OWNER move from=%s to=%s" % (previous or "-", key))
        return previous


def sessions():
    """Known sessions, most recently active first."""
    current = owner()
    rows = []
    for key, entry in _sessions().items():
        rows.append(
            {
                "session": key,
                "cwd": entry.get("cwd") or "",
                "title": entry.get("title") or "",
                "seen": float(entry.get("seen") or 0),
                "owner": key == current,
            }
        )
    rows.sort(key=lambda row: row["seen"], reverse=True)
    return rows

