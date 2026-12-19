#!/usr/bin/env python3
"""The session rule in Claude Code: the voice follows the user, and every other session pings.

One session owns the voice: the one the user last acted in ():
a message, an answer to what waited for them, or `vc stay` (see come_here). The user's own
message moves the voice there at once and silently: the
session is marked current, so the media keys follow, and what the session it left was
reading stops. Messages that Claude Code or another agent sends (task notices, scripted
runs, hand-backs) never move it.

A session that does not own the voice says one line through the owner's voice when its turn
ends, a ping, and the line of anything that waits for the user there. It never takes the voice
for that: only what the user does moves it. This module finds the session's name, delivers
those lines to the owner's controller, and keeps the session's record for the line Next says
when nothing is newer (the engine's standing.py): its name, whether it works, waits or is done,
since when, its last step and what waits, which helper asks when a helper's call waits, and
`ended` when what waits is the question its turn ended on, which blocks nothing (the plugin's own
fields: the engine passes over them). Confirm reads the records too, to know whether another session
asked the user something after this one did (asked_elsewhere).

A record holds no reply. Only the name, the words of a step and the line of a prompt.
"""
import hashlib
import json
import os
import re
import time

from voice_companion import ownership
from voice_companion import platforms
from voice_companion import standing
from voice_companion import state as vc_state
from vc_agents import pings
from vc_agents.claude_code import context

# Prompts that Claude Code or another agent sends start with markup of their own: a tag
# ("<task-notification>", "<teammate-message ...>"), or one of these openings, as Claude Code 2.1.331
# and the desktop app write them: a notice in brackets, a timer or a wake-up Claude set, the message of
# another session, a peer, the coordinator, a channel or a plugin ("A message arrived from web-app:" and
# the message's own tag on the next line), activity in a conversation the session is bound to, and the
# record of a voice call. The desktop app opens a session it starts or hands a task to with "Background
# (from the session that started this one):", "Task (...)" or the hand-off's own words, and a run of a
# scheduled task with its tag and notice; a /loop that runs by itself sends its tick, or its sentinel.
# They are not the user moving on.
NOTICES = ("[SYSTEM NOTIFICATION", "[Timer set by Claude", "[Usage limit reached", "[Earlier usage-limit",
           "Wake-up after the ", "Another Claude session sent a message:",
           "Another Claude session sent a message while you were working:",
           "A peer session sent a message while you were working:",
           "The coordinator sent a message while you were working:",
           "Activity was observed in the bound conversation", "Activity in the bound conversation",
           "[TALK FROM A VOICE CALL - NOT USER INPUT]",
           "Background (from the session that started this one):", "Task (from the session that started this one):",
           "Continue the task you were in the middle of in this conversation - it was handed to you",
           "This is an automated run of a scheduled task.",
           "# Autonomous loop check", "# Autonomous loop tick", "# /loop tick", "<<autonomous-loop", "<<loop.md")
# A timer or a wake-up Claude set, in any words: "[Hourly timer set by Claude for the night ...]".
_TIMER = re.compile(r"^\[[^\]\n]{0,80}\bset by Claude\b")
_ARRIVED = re.compile(r"A message arrived from [^\n]{1,200}\n[ \t]*<")
_TAG = re.compile(r"<([A-Za-z][\w:.-]*)(?=[\s>/])")
# Which leading tag is a program's. Claude Code, the desktop app and the agents name theirs with a "-"
# or a "_" ("<task-notification>", "<mcp-polling-update ...>", "<subagent_hand_back>"), and a tag they
# add later will be named so too; the few of one word are listed. Two tags of that kind hold the user's
# own words: pasted text, and a shell command typed in the prompt. A message that starts with any other
# tag is the user's: "<div> is misaligned" is a question about a page. The cost: a message that starts
# with a component of the user's own named with a "-" ("<my-button> does not render") moves nothing.
AUTOMATED_TAGS = ("tick", "event", "channel", "wake", "relay")
USER_TAGS = ("pasted_content", "bash-input")
# A prompt set to fire later comes back as plain text, with no mark and no `source` (Claude Code 2.1.331
# sends none): a /loop, a timer, a wake-up. The call of the tool that sets it carries the prompt, and so
# does the end of every turn, which lists what will wake the session (Stop's `session_crons`): its digest
# is kept, never its words, and the prompt is known when it fires. A timer and a wake-up fire in the
# session that set them, so they count there and nowhere else, and they go when that session ends or
# when the end of a turn no longer lists them: the words of a /loop that stopped are the user's again. A
# timer counts for at most TIMER_FOR, the life of Claude Code's own recurring jobs; one saved with the
# project (`durable`) fires in a later session of that folder, so it counts in the folder. A wake-up
# fires once, when its delay is over, or a little later when the session was busy: it counts only then,
# so the user who types the same /loop again is still heard. A session the desktop app starts on the
# agent's brief opens with that brief, at once or when the user starts it from its card: as a fork, with
# no mark (start_session's `prompt`); it counts once, in whichever session opens with it. What fires once
# counts for FIRED_FOR more, for the other hooks of its turn. The desktop app's own scheduled tasks are
# known by their tag and notice.
SCHEDULING_TOOLS = ("CronCreate", "ScheduleWakeup", "mcp__ccd_session__start_session")
SCHEDULED = os.path.join(vc_state.VC_HOME, "scheduled.json")
SCHEDULED_LOCK = os.path.join(vc_state.VC_HOME, "scheduled.lock")
# The language of each session's texts, so that the words said with them are said in it
# (see use_language). Small on purpose: the latest session id wins, and the file forgets.
LANGUAGES = os.path.join(vc_state.VC_HOME, "session-languages.json")
MAX_LANGUAGES = 50
TIMER_FOR = 30 * 24 * 3600.0
# How many of a session's latest replies the keys go through once the voice comes to it (see relist).
REPLAY_REPLIES = 10
# The session `vc stay` pinned the voice to (see pinned).
PINNED = os.path.join(vc_state.VC_HOME, "pinned.json")
START_FOR = 8 * 24 * 3600.0
WAKE_EARLY = 120.0
WAKE_LATE = 2 * 3600.0
FIRED_FOR = 120.0
MAX_SCHEDULED = 200
# A prompt Stop lists cut short ("... [+120 chars]"), whose digest cannot be told.
_CLIPPED = re.compile(r"… \[\+\d+ chars\]$")
# What Claude Code, an editor or the desktop app may put before the user's words: a reminder, the file
# open in the editor and its selection, a terminal's selection, the element picked in a preview or a
# simulator, an attached issue, files or a Slack thread, and the like. Passed over before a prompt is
# looked at; alone, it is no message.
_CONTEXT = re.compile(r"\s*<(system-reminder|ide_opened_file|ide_selection|ide_diagnostics|terminal|terminal-selection"
                      r"|launch-selected-element|mobile-simulator-selected-element|preview-annotation-context"
                      r"|uploaded_files|connected_office_files|github_issue|slack_context|sync_sources|browser"
                      r"|browser_instruction|cu_window_hints|widget_context_hint)(?=[\s>/])[^>]*>.*?</\1>\s*", re.S)
# The origin of a prompt, where Claude Code gives one (not yet always): these are not the user.
AUTOMATED_SOURCES = ("system", "loop_wakeup", "schedule_wakeup", "poll_event")
# Any prompt that starts with `/vc`, on one line or more, whatever follows. Which prompts are typed commands to
# Voice Companion, and so move nothing, is commands.py's to say: own_message asks it, as the start hook does.
COMMAND = re.compile(r"^/(?:voice-companion:)?vc(?:[ \t]+.*)?$", re.S | re.I)
# How much of the end of a transcript is searched for the session's title. Claude Code writes the
# title again and again while a session runs; a session that has none has its folder's name. A name
# somebody gave (custom-title, agent-name) wins over the title Claude Code makes up itself (ai-title),
# as in Claude Code's own list of sessions; terminal and VS Code sessions often have only the latter.
TITLE_SCAN = 4 * 1024 * 1024
_CHUNK = 256 * 1024
_TITLE_FIELDS = {"custom-title": "customTitle", "agent-name": "agentName", "ai-title": "aiTitle"}
_TITLE_MARKS = tuple(('"%s"' % kind).encode("ascii") for kind in _TITLE_FIELDS)
# A record that says the session works is written again at most this often when a call ends or a
# helper goes on, so that it never looks quiet while the session works (see note_tool_done).
FRESH = 60.0


# --- the user's own message moves the voice ----------------------------------------------------

def typed(prompt):
    """The words of a prompt past what Claude Code or an editor put before them ("" when that is all)."""
    text = prompt if isinstance(prompt, str) else ""
    while True:
        found = _CONTEXT.match(text)
        if not found:
            return text.strip()
        text = text[found.end():]


def automated(prompt, session_id=None, cwd=None):
    """True for a prompt nobody typed: empty, starting with the markup of Claude Code or another agent,
    or a prompt a scheduling tool set, firing now in this session (`session_id`, in the folder `cwd`)."""
    text = typed(prompt)
    if not text:
        return True
    if text.startswith(NOTICES) or _TIMER.match(text) or _ARRIVED.match(text):
        return True
    found = _TAG.match(text)
    tag = found.group(1).lower() if found else ""
    if tag and tag not in USER_TAGS and (tag in AUTOMATED_TAGS or "-" in tag or "_" in tag):
        return True
    return scheduled(text, session_id, cwd)


def _prompt_digest(prompt):
    """A digest of a prompt's words, past what comes before them and however they are spaced; None for none."""
    said = " ".join(typed(prompt).split())
    return hashlib.sha1(said.encode("utf-8", "replace")).hexdigest()[:20] if said else None


def _number(value):
    """A number of a record, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    return value


def _scope(session_id=None, cwd=None):
    """(the session's key, its folder), each None when not known: where a kept prompt counts."""
    key = vc_state.session_key(session_id) if session_id else None
    folder = os.path.normpath(os.path.expanduser(cwd)) if isinstance(cwd, str) and cwd.strip() else None
    return key, folder


def _entries(found):
    """The prompts kept in scheduled.json, those that are well formed: {"digest", "session", "folder",
    "at" (kept then), "from" and "until" (when it counts), "once", "fired" (when one that fires once did)}."""
    kept = found.get("kept") if isinstance(found.get("kept"), list) else []
    return [entry for entry in kept if isinstance(entry, dict) and isinstance(entry.get("digest"), str)
            and _number(entry.get("from")) is not None and _number(entry.get("until")) is not None]


def _live(entry, now):
    """True while a kept prompt may still fire: before its end, and, once it fired, for FIRED_FOR at most."""
    fired = _number(entry.get("fired"))
    return now < entry["until"] and (fired is None or now - fired < FIRED_FOR)


def _counts(entry, digest, key, folder, now):
    """True when a kept prompt is this one (`digest`), firing now, in this session and folder."""
    return (entry["digest"] == digest and entry["from"] <= now and _live(entry, now)
            and entry.get("session") in (None, key) and entry.get("folder") in (None, folder))


def _change_scheduled(change, now):
    """Apply `change` to the list of kept prompts that still live, under the lock, and write it if it changed."""
    vc_state.ensure_dirs()
    with open(SCHEDULED_LOCK, "a+", encoding="utf-8") as lock:
        platforms.lock(lock)
        before = _entries(vc_state.read_json(SCHEDULED))
        entries = [dict(entry) for entry in before if _live(entry, now)]
        change(entries)
        entries = sorted(entries, key=lambda entry: _number(entry.get("at")) or 0)[-MAX_SCHEDULED:]
        if entries != before:
            vc_state.write_json(SCHEDULED, {"kept": entries})


def _wake_delay(value):
    """A wake-up's delay in seconds, held to the range Claude Code holds it to; a number as text is one ("300")."""
    try:
        delay = float(value) if not isinstance(value, bool) else 60.0
    except (TypeError, ValueError):
        delay = 60.0
    return min(max(delay if delay == delay else 60.0, 60.0), 3600.0)


def note_scheduled(tool_name, tool_input, session_id=None, cwd=None):
    """A scheduling tool of the session's main agent is about to set a prompt to fire later (see
    SCHEDULING_TOOLS): keep its digest, for the session or the folder where it will fire."""
    if tool_name not in SCHEDULING_TOOLS or not isinstance(tool_input, dict):
        return
    digest = _prompt_digest(tool_input.get("prompt") if isinstance(tool_input.get("prompt"), str) else "")
    if not digest:
        return
    now = time.time()
    key, folder = _scope(session_id, cwd)
    entry = {"digest": digest, "session": key, "folder": None, "at": now, "from": now, "until": now + TIMER_FOR,
             "once": tool_input.get("recurring") in (False, "false")}
    if tool_name == "CronCreate" and tool_input.get("durable") in (True, "true"):
        entry.update(session=None, folder=folder)  # saved with the project: it fires in a later session there
    elif tool_name == "ScheduleWakeup":
        due = now + _wake_delay(tool_input.get("delaySeconds"))
        entry.update({"from": due - WAKE_EARLY, "until": due + WAKE_LATE, "once": True})
    elif tool_name == "mcp__ccd_session__start_session":
        entry.update({"session": None, "until": now + START_FOR, "once": True})

    def keep(entries):
        entries[:] = [old for old in entries if not (old["digest"] == digest and old.get("session") == entry["session"]
                                                     and old.get("folder") == entry["folder"])]
        entries.append(entry)
    try:
        _change_scheduled(keep, now)
    except (OSError, ValueError):
        pass  # a state folder that cannot be written: the prompt moves the voice when it fires


def note_crons(session_id, crons):
    """The end of a turn lists what will wake the session later (Stop's `session_crons`): keep what it lists,
    and forget the session's timers and wake-ups it no longer lists.

    A /loop that was stopped, a timer that ran out and a wake-up that fired are gone from the list,
    so their words are the user's again. A recurring one the list holds and nothing kept, as one a
    helper set, is kept from now. A list with a prompt cut short cannot tell which is gone: then
    nothing is forgotten. Without a list (an older Claude Code) everything stays as it was.
    """
    if not isinstance(crons, list) or (not crons and not os.path.exists(SCHEDULED)):
        return
    key, _folder = _scope(session_id)
    listed, recurring, clipped = set(), set(), False
    for cron in crons:
        prompt = cron.get("prompt") if isinstance(cron, dict) else None
        if not isinstance(prompt, str):
            continue
        if _CLIPPED.search(prompt.rstrip()):
            clipped = True
            continue
        digest = _prompt_digest(prompt)
        if digest:
            listed.add(digest)
            if cron.get("recurring") is not False:
                recurring.add(digest)
    now = time.time()

    def sync(entries):
        if not clipped:
            entries[:] = [entry for entry in entries if entry.get("session") != key or entry["digest"] in listed]
        known = {entry["digest"] for entry in entries if entry.get("session") == key}
        for digest in sorted(recurring - known):
            entries.append({"digest": digest, "session": key, "folder": None, "at": now, "from": now,
                            "until": now + TIMER_FOR, "once": False})
    try:
        _change_scheduled(sync, now)
    except (OSError, ValueError):
        pass


def forget_scheduled(session_id):
    """The session ended: the timers and wake-ups it set end with it. What was saved with the project stays."""
    if not os.path.exists(SCHEDULED):
        return
    key, _folder = _scope(session_id)

    def end(entries):
        entries[:] = [entry for entry in entries if entry.get("session") != key]
    try:
        _change_scheduled(end, time.time())
    except (OSError, ValueError):
        pass


def scheduled(prompt, session_id=None, cwd=None):
    """True for a prompt that a scheduling tool set, firing now in this session and folder (see SCHEDULING_TOOLS).

    One that fires once counts from now on for FIRED_FOR only: every hook of its turn asks.
    """
    digest = _prompt_digest(prompt)
    if not digest:
        return False
    now = time.time()
    key, folder = _scope(session_id, cwd)
    found = [entry for entry in _entries(vc_state.read_json(SCHEDULED)) if _counts(entry, digest, key, folder, now)]
    if not found:
        return False
    def unfired(entry):
        return entry.get("once") and _number(entry.get("fired")) is None

    if any(unfired(entry) for entry in found):
        def fire(entries):
            for entry in entries:
                if unfired(entry) and _counts(entry, digest, key, folder, now):
                    entry["fired"] = now
        try:
            _change_scheduled(fire, now)
        except (OSError, ValueError):
            pass
    return True


def own_message(data):
    """True when a UserPromptSubmit is the user's own message, which moves the voice.

    Not a task notice, a message of another agent, a session the desktop app started, a prompt
    a scheduling tool set or a wake-up (their markup, what was kept of them, or the origin Claude
    Code gives), not a typed `/vc` line, and never a scripted run. A Stop hook that makes the
    turn go on sends no prompt at all.
    """
    if data.get("hook_event_name") != "UserPromptSubmit" or data.get("agent_id"):
        return False
    prompt = data.get("prompt") if isinstance(data.get("prompt"), str) else ""
    from vc_agents.claude_code import commands
    if (automated(prompt, data.get("session_id") or "unknown", data.get("cwd"))
            or commands.words(typed(prompt)) is not None):
        return False  # the same reading of a typed command as the start hook's, which runs it
    source = data.get("source")
    if isinstance(source, str) and source.strip().lower() in AUTOMATED_SOURCES:
        return False
    return context.attended()  # a scripted run never moves the voice


def follow(session_id, config):
    """Move the voice to this session, silently. Return the key of the session that had it, or None.

    The session is marked current at once, so that the media keys act on it, and whatever the
    voice was reading stops, in the session that had it and in the one the keys followed: it
    never carries over. The prompt lines of other sessions are not lost while one of them still
    waits for the user in its turn, since that agent is blocked (decision 21): the controllers
    the voice left hand them over (the engine's `interrupt` with `hand_over`), whole, and this
    session's controller says them at once. So one voice speaks, and the keys stay here. When
    the media keys are held by our helper, this session's controller is started, so that the
    keys reach it before its first reading. The helper is one for every session, and stays.
    """
    key = vc_state.session_key(session_id)
    current = vc_state.current_session()
    try:
        previous = ownership.move(session_id)
    except OSError:
        return None  # a state folder that cannot be written: the voice stays where it was
    try:
        vc_state.set_current(session_id)
    except OSError:
        pass  # the keys stay where they were, but the voice moved: what it was reading still stops
    if vc_state.is_disabled():
        return previous
    from voice_companion import client
    from vc_agents import kinds
    fields, handed = None, []
    for other in sorted({previous, current} - {key, None}):
        try:
            if not client.is_available(other):
                continue
            if fields is None:
                fields = {"keep": [kinds.PROMPT], "hand_over": True} if waiting_elsewhere(session_id) else {}
            answer = client.command(other, "interrupt", **fields)
        except (OSError, ValueError):
            continue
        found = answer.get("handed") if isinstance(answer, dict) else None
        handed += [line for line in found if isinstance(line, dict)] if isinstance(found, list) else []
    for line in handed:
        _take_over(session_id, line, config)
    if vc_state.media_helper_pid():
        from voice_companion import voices
        client.start(session_id, config.get("voice") or voices.AUTO,
                     vc_state.speech_rate(config))
    return previous


def _take_over(session_id, line, config):
    """Say a line that a controller the voice left handed over (see follow), in this session's controller.

    It keeps its id, its voice and its speed: one line is one reading, wherever it is said. It
    keeps the session it speaks for too, so that the line of another session is still read in
    the voice of other sessions there, and a line of this session no longer is. Never fails.
    """
    text, reading_id = line.get("text"), line.get("reading_id")
    if not isinstance(text, str) or not text.strip() or not isinstance(reading_id, str) or not reading_id:
        return
    from voice_companion import client
    from voice_companion import voices
    from vc_agents import kinds
    sender = line.get("sender")
    try:
        client.enqueue(session_id, text, reading_id, line.get("voice") or config.get("voice") or voices.AUTO,
                       line.get("rate") or vc_state.speech_rate(config),
                       kind=line.get("kind") or kinds.PROMPT, language=line.get("language") or "en",
                       reply=line.get("reply"), sender=sender if isinstance(sender, str) and sender else None)
    except Exception:
        pass  # the line is lost, as every hushed line was before: the session's record still says what waits


def voice_for(session_id):
    """The session whose controller says this session's pings and the lines of what waits in it.

    The owner's: every line goes through one voice, so nothing talks over anything else. While
    nobody owns the voice (its session ended, or the Mac started again and nobody has typed
    yet), the controller the media keys follow says them when it answers, else this session's
    own. The voice is not taken for that: only what the user does moves it.
    """
    holder = ownership.owner()
    if holder:
        return holder
    key = vc_state.session_key(session_id)
    current = vc_state.current_session()
    if current and current != key:
        from voice_companion import client
        try:
            if client.is_available(current):
                return current
        except (OSError, ValueError):
            pass
    return key


# --- names -----------------------------------------------------------------------------------

def _title_of(line):
    """(the kind of a title record, its title), or ("", "") for a line that holds none."""
    try:
        record = json.loads(line.decode("utf-8", "replace"))
    except ValueError:
        return "", ""
    if not isinstance(record, dict) or record.get("type") not in _TITLE_FIELDS:
        return "", ""
    found = record.get(_TITLE_FIELDS[record["type"]])
    return (record["type"], found.strip()) if isinstance(found, str) and found.strip() else ("", "")


def transcript_titles(path, limit=TITLE_SCAN):
    """The session's last titles in its transcript: (the name somebody gave, the title Claude Code made
    since), each "" when there is none. The first is the last custom-title or agent-name record, the
    second the last ai-title record after it, or anywhere when nobody named the session.

    Only the last `limit` bytes are searched, from the end, and no further than the name. A rename
    shows there at once.
    """
    try:
        handle = open(path, "rb")
    except (OSError, TypeError, ValueError):
        return "", ""
    with handle:
        try:
            end = handle.seek(0, os.SEEK_END)
        except OSError:
            return "", ""
        floor, partial, made = max(0, end - limit), b"", ""
        while end > floor:
            start = max(floor, end - _CHUNK)
            handle.seek(start)
            pieces = (handle.read(end - start) + partial).split(b"\n")
            partial = pieces.pop(0) if start > 0 else b""  # it may be cut: it ends the next chunk
            for line in reversed(pieces):
                if any(mark in line for mark in _TITLE_MARKS):
                    kind, title = _title_of(line)
                    if kind == "ai-title":
                        made = made or title  # a name somebody gave, further back, still wins
                    elif title:
                        return title, made
            end = start
    return "", made


def transcript_title(path, limit=TITLE_SCAN):
    """The session's last title in its transcript, or "": the name somebody gave, else the one Claude Code made."""
    named, made = transcript_titles(path, limit)
    return named or made


def name(session_id, cwd=None, transcript_path=None, title=None):
    """What a session is called when a ping names it, and in its record: its name (see _name), then where it runs
    when its record knows (places.py, note_place): "Fix login bug in VS Code"."""
    from vc_agents import places
    return places.named(_name(session_id, cwd, transcript_path, title), place(session_id))


def place(session_id):
    """Where the session runs, as its record keeps it: "the terminal", "VS Code"; "" when it is not known."""
    found = standing.read(session_id).get("place")
    return found if isinstance(found, str) else ""


def note_place(session_id, refresh=False):
    """Find where the session runs and keep it in its record, once a session, or again with `refresh` (a session
    that starts or comes back). A hook that no agent ran finds nothing and keeps nothing (places.find). Never fails.
    """
    try:
        if not refresh and "place" in standing.read(session_id):
            return
        from vc_agents import places
        found = places.find()
        if found is not None:
            standing.update(session_id, place=found)
    except Exception:
        pass


def _name(session_id, cwd=None, transcript_path=None, title=None):
    """What a session is called, before where it runs.

    The name somebody gave it last, as its transcript holds it (a rename shows there at once,
    while the title Claude Code hands the hook can be the one from before); else that title
    (`title`, its session_title); else the title Claude Code made for it in its transcript, or
    the title the registry of sessions kept; or else its folder's name read as words: "voice
    companion engine". The home folder's name is the login name, which would sound like a person
    replying, so it is "home folder". With none of these, "Another session".
    """
    named, made = transcript_titles(transcript_path) if transcript_path else ("", "")
    found = named or (title or "").strip() or made
    row = None
    if not found or not cwd:
        row = next((row for row in ownership.sessions() if row["session"] == vc_state.session_key(session_id)), None)
        found = found or (row or {}).get("title") or ""
        cwd = cwd or (row or {}).get("cwd")
    from voice_companion import words
    home = os.path.normpath(os.path.expanduser("~"))
    if not found and isinstance(cwd, str) and cwd and os.path.normpath(os.path.expanduser(cwd)) == home:
        return words.say("ping.home_folder")
    said = pings.short_name(found) if found else pings.folder_words(cwd)
    if said:
        return said
    return words.say("ping.another_session")


# --- the record of where a session stands --------------------------------------------------------

def step_words(tool_name, tool_input):
    """The words of a step for the record, or "" when the call says nothing new of the work.

    The line of the step the call starts (steps.starts), as the rung of steps says it: the
    agent's own description of a shell command in the "-ing" form, or the kind of work the tool
    does. A step of a task list needs the list before the call, which step_hook.py keeps: it
    writes that step itself (note_step).
    """
    from vc_agents import steps
    from voice_companion import words
    found = steps.starts(tool_name, tool_input)
    return words.say(found[0], **found[1]) if found else ""


def waits_in_turn(record):
    """True when a record says that something of a running turn waits for the user.

    A permission or a form (note_waiting), a question or a plan (note_tool): the agent is
    blocked until the user answers, and the line that says so was said. A question that a turn
    ended on is no such wait: the record says "waiting" with its line, but marked `ended`
    (note_stop), and the session rests until the user's next message.
    """
    return (isinstance(record, dict) and record.get("state") == "waiting" and bool(record.get("waits"))
            and not record.get("ended"))


def waiting(session_id):
    """True when something of the session's running turn waits for the user (see waits_in_turn). Never fails."""
    try:
        return waits_in_turn(standing.read(session_id))
    except Exception:
        return False


def waiting_elsewhere(session_id):
    """True when something of the running turn of another session than this one waits for the user. Never fails.

    The hush of a new message keeps the prompt lines of other sessions only then: a line whose
    wait the user has answered meanwhile, in its own window, is stale and is dropped.
    """
    key = vc_state.session_key(session_id)
    try:
        found = standing.records()
    except Exception:
        return False
    return any(waits_in_turn(record) for other, record in found.items() if other != key)


def asked_elsewhere(session_id, since):
    """True when another session than this one has asked the user something since `since` (a time): its record
    says that something waits for the user there, the question its turn ended on, a permission or a form, and it
    was written later. Never fails.

    Confirm asks it before it takes a plain yes or no as the answer to the question this
    session's last turn ended on: the user may have heard the other one last, as a ping, and be
    answering that. A record of a session the user has answered since says it works, or is done.
    """
    key = vc_state.session_key(session_id)
    try:
        found = standing.records()
    except Exception:
        return False
    return any(other != key and record.get("state") == "waiting" and (_number(record.get("at")) or 0) > since
               for other, record in found.items())


# The front end that keeps these records, said in each: the Reader's menu shows where a session
# comes from, and future front ends write their own name here.
AGENT = "Claude Code"


def note_start(session_id, cwd, title, source, transcript_path=None):
    """A session starts: its name, and nothing is going on in it yet. A compaction is no new start."""
    fields = {"name": name(session_id, cwd, transcript_path, title=title), "agent": AGENT}
    if source != "compact":
        fields.update(state=None, since=None, step=None, waits=None, helper=None, ended=None)
    standing.update(session_id, **fields)


def note_prompt(session_id, cwd, title, own, transcript_path=None):
    """A prompt starts a turn: the session works. The user's own message starts the clock."""
    fields = {"state": "working", "step": None, "waits": None, "helper": None, "ended": None, "agent": AGENT}
    record = standing.read(session_id)
    if own or record.get("state") != "working" or not record.get("since"):
        fields["since"] = time.time()
    if own or title or not record.get("name"):
        fields["name"] = name(session_id, cwd, transcript_path, title=title)
    standing.update(session_id, **fields)


def note_tool(session_id, cwd, tool_name, tool_input, waits=None, transcript_path=None):
    """A tool call of the main agent: the session works, with this step; or, for a question or a plan, it waits.
    The turn runs."""
    record = standing.read(session_id)
    fields = {"helper": None, "ended": None, "agent": AGENT}
    if not record.get("name"):
        fields["name"] = name(session_id, cwd, transcript_path)
    if waits:
        fields.update(state="waiting", waits=waits)
    else:
        fields.update(state="working", waits=None)
        if record.get("state") not in ("working", "waiting") or not record.get("since"):
            fields["since"] = time.time()
        step = step_words(tool_name, tool_input)
        if step:
            fields["step"] = step
    standing.update(session_id, **fields)


def note_step(session_id, step):
    """A step of a task list started (step_hook.py follows the lists): it is the record's last step."""
    if step:
        standing.update(session_id, step=step)


def note_waiting(session_id, cwd, waits, helper=None, transcript_path=None, asker_known=True):
    """Something waits for the user: a permission or a form; `helper` is the agent_id of a helper that asks.

    A notification does not say who asks (`asker_known` False). It comes after the request that a
    hook noted already, with the voice on or off: a wait the record holds stays the wait of
    whoever asked, so that a helper's own next call still ends it.

    Asked after the turn ended, by a helper that runs on, it blocks that helper all the same: the
    record is no longer marked `ended`.
    """
    record = standing.read(session_id)
    if not asker_known and not helper and record.get("state") == "waiting":
        helper = record.get("helper") if isinstance(record.get("helper"), str) else None
    fields = {"state": "waiting", "waits": waits, "helper": helper or None, "ended": None, "agent": AGENT}
    if not record.get("name"):
        fields["name"] = name(session_id, cwd, transcript_path)
    standing.update(session_id, **fields)


def note_tool_done(session_id, helper=None):
    """A tool call ended (PostToolUse): what waited for the user in the turn was answered, so it works again.
    Return True when something waited and was answered: the user acted in this session.

    A permission that was given, a question that was answered: the record said "waiting" until
    now. A call of the main agent answers any wait. A helper's (`helper`, its agent_id: its call
    ended, it went on to its next call, or it stopped) answers only what that helper asked: a
    question of the main agent stays while a helper works beside it. A record that says the
    session works is written again now and then (FRESH): Next says of a session that sent no
    news for a while that it sent none (standing.QUIET), and a helper at work, or a long call
    that ended, is news. A record that says anything else is left as it is.
    """
    record = standing.read(session_id)
    if record.get("state") == "waiting" and (not helper or record.get("helper") == helper):
        standing.update(session_id, state="working", waits=None, helper=None)
        return True
    if record.get("state") == "working":
        at = record.get("at")
        if not isinstance(at, (int, float)) or isinstance(at, bool) or time.time() - at > FRESH:
            standing.update(session_id)


def note_stop(session_id, said_name, waits=None):
    """The turn ended: done, or waiting when it ended on a question for the user (`waits`, its line).

    The record is marked `ended`: a question the turn ended on blocks nothing, so a dialog that
    opens while the session rests is a wait of its own (see waits_in_turn).
    """
    standing.update(session_id, name=said_name, state="waiting" if waits else "done", waits=waits or None, step=None,
                    helper=None, ended=True)


def note_language(session_id, language):
    """Remember the language of a text the session read, for the words said with it."""
    session_id, language = str(session_id or ""), str(language or "")
    if not session_id or not language:
        return
    try:
        with open(LANGUAGES, encoding="utf-8") as handle:
            kept = json.load(handle)
        if not isinstance(kept, dict):
            kept = {}
    except (OSError, ValueError):
        kept = {}
    kept.pop(session_id, None)
    kept[session_id] = language
    while len(kept) > MAX_LANGUAGES:
        del kept[next(iter(kept))]
    try:
        os.makedirs(os.path.dirname(LANGUAGES), exist_ok=True)
        with open(LANGUAGES, "w", encoding="utf-8") as handle:
            json.dump(kept, handle)
    except OSError:
        pass


def session_language(session_id):
    """The language the session last read, English until it read another."""
    try:
        with open(LANGUAGES, encoding="utf-8") as handle:
            kept = json.load(handle)
        language = kept.get(str(session_id or "")) if isinstance(kept, dict) else None
        return language if isinstance(language, str) and language else "en"
    except (OSError, ValueError):
        return "en"


def use_language(session_id):
    """Make the word list of this process speak the session's language (each hook is a process)."""
    from voice_companion import words
    words.LANGUAGE = session_language(session_id)
    return words.LANGUAGE


def forget(session_id):
    """The session ended: its record goes, and so do the timers and wake-ups it set (see note_scheduled)."""
    standing.forget(session_id)
    forget_scheduled(session_id)


# --- lines for the owner's voice ---------------------------------------------------------------

def come_here(session_id, transcript_path, config, pin=False):
    """Move the voice to this session, where the user just acted, and make its list its own replies.

    The user's own message moves it, and so does an answer to what waited for them here (a
    permission, a question, a plan): Claude Code tells a plugin nothing of which session is in
    front, so what the user does is the sign. While `vc stay` holds the voice in another session
    (see pinned), nothing moves it but `vc stay` itself, `pin`. Return True when the voice moved.
    """
    key = vc_state.session_key(session_id)
    held = pinned()
    if held and held != key and not pin:
        return False
    moved = follow(session_id, config) != key
    if pin:
        vc_state.write_json(PINNED, {"session": key})
    path = transcript_path or _transcript_of(session_id)
    if moved and path and not vc_state.is_disabled():
        relist(session_id, path, config)
    return moved


def pinned():
    """The session `vc stay` pinned the voice to, or None. `vc follow` ends the pin.

    A pin holds only while its session has the voice: one that ended, or a window cleared with
    /clear, which goes on as a new session, leaves nothing that would keep the voice from the user.
    """
    key = vc_state.read_json(PINNED).get("session")
    return key if key and key == ownership.owner() else None


def unpin():
    """End the pin of `vc stay`. Return True when there was one."""
    held = pinned()
    try:
        os.unlink(PINNED)
    except OSError:
        pass
    return held is not None


def _transcript_of(session_id):
    """Where Claude Code keeps this session's transcript, or None: projects/<folder>/<session>.jsonl."""
    import glob
    home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    found = glob.glob(os.path.join(home, "projects", "*", glob.escape(str(session_id)) + ".jsonl"))
    return found[0] if found else None


def relist(session_id, transcript_path, config):
    """Make this session's list its own latest replies, read from its transcript, in a process of its own.

    The voice came here, so the keys should go through this session's replies, including those it
    finished while another session had the voice, which were only pinged there (the engine's
    `list`). The user's message does not wait for it.
    """
    from vc_agents.claude_code import reply_hook
    if platforms.IS_WINDOWS:
        try:
            reply_hook.call_in_background(_relist_now, (session_id, transcript_path, config),
                                          module="vc_agents.claude_code.sessions")
            return
        except OSError:
            _relist_now(session_id, transcript_path, config)  # no detached worker could start: do it here
            return
    try:
        in_worker = reply_hook.detach()
    except OSError:
        return
    if not in_worker:
        os.wait()
        return
    try:
        _relist_now(session_id, transcript_path, config)
    finally:
        os._exit(0)


def _relist_now(session_id, transcript_path, config):
    """The work of relist, in the process that makes the list (the worker, or the one hook that could not split)."""
    from vc_agents.claude_code import reply_hook
    try:
        from voice_companion import client
        from voice_companion import voices
        from vc_agents.claude_code import transcript
        readings = []
        for key, text in transcript.final_replies(transcript_path, REPLAY_REPLIES):
            made = reply_hook._final_reading(text, None, config)
            if made is None:
                continue
            digest = hashlib.sha1("\0".join((str(session_id), str(key))).encode("utf-8", "replace")).hexdigest()
            reading = {"reading_id": "list-" + digest[:16], "text": made[0], "language": made[2]}
            if made[1]:
                reading["segments"] = made[1]
            readings.append(reading)
        if readings:
            client.relist(session_id, readings, config.get("voice") or voices.AUTO,
                          vc_state.speech_rate(config))
    except Exception:
        pass  # a list that cannot be made stays as it was


def deliver(owner, text, reading_id, kind, config, language="en", reply=None, sender=None):
    """Hand a line to the controller of the session that owns the voice. True when it took it, or may have.

    Every line goes through the owner's voice, so nothing talks over anything else (see
    voice_for). Nothing is spoken directly when no controller can be reached: a ping is not
    worth two voices at once. A line names the session it speaks for in `sender`: a newer ping
    of that session takes the place of the one that still waits, and the controller reads the
    line of another session in the voice chosen for other sessions (the setting
    `others_voices`, `vc voice others NAME`), so that the user hears it comes from elsewhere.
    """
    if not text.strip() or vc_state.is_disabled():
        return False
    from voice_companion import client
    from voice_companion import voices
    try:
        answer = client.enqueue(owner, text, reading_id, config.get("voice") or voices.AUTO,
                                vc_state.speech_rate(config), kind=kind,
                                language=language, reply=reply, sender=sender)
    except (OSError, ValueError):
        return False
    return bool(answer.get("ok") and (answer.get("added") or answer.get("duplicate"))) or bool(
        answer.get("unanswered"))


def say_elsewhere(session_id, cwd, transcript_path, line, seed, config):
    """Say what waits in a session that does not own the voice: its name, then the line, through the voice.

    "Voice companion engine waits for you. Approval needed: run the tests." It is said at once,
    as a prompt line is, by the voice that says this session's pings (see voice_for). `seed`
    tells one asking from another: the same seed and line are one reading. Return True when
    the line was handed over, or may have been.
    """
    if not (line or "").strip() or vc_state.is_disabled():
        return False
    from vc_agents import kinds
    from vc_agents.claude_code import reply_hook
    said = reply_hook.say_commands(pings.elsewhere(name(session_id, cwd, transcript_path), line))
    language, voice_language = reply_hook._languages(said, config)
    text = reply_hook.prepare_text(said, language, voice_language, config)
    digest = hashlib.sha1("\0".join((str(session_id), str(seed), line)).encode("utf-8", "replace")).hexdigest()
    return deliver(voice_for(session_id), text, "prompt-" + digest[:16], kinds.PROMPT, config, voice_language,
                   sender=session_id)


def say_failed(session_id, said_name, seed, config):
    """Say that a turn ended on an error (StopFailure), not with a reply: "Web app stopped on an error."

    A session that does not own the voice says it as its ping, through the voice that says its
    pings (see voice_for). The session that owns the voice says it at once, as a prompt line, in
    its own. `seed` is the turn: the same turn is one line. Return True when it was handed over.
    """
    if vc_state.is_disabled():
        return False
    from vc_agents import kinds
    from vc_agents.claude_code import reply_hook
    from voice_companion import words
    said = reply_hook.say_commands(words.say("ping.failed", session=said_name))
    language, voice_language = reply_hook._languages(said, config)
    text = reply_hook.prepare_text(said, language, voice_language, config)
    digest = hashlib.sha1("\0".join((str(session_id), str(seed))).encode("utf-8", "replace")).hexdigest()
    own = ownership.is_owner(session_id, claim=False)
    return deliver(session_id if own else voice_for(session_id), text, "failed-" + digest[:16],
                   kinds.PROMPT if own else kinds.PING, config, voice_language, sender=session_id)
