#!/usr/bin/env python3
"""Read aloud what a slash command of Claude Code itself shows, such as /recap's summary of the session.

Claude Code runs its own commands (/recap, /cost, /context) without the agent and runs no hook for them: it only
writes the command and what it showed into the session's transcript, as a user entry `<command-name>/recap</command-name>`
followed by a system entry of subtype `local_command` that holds `<local-command-stdout>...</local-command-stdout>`.
So one small process per session watches the transcript's end. The start hook starts it when the session starts and
again at each prompt, when none runs; it holds a lock while it runs, so there is never a second, and it goes when the
session ends (the session hook takes its marker away), when Claude Code's process is gone, or when the transcript is.

Which commands are read is the setting `read_commands`, the names typed with commas (`recap` by default). Their
output is read as a final reply is, in this session, which the voice follows to: the user just typed the command
here. Only what is written after the watcher starts is read, never a command of the past.
"""
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]

from voice_companion import platforms  # noqa: E402
from voice_companion import state as vc_state  # noqa: E402

POLL = 1.0  # seconds between two looks at the transcript's size
SHELLS = ("sh", "bash", "zsh", "dash", "fish")
_COMMAND = re.compile(r"^\s*<command-name>/?([^<\s]+)</command-name>")
_STDOUT = re.compile(r"<local-command-stdout>(.*?)</local-command-stdout>", re.DOTALL)


def _marker(session_id):
    return os.path.join(vc_state.VC_HOME, "watchers", vc_state.session_key(session_id))


# --- what the transcript says --------------------------------------------------------------------------------

def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text") or "" for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def outputs(events, commands, typed=None):
    """What the commands `commands` showed, in these transcript events: ([(entry id, text)], the command typed last).

    `typed` is the command typed before these events whose output has not come yet (None: none). An output belongs
    to the command typed right before it; anything else the user or the agent writes in between ends the wait.
    """
    found = []
    for event in events:
        if not isinstance(event, dict) or event.get("isSidechain"):
            continue
        kind = event.get("type")
        if kind == "user":
            message = event.get("message")
            command = _COMMAND.match(_text(message.get("content") if isinstance(message, dict) else None))
            if command:
                typed = command.group(1).lower()
            elif not event.get("isMeta"):
                typed = None
        elif kind == "assistant":
            typed = None
        elif kind == "system" and event.get("subtype") == "local_command" and typed:
            shown = _STDOUT.search(event.get("content") if isinstance(event.get("content"), str) else "")
            if shown and typed in commands and shown.group(1).strip():
                found.append((str(event.get("uuid") or ""), shown.group(1).strip()))
            typed = None
    return found, typed


def _new_events(handle, offset):
    """The whole lines written past `offset`, as events: (events, the offset after the last whole line)."""
    handle.seek(offset)
    data = handle.read()
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    events = []
    for line in data[:end].splitlines():
        try:
            events.append(json.loads(line.decode("utf-8", "replace")))
        except ValueError:
            continue
    return events, offset + end + 1


# --- reading it -------------------------------------------------------------------------------------------

def read(session_id, transcript_path, entry, text):
    """Read one command's output aloud in its session, where the voice goes first. Return True when it was handed over."""
    from vc_agents import settings
    from vc_agents.claude_code import reply_hook
    from vc_agents.claude_code import sessions
    config = settings.load()
    sessions.come_here(session_id, transcript_path, config)
    return reply_hook.read_aloud(text, session_id, "command-" + (entry or str(time.time())), config)


def watch(session_id, transcript_path, agent_pid, poll=POLL, read=read):
    """Watch the transcript until the session ends, reading the output of the chosen commands. Run in its own process."""
    marker = _marker(session_id)
    os.makedirs(os.path.dirname(marker), exist_ok=True)
    lock = open(marker, "a+b")
    try:
        taken = platforms.try_lock(lock)
    except OSError:
        taken = False
    if not taken:
        lock.close()
        return  # another watcher has this session
    try:
        try:
            os.unlink(marker + ".ended")  # a marker of an ended watcher: this one is the watcher now
        except OSError:
            pass
        lock.seek(0)
        lock.truncate()
        # On Windows byte 0 is the lock and cannot be read by another process: the number goes from byte 1.
        lock.write((b"\0%d\n" if platforms.IS_WINDOWS else b"%d\n") % os.getpid())
        lock.flush()
        from vc_agents import settings
        with open(transcript_path, "rb") as handle:
            offset = os.fstat(handle.fileno()).st_size
            typed = None
            while _alive(agent_pid) and _still_mine(marker, lock) and os.path.exists(transcript_path):
                time.sleep(poll)
                size = os.fstat(handle.fileno()).st_size
                if size < offset:
                    offset = size  # rewritten from the start: only what comes next
                if size == offset:
                    continue
                events, offset = _new_events(handle, offset)
                commands = [c.lstrip("/").lower() for c in settings.load().get("read_commands") or []]
                found, typed = outputs(events, commands, typed)
                for entry, text in found:
                    read(session_id, transcript_path, entry, text)
    finally:
        try:
            lock.close()
        finally:
            if os.path.exists(marker + ".ended"):
                for leftover in (marker + ".ended", marker):
                    try:
                        os.unlink(leftover)
                    except OSError:
                        pass


def _still_mine(marker, lock):
    """True while the marker is the file this watcher locked: the session's end takes it away."""
    try:
        if os.path.exists(marker + ".ended"):
            return False  # Windows could not take the open marker away: the note beside it ends the watcher
        return os.stat(marker).st_ino == os.fstat(lock.fileno()).st_ino
    except OSError:
        return False


def _alive(pid):
    if not pid:
        return True
    if platforms.IS_WINDOWS:
        return platforms.pid_alive(pid)  # never os.kill(pid, 0) on Windows: it ends the process
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # there, but another user's
    return True


def agent_pid(start=None):
    """The process of the agent that ran this hook: the first parent that is no shell, or None when none is found."""
    pid = os.getppid() if start is None else start
    if platforms.IS_WINDOWS:
        from vc_agents import processes
        return processes.first_non_shell(pid, processes.SHELLS)
    for _ in range(8):
        try:
            said = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True,
                                  timeout=3).stdout.split(None, 1)
        except (OSError, subprocess.SubprocessError):
            return None
        if len(said) < 2:
            return None
        if os.path.basename(said[1].strip()).lstrip("-") not in SHELLS:
            return pid
        pid = int(said[0])
    return None


# --- starting and ending it ---------------------------------------------------------------------------------

def running(session_id):
    """True while a watcher holds this session's marker."""
    try:
        handle = open(_marker(session_id), "r+b" if platforms.IS_WINDOWS else "r")
    except OSError:
        return False  # no marker: no watcher
    try:
        return not platforms.try_lock(handle)
    except OSError:
        return False
    finally:
        handle.close()


def start(session_id, transcript_path):
    """Start this session's watcher in a process of its own, when none runs. Never fails, and never waits."""
    try:
        if not transcript_path or not os.path.isfile(transcript_path) or running(session_id):
            return
        platforms.spawn_detached([sys.executable, os.path.abspath(__file__), str(session_id), transcript_path,
                                  str(agent_pid() or 0)])
    except (OSError, ValueError):
        pass


def stop(session_id):
    """The session ended: its watcher goes within a second."""
    marker = _marker(session_id)
    try:
        os.unlink(marker)
    except FileNotFoundError:
        pass
    except OSError:
        # Windows keeps a marker a watcher holds open from being taken away: a note beside it ends the watcher.
        try:
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            with open(marker + ".ended", "w", encoding="utf-8") as handle:
                handle.write("%d\n" % os.getpid())
        except OSError:
            pass


if __name__ == "__main__":
    try:
        watch(sys.argv[1], sys.argv[2], int(sys.argv[3]))
    except Exception:
        pass
