#!/usr/bin/env python3
"""Reader front ends that answer a key: Play, with nothing to read, reads what the user selected.

A reader front end (an app that reads the text a user selected, through `vc bridge`) can take
the Play key when the voice has nothing to read, so that the key reads the selection as the
front end's own shortcut does. It asks for that in its `hello` (`"keys": ["play"]`). Its bridge
then listens on a datagram socket of its own and leaves an entry beside it in DIR, which says
where the socket is and which keys it answers.

A controller that is told Play (`resume` or `toggle`) sends the key first to the newest bridge that
answers it, whatever sounds (see Controller._play_with_reader): a selection and Play is always the
listener's wish to hear it. The bridge writes `{"event":"play"}`. Its front end reads the selection
with `read`, or, with nothing selected, hands the key back with `pass`: the bridge tells the controller
`passed`, and Play does what it does without a reader: it pauses what sounds, continues what is paused,
or reads the reply the last ping announced. A Play that says `ask` false is never sent here: a reader
front end sent it itself, through its bridge, and decided already that the press is the voice's.

The key helper hands Play over in the same way when no controller runs for the session the keys act
on: after a login, after a restart, or after a controller left for being idle (see `hand_over`). A
front end that reads its selection then starts a controller with its `read`. One that passes has no
controller to tell, so the press does nothing more. No controller is started to hear a key.

What is sent is the name of the key and the session whose controller was told it: never any text.
A bridge that ends removes its entry and its socket. The entry of one that was killed is removed by
the first controller that finds its process gone, or its socket deaf.
"""
import json
import os
import socket
import time

from voice_companion import platforms
from voice_companion import state

KEYS = ("play",)  # the keys a front end may take
DIR = os.path.join(state.VC_HOME, "readers")


def _entry_path(pid):
    return os.path.join(DIR, "%d.json" % pid)


def socket_path(pid):
    """Where the bridge of process `pid` listens. A long home folder moves it (see state.socket_file)."""
    return state.socket_file(os.path.join(DIR, "%d.sock" % pid))


def wanted(given):
    """The keys of KEYS that a hello's `keys` names, in KEYS' order. Anything else names none."""
    if not isinstance(given, list):
        return ()
    return tuple(key for key in KEYS if key in given)


class Listener:
    """The socket a bridge listens on for keys, and the entry that tells controllers where it is."""

    def __init__(self, keys, client_name=None):
        self.keys = tuple(keys)
        self.pid = os.getpid()
        self.path = socket_path(self.pid)
        self.token = None  # the token every key must carry on Windows (see platforms.datagram_bind)
        os.makedirs(DIR, mode=0o700, exist_ok=True)
        self.sock = platforms.datagram_socket()
        try:
            # On Windows a message-mode named pipe with a token in the endpoint file at self.path; on a
            # Unix socket, the socket itself at self.path.
            self.token = platforms.datagram_bind(self.sock, self.path)
            self.sock.setblocking(False)
            state.write_json(_entry_path(self.pid), {
                "pid": self.pid, "socket": self.path, "keys": list(self.keys),
                "client": client_name if isinstance(client_name, str) else None, "at": time.time()})
        except OSError:
            self.close()
            raise

    def fileno(self):
        return self.sock.fileno()

    def wait_ready(self, timeout):
        """Windows: wait until the key pipe has a message (the stdin reader watches this too)."""
        waiter = getattr(self.sock, "wait_ready", None)
        return bool(waiter(timeout)) if waiter is not None else False

    def take(self):
        """The keys that arrived since the last look, oldest first: a list of (key, session or None)."""
        found = []
        while True:
            try:
                if self.token is not None:
                    data = self.sock.recvfrom(4096)[0]
                else:
                    data = self.sock.recv(4096)
            except OSError:  # nothing more now (BlockingIOError), or the socket is gone
                break
            try:
                message = json.loads(data.decode("utf-8"))
            except ValueError:
                continue
            if not isinstance(message, dict) or not platforms.authorized(message, self.token):
                continue
            if message.get("key") in self.keys:
                session = message.get("session")
                found.append((message["key"], session if isinstance(session, str) and session else None))
        return found

    def close(self):
        for path in (_entry_path(self.pid), self.path):
            try:
                os.unlink(path)
            except OSError:
                pass
        try:
            self.sock.close()
        except OSError:
            pass


def _forget(path, entry):
    """Remove the entry at `path`, and the socket it names, if that socket is in DIR or is a moved one."""
    try:
        os.unlink(path)
    except OSError:
        pass
    where = entry.get("socket") if isinstance(entry, dict) else None
    pid = entry.get("pid") if isinstance(entry, dict) else None
    if isinstance(where, str) and isinstance(pid, int) and where == socket_path(pid):
        try:
            os.unlink(where)
        except OSError:
            pass


def entries(key):
    """The entries of the bridges that answer `key`, newest first. Those of processes that are gone are removed."""
    try:
        names = os.listdir(DIR)
    except OSError:
        return []
    found = []
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(DIR, name)
        entry = state.read_json(path)
        pid = entry.get("pid")
        if not isinstance(pid, int) or isinstance(pid, bool) or not state.pid_alive(pid):
            _forget(path, entry)
            continue
        keys = entry.get("keys")
        if isinstance(keys, list) and key in keys and isinstance(entry.get("socket"), str):
            found.append(entry)
    found.sort(key=lambda entry: entry.get("at") if isinstance(entry.get("at"), (int, float)) else 0, reverse=True)
    return found


def listening(key):
    """True when a bridge answers `key`."""
    return bool(entries(key))


def ask(key, session):
    """Hand `key` to the newest bridge that answers it. True when one took it.

    A bridge whose socket nobody listens on any more (its process number was taken by another
    program) loses its entry, and the next one is tried.
    """
    message = {"key": key, "session": session}
    for entry in entries(key):
        sock = platforms.datagram_socket()
        try:
            sock.setblocking(False)
            platforms.datagram_send(sock, entry["socket"], message)
            return True
        except (ConnectionRefusedError, FileNotFoundError):
            _forget(_entry_path(entry["pid"]), entry)
        except OSError:
            continue  # its queue is full, or something else: it is not taking keys now
        finally:
            sock.close()
    return False


PLAY_COMMANDS = ("resume", "toggle")  # what a controller is told for Play (Controller._dispatch)


def hand_over(command, session):
    """The key helper caught `command`, and no controller answers for `session`. True when a front end took it.

    Only Play has something to do then: `resume` is the Play key, `toggle` the Play/pause key and Control-Option-R.
    It goes to the newest bridge that answers it, as a controller sends it with nothing to play
    (Controller._play_idle). Nothing is started and nothing waits for the answer. Not with the voice off.
    """
    return command in PLAY_COMMANDS and not state.is_disabled() and ask("play", session)
