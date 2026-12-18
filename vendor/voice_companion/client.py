#!/usr/bin/env python3
"""Client helpers for the playback controller.

A controller is started by whichever copy of the engine needed one first, and
it keeps that copy's code. Another copy that finds it asks which version it
speaks (see protocol.py). Only a controller of our own version is sent
commands. One of another version is asked to retire, and a controller of ours
takes its place once it has gone.
"""
import json
import os
import socket
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice_companion import platforms  # noqa: E402
from voice_companion import protocol  # noqa: E402
from voice_companion import state  # noqa: E402

CONTROLLER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "controller.py")


def request(session_id, payload, timeout=2.0):
    """Send one request and return the answer, whatever version listens.

    Anything but a command in protocol.ALWAYS should go through `command` or
    `enqueue`, which first make sure the controller speaks our version.
    """
    path = state.socket_path(session_id)
    sock, token = platforms.connect(path, timeout=timeout)
    try:
        if token:
            payload = dict(payload, token=token)
        sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode("utf-8")) if data.strip() else {}
    finally:
        try:
            sock.close()
        except OSError:
            pass


# A controller starts in a fraction of a second, but its first reading asks
# macOS for the list of voices, and on a busy machine both can take seconds.
# Callers run in the background, so patience costs the user nothing.
START_TIMEOUT = 6.0
ENQUEUE_TIMEOUT = 6.0
# A controller of another version finishes what it is reading before it
# leaves, and a reply can take minutes to read.
HANDOVER_TIMEOUT = 120.0
# A step is said at once or not at all, so it waits this long at most for one
# to leave: an idle controller leaves within one look of its loop, and one that
# is reading goes on while the step is turned away.
STEP_HANDOVER = 1.0
# How long a controller may take to say which version it is.
PROBE_TIMEOUT = 1.5
# How long `vc on` waits for the controller to take the switch: it answers once "VC on." is in its list, and the
# first reading of a new controller lists the voices, which on a busy machine takes seconds (see turn_on in cli.py).
SWITCH_TIMEOUT = 6.0
# A caller the user waits for, such as a front-end that is not in the background,
# sets this to a number of seconds: no single wait is then longer than that.
PATIENCE = None


def _wait(default):
    return default if PATIENCE is None else min(default, float(PATIENCE))


def switch_timeout():
    """How long `vc on` waits for the controller to take the switch: SWITCH_TIMEOUT, or less where the user waits."""
    return _wait(SWITCH_TIMEOUT)


def probe(session_id, timeout=PROBE_TIMEOUT):
    """Ask whatever listens for a session who it is.

    Return None when nothing answers on the socket. Return what the controller
    said to `ping` when it said something, and {} when something listens but
    did not answer in time: a busy controller of our own version looks like
    that, so it is never taken for one of another version.
    """
    path = state.socket_path(session_id)
    if not os.path.exists(path):
        return None
    try:
        sock, token = platforms.connect(path, timeout=0.3)
    except OSError:
        return None
    answer = {}
    try:
        sock.settimeout(timeout)
        payload = {"cmd": "ping"}
        if token:
            payload["token"] = token
        sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        parsed = json.loads(data.decode("utf-8")) if data.strip() else {}
        answer = parsed if isinstance(parsed, dict) else {}
    except (OSError, ValueError):
        pass
    finally:
        sock.close()
    return answer


def is_available(session_id):
    """True when a controller listens for the session, of any version."""
    return probe(session_id, timeout=0.3) is not None


def foreign(answer):
    """True when a controller's answer to ping names another version, or none."""
    return bool(answer) and answer.get("protocol") != protocol.CONTROL


def hand_over(session_id, patience=HANDOVER_TIMEOUT):
    """Ask a controller of another version to retire, and wait up to `patience` seconds for it to leave.

    It finishes what it is reading first. Return True once nothing listens.
    """
    try:
        answer = request(session_id, {"cmd": "retire"}, timeout=1.0)
        if not answer.get("ok"):
            request(session_id, {"cmd": "shutdown"}, timeout=1.0)  # one from before `retire`
    except (OSError, ValueError):
        pass
    deadline = time.time() + _wait(patience)
    while time.time() < deadline:
        if probe(session_id, timeout=0.3) is None:
            return True
        time.sleep(0.05)
    return False


def _ensure(session_id, voice=None, rate=None, timeout=None, at_once=False):
    """Make sure a controller of our version listens. Return (ok, why not).

    `at_once` is for a reading that is said at once or not at all, a step. It is not sent to a
    controller that does not say in time who it is ("busy"): one of another version would misread
    it as a final reply, which waits its turn. And it waits only STEP_HANDOVER for one of another
    version to leave ("version"), never for what that one is reading.
    """
    timeout = _wait(START_TIMEOUT) if timeout is None else timeout
    state.ensure_dirs()
    theirs = probe(session_id)
    if theirs is not None and not foreign(theirs):
        if at_once and not theirs:
            return False, "busy"
        return True, ""
    if theirs is not None and not hand_over(session_id, STEP_HANDOVER if at_once else HANDOVER_TIMEOUT):
        if at_once:
            return False, "version"
        return False, "another version of Voice Companion is still reading; it was asked to finish and leave"
    command = [sys.executable, CONTROLLER, "--session", str(session_id)]
    if voice:
        command += ["--voice", voice]
    if rate:
        command += ["--rate", str(rate)]
    try:
        platforms.spawn_detached(command)
    except OSError:
        return False, "controller unavailable"
    deadline = time.time() + timeout
    while time.time() < deadline:
        answer = probe(session_id, timeout=0.3)
        if answer is not None and not foreign(answer):
            return True, ""
        time.sleep(0.05)
    return False, "controller unavailable"


def ensure_controller(session_id, voice=None, rate=None, timeout=None):
    return _ensure(session_id, voice, rate, timeout)[0]


def start(session_id, voice=None, rate=None):
    """Start a controller for a session when nothing listens there, and do not wait for it.

    For a front end that knows readings will come and wants the keys to work before they do:
    the media keys follow the session marked current, and reach it only through a controller.
    A controller that answers, of any version, is left alone. Return True when one was started.
    """
    if probe(session_id, timeout=0.3) is not None:
        return False
    state.ensure_dirs()
    command = [sys.executable, CONTROLLER, "--session", str(session_id)]
    if voice:
        command += ["--voice", voice]
    if rate:
        command += ["--rate", str(rate)]
    try:
        platforms.spawn_detached(command)
    except OSError:
        return False
    return True


def enqueue(session_id, text, reading_id, voice, rate, kind="final", language="en", segments=None, reply=None,
            continues=None, follows=None, sender=None, take=False, reads_on=False, by=None, label=None):
    """Add a reading of a kind. `sent` is False in an answer when nothing was sent.

    `text` is what a voice says, as `prepare.prepare` gives it. `segments`, when
    there are any (see prepare.segments), say the same reading in pieces, some of
    them cues.

    `kind` decides where the reading goes and what it cuts (protocol.KINDS, and
    the rules in controller.py): "final" (a final reply; a reading the user asked
    for is one too, and an agent's is in the list that Previous and Next go through;
    a reader front end's leaves that list when its text ends), "update"
    (what the agent writes between its tool calls), "prompt" (something waits for
    the user), "step" (what the agent is doing now) or "ping" (a line from another
    session). Any other kind is refused, and nothing is sent. Only a final reply is
    kept in the list; the others play live and are gone.

    A ping may carry `reply`, the reply it announces: {"reading_id", "text",
    "segments" (optional), "language" (optional)}, prepared as a final reply is. Once
    the ping has been said, Play with nothing playing reads it. A line may name the
    session it speaks for in `sender`. When that is not the session of the controller
    that says it, the line is read in the voice chosen for other sessions
    (`others_voices`), and so is the reply its ping announces. A newer ping of that session
    takes the place of the one that waits, and the answer says `replaced`.

    A final reply may name in `continues` the reading whose text it goes on with, as the
    reader bridge does for its next batch. A replay of that reading then does not give way
    to it, as it gives way to anything new: the batch waits for the end of the reading.

    A final reply may name in `follows` the reading it is said right after, such as a line
    of the answers a question offers after the reply that asks it: it goes first in line
    while that reading plays, right after it while it waits, and nothing that comes later
    goes between them. When something else was said after that reading, the reply is not
    said: the answer says `added` False, `why` late and `listed`, since it is in the list.

    One voice at a time (see sounding.py): a reading that is taken while the
    controller of another session has the voice waits for it, and the answer says
    `voice` "elsewhere"; a short sound tells the listener that something came. With
    `take`, the listener asked for this reading now (a
    `read` of the reader bridge, `vc say --now`): that controller is asked to give
    way. `reads_on` says that more of this text may follow, as the bridge's next
    batch does: the voice is kept for a moment after its last sentence.

    `by` "reader" says that a reader front end started the reading, as the bridge
    and `vc say` do, and `label` what that front end calls what it reads: the name
    of the app the text is in, say, and never text of the reading. The state that
    every front end shows names it by them (see sounding.now). A reader's reading
    plays in a session of its own (see say.target_session) and is one-time: it leaves
    the controller's list when its text ends. Any other reading is an agent's, and is
    named by its session.

    The answer says `added`: True when the reading was taken, to play now or to
    wait its turn. While a microphone is in use no reading is taken (`why` is
    held); a final reply then goes into the list unheard, and `listed` says so. A
    step that cannot be said at once is not taken either, and `why` says why not:
    playing, paused, held, waiting, repeat or elsewhere (another controller has
    the voice), from the controller; busy (a controller did not say in time who it
    is) or version (one of another version is still there, and was asked to
    leave), from here, with `sent` False. Looking and taking are one step of the
    controller, so nothing can come between them.

    `ok` is False when something went wrong, and `error` says what. `sent` is then
    False when nothing was sent, and `unanswered` is True when the reading was sent
    and no answer came in time: a controller that is alive but slow has the text
    and will read it. A controller that answered `ok` False did not take it.
    """
    if kind not in protocol.KINDS:
        return {"ok": False, "sent": False, "error": "unknown kind: %s" % str(kind)[:20], "added": False}
    at_once = kind == "step"
    ready, why = _ensure(session_id, voice, rate, at_once=at_once)
    if not ready:
        if at_once and why in ("busy", "version"):
            return {"ok": True, "sent": False, "added": False, "why": why}
        return {"ok": False, "sent": False, "error": why, "added": False}
    payload = {
        "cmd": "enqueue",
        "text": text,
        "reading_id": reading_id,
        "voice": voice,
        "rate": rate,
        "kind": kind,
        "language": language,
    }
    if segments:
        payload["segments"] = segments
    if reply:
        payload["reply"] = reply
    if continues:
        payload["continues"] = continues
    if follows:
        payload["follows"] = follows
    if sender:
        payload["sender"] = sender
    if take:
        payload["take"] = True
    if reads_on:
        payload["reads_on"] = True
    if by:
        payload["by"] = by
    if label:
        payload["label"] = label
    try:
        answer = request(session_id, payload, timeout=_wait(ENQUEUE_TIMEOUT))
    except (OSError, ValueError) as error:
        answer = {"ok": False, "error": str(error), "unanswered": True}
    answer["added"] = bool(answer.get("ok") and answer.get("added"))
    return answer


def relist(session_id, readings, voice, rate):
    """Make a session's list its own replies, oldest first: each {"reading_id", "text", "segments" (optional),
    "language" (optional)}, prepared as a final reply is. A controller is started where none runs. The answer
    says `listed`, how many are in the list now, and `why` busy when a reply of the list was being read."""
    ready, why = _ensure(session_id, voice, rate)
    if not ready:
        return {"ok": False, "error": why}
    try:
        return request(session_id, {"cmd": "list", "readings": readings, "voice": voice, "rate": rate},
                       timeout=_wait(ENQUEUE_TIMEOUT))
    except (OSError, ValueError) as error:
        return {"ok": False, "error": str(error)}


def command(session_id, cmd, timeout=2.0, **kwargs):
    """Send a command to a session's controller, if it speaks our version, and wait `timeout` seconds for its answer.

    A controller of another version is sent nothing it might misread. Only
    the one thing that must always work does: `interrupt` and `off` end it,
    which stops the sound at once. Anything else is refused with an answer
    that says whose controller it is. A controller that does not answer in
    time raises OSError (socket.timeout), as one that is gone does.
    """
    payload = {"cmd": cmd}
    payload.update(kwargs)
    if cmd not in protocol.ALWAYS:
        theirs = probe(session_id)
        if foreign(theirs):
            if cmd in ("interrupt", "off"):
                try:
                    request(session_id, {"cmd": "shutdown"}, timeout=1.0)
                except (OSError, ValueError):
                    pass
                return {"ok": True, "foreign": True}
            return {"ok": False, "error": "version", "theirs": theirs}
        try:
            return request(session_id, payload, timeout=timeout)
        except OSError as error:
            # Nothing answered the probe, and the request did not get in either: on Windows a port nobody
            # listens on can take the whole timeout to refuse, and a key helper must still tell "no
            # controller here" (ConnectionRefusedError) from a controller that is slow to answer.
            if theirs is None and isinstance(error, (socket.timeout, TimeoutError)):
                raise ConnectionRefusedError("no controller answered") from None
            raise
    return request(session_id, payload, timeout=timeout)


def live_sessions():
    """Session keys that have a controller answering right now."""
    try:
        names = os.listdir(state.CONTROL_DIR)
    except OSError:
        return []
    # The pid file marks a controller; its socket may live elsewhere when the
    # home folder is too long for a socket path.
    keys = [name[:-4] for name in names if name.endswith(".pid")]
    return [key for key in keys if is_available(key)]


def _controllers(only_root=None):
    """Live sessions; with `only_root`, only controllers that run code from that copy."""
    for key in live_sessions():
        if only_root is not None and not state.same_folder((probe(key) or {}).get("root"), only_root):
            continue
        yield key


def controllers(only_root=None):
    """The session keys of the live controllers; with `only_root`, of those that run code from that copy."""
    return list(_controllers(only_root))


def retire_all(only_root=None):
    """Ask every controller to exit once it has read what it has.

    Used after the code changed in an update: a controller keeps the code it
    started with, but cutting a reading off mid-sentence is worse than letting
    the old code finish it. With `only_root`, controllers and engine servers
    that run another copy of the engine are left alone.
    """
    for key in list(_controllers(only_root)):
        try:
            answer = request(key, {"cmd": "retire"}, timeout=1.0)
            if not answer.get("ok"):
                # A controller from before this command existed.
                request(key, {"cmd": "shutdown"}, timeout=1.0)
        except (OSError, ValueError):
            pass
    _stop_engines("retire", only_root)


def shutdown_all(only_root=None, wait=0.0):
    """Stop every controller at once. With `wait`, wait up to that many seconds for them to be gone."""
    keys = list(_controllers(only_root))
    for key in keys:
        try:
            request(key, {"cmd": "shutdown"}, timeout=1.0)
        except (OSError, ValueError):
            pass
    _stop_engines("shutdown", only_root, wait)
    deadline = time.time() + wait
    while time.time() < deadline and any(is_available(key) for key in keys):
        time.sleep(0.05)


def _stop_engines(how, only_root=None, wait=0.0):
    """Engine servers keep the code they started with, like controllers."""
    if not os.path.isdir(os.path.join(state.VC_HOME, "engines")):
        return  # no engine was ever used here
    from voice_companion import engines
    engines.stop_all(how, only_root, wait)
