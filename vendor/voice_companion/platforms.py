#!/usr/bin/env python3
"""The places where the engine meets the platform it runs on.

Everything a Windows machine does differently from a Mac or a Linux desktop lives here, and
nothing here changes what those do: their tests pass without an edit.

  - file locks: flock on macOS and Linux, msvcrt byte locks on Windows;
  - whether a process lives, and ending one;
  - starting a child that outlives its caller (a controller, a voice's server), and one
    with no console window (a speech process);
  - the endpoint of a controller or a voice's server: a Unix socket on macOS and Linux, and
    on Windows an owner-only named pipe with a token, named by a small file in the state folder;
  - replacing a file another program may be reading, which Windows refuses for a moment;
  - the time this machine started;
  - standard input and output as UTF-8, whatever the console's code page is;
  - reading a pipe where Windows cannot select on it.

Standard library and ctypes only.
"""
import hmac
import json
import os
import secrets
import select
import socket
import subprocess
import sys
import time

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"

# --- file locks ---------------------------------------------------------------

if IS_WINDOWS:
    import msvcrt

    def try_lock(handle):
        """Lock the first byte of the open file without waiting. False when somebody has it.

        The lock is on byte 0 only (see sounding.py): Windows refuses reads of a locked byte to
        other processes, so what is written beside it is read from byte 1 on.
        """
        try:
            fd = handle.fileno()
            if os.fstat(fd).st_size == 0:
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, b"\0")  # byte 0 is what is locked; a file of no length cannot be
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError as error:
            if getattr(error, "errno", None) in (13, 36, None):  # EACCES, EDEADLK: somebody has it
                return False
            if isinstance(error, PermissionError):
                return False
            raise

    def lock(handle, poll=0.02):
        """Take the lock, waiting for whatever holds it."""
        while not try_lock(handle):
            time.sleep(poll)
        return True

    def unlock(handle):
        try:
            fd = handle.fileno()
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except (OSError, ValueError):
            pass

else:
    import fcntl

    def try_lock(handle):
        """Lock the open file without waiting. False when another process has it."""
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def lock(handle, poll=0.0):
        fcntl.flock(handle, fcntl.LOCK_EX)
        return True

    def unlock(handle):
        try:
            fcntl.flock(handle, fcntl.LOCK_UN)
        except (OSError, ValueError):
            pass


# --- processes ----------------------------------------------------------------

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _PROCESS_TERMINATE = 0x0001
    _STILL_ACTIVE = 259
    _k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _k32.GetExitCodeProcess.restype = wintypes.BOOL
    _k32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _k32.TerminateProcess.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.GetTickCount64.argtypes = ()
    _k32.GetTickCount64.restype = ctypes.c_ulonglong

    def pid_alive(value):
        """True when a process with this number runs.

        Never `os.kill(pid, 0)` here: on Windows any signal but the two console events ends the
        process it is sent to. A process we cannot open is not ours to judge, and counts as gone.
        """
        try:
            pid = int(value or 0)
        except (TypeError, ValueError):
            return False
        if pid <= 1:
            return False
        handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not _k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == _STILL_ACTIVE
        finally:
            _k32.CloseHandle(handle)

    def terminate_pid(pid):
        """End a process at once. True when it was asked to end."""
        handle = _k32.OpenProcess(_PROCESS_TERMINATE, False, int(pid))
        if not handle:
            return False
        try:
            return bool(_k32.TerminateProcess(handle, 1))
        finally:
            _k32.CloseHandle(handle)

    def machine_start_time():
        """When this machine started, in seconds since 1970, or None if unknown."""
        try:
            return time.time() - _k32.GetTickCount64() / 1000.0
        except (AttributeError, OSError, ValueError):
            return None

else:
    import signal as _signal

    def pid_alive(value):
        """True when a process with this number runs."""
        try:
            pid = int(value or 0)
        except (TypeError, ValueError):
            return False
        if pid <= 1:
            return False
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def terminate_pid(pid):
        """Ask a process to stop."""
        try:
            os.kill(int(pid), _signal.SIGTERM)
            return True
        except OSError:
            return False

    def machine_start_time():
        """When this machine started, in seconds since 1970, or None if unknown."""
        try:
            return time.time() - time.clock_gettime(time.CLOCK_MONOTONIC)
        except (AttributeError, OSError):
            return None


def spawn_detached(argv, **kwargs):
    """Start a program that outlives the caller, with no console window and no pipe of the caller's.

    A controller or a voice's server must survive the hook that started it and its console: its
    standard input, output and error go to nothing, and it inherits none of the caller's handles.
    """
    kwargs.setdefault("stdin", subprocess.DEVNULL)
    kwargs.setdefault("stdout", subprocess.DEVNULL)
    kwargs.setdefault("stderr", subprocess.DEVNULL)
    kwargs.setdefault("close_fds", True)
    if IS_WINDOWS:
        # CREATE_NO_WINDOW, never DETACHED_PROCESS: a venv's python.exe is a launcher that starts the
        # real interpreter as its child. Started with DETACHED_PROCESS the launcher has no console, so
        # Windows gives that console child a new console with a visible window. CREATE_NO_WINDOW gives
        # the launcher a console without a window, and every child it starts inherits that hidden
        # console. Do not add both: DETACHED_PROCESS wins and the window comes back.
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | flags
        kwargs.pop("start_new_session", None)
        # A harness may run its hooks in a job object, and a child made in one ends with it unless it is allowed
        # to break away. Ask for CREATE_BREAKAWAY_FROM_JOB first: where the job allows it, the controller or the
        # voice's server leaves the job and outlives the hook. Where the job does not allow it, Windows refuses
        # the call at once (access denied, error 5), and the child is made again without the flag.
        breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
        asked = dict(kwargs, creationflags=kwargs["creationflags"] | breakaway)
        try:
            return subprocess.Popen(argv, **asked)
        except OSError as error:
            if getattr(error, "winerror", None) != 5:
                raise
            return subprocess.Popen(argv, **kwargs)
    kwargs.setdefault("start_new_session", True)
    return subprocess.Popen(argv, **kwargs)


def child_kwargs():
    """Keywords for one short-lived child, such as a speech process: no window, and a group to end."""
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def can_suspend():
    """True where a speech process can be stopped with SIGSTOP and continued with SIGCONT."""
    return not IS_WINDOWS


# --- endpoint of a controller or a voice's server -------------------------------

def endpoint_file(path):
    """Where the endpoint of a session or an engine is recorded.

    On macOS and Linux the endpoint is a Unix socket at this path, moved to a short temporary
    folder when the home folder is long. On Windows there is no Unix socket: the file names a
    named pipe only the current user and SYSTEM may open, and the token every request carries.
    """
    if IS_WINDOWS:
        return path
    from voice_companion import state
    return state.socket_file(path)


def _write_endpoint(path, record):
    import json
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(record, handle)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    replace_file(tmp, path)


def read_endpoint(path):
    """The {"pipe", "token"} a Windows endpoint file holds, or None."""
    import json
    try:
        with open(path, "r", encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        return None
    if (isinstance(record, dict) and isinstance(record.get("pipe"), str)
            and record["pipe"].startswith("\\\\.\\pipe\\voice-companion-")
            and isinstance(record.get("token"), str) and record.get("token")):
        return record
    return None


def endpoint_server(path):
    """A listening endpoint for `bind_endpoint`: a Unix socket, or on Windows a named pipe."""
    if IS_WINDOWS:
        from voice_companion import winpipes
        return winpipes.NamedPipeServer(path)
    return socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)


def bind_endpoint(server, path):
    """Bind `server` to `path` and make it reachable. Return the token, or None on a Unix socket.

    On Windows `server` is a named pipe from endpoint_server(path), with a DACL for the current
    user's SID and SYSTEM. The endpoint file names the pipe and a token of its own; every request
    must carry the token as a second check after the pipe's own access check.
    """
    if not IS_WINDOWS:
        server.bind(path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return None
    from voice_companion import winpipes
    token = secrets.token_hex(32)
    server.bind()
    _write_endpoint(path, {"pipe": server.name, "token": token})
    return token


def connect(path, timeout=2.0):
    """A connected stream socket to the endpoint recorded at `path`. Return (socket, token or None)."""
    if not IS_WINDOWS:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(path)
        except OSError:
            sock.close()
            raise
        return sock, None
    record = read_endpoint(path)
    if record is None:
        raise FileNotFoundError(2, "no endpoint", path)
    from voice_companion import winpipes
    return winpipes.connect(record["pipe"], timeout=timeout), record["token"]


def accept_ready(server, timeout):
    """One connection ready within `timeout`, or None. A Unix socket or a Windows named pipe."""
    if IS_WINDOWS:
        return server.accept(timeout)
    ready, _, _ = select.select([server], [], [], timeout)
    if not ready:
        return None
    try:
        return server.accept()[0]
    except OSError:
        # The client went away between the look and the accept (or the process is out of files for a
        # moment): no connection this time. The loop goes on serving, as it did before this helper.
        return None


def authorized(payload, token):
    """True when a request carries the endpoint's token (always true on a Unix socket)."""
    if token is None:
        return True
    given = payload.get("token") if isinstance(payload, dict) else None
    # Compared whole, in the same time whatever is wrong with it: the time tells nothing of the token.
    return isinstance(given, str) and hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8"))


def endpoint_answers(path, timeout=0.3):
    """True when one of ours listens at the endpoint recorded at `path`.

    A Unix socket that takes a connection is one of ours: its file is in the private state folder.
    On Windows a stale file may outlive its pipe; a different controller or test stand-in with
    the same pipe name and another token is still ours. The endpoint is asked (`ping`, with the
    token in the file), and an answer in our own form counts; refusal for the token counts too.
    """
    try:
        sock, token = connect(path, timeout=timeout)
    except OSError:
        return False
    try:
        if token is None:
            return True
        sock.settimeout(max(timeout, 1.0))
        sock.sendall((json.dumps({"cmd": "ping", "token": token}) + "\n").encode("utf-8"))
        answer = json.loads(read_request(sock).decode("utf-8"))
        return isinstance(answer, dict) and "ok" in answer
    except (OSError, ValueError):
        return False
    finally:
        sock.close()


# --- datagrams: the key a reader front end is handed (see readers.py) ---------------------------

def datagram_socket():
    """A datagram transport for keys handed to a reader front end: a Unix datagram socket on macOS
    and Linux, and a message-mode named pipe on Windows with a token in its endpoint file."""
    if IS_WINDOWS:
        from voice_companion import winpipes
        return winpipes.PipeDatagram()
    return socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)


def datagram_bind(sock, path):
    """Bind `sock` so `datagram_send` reaches it, and record the endpoint at `path`. Return the token (None on a
    Unix socket). On Windows a message pipe carries each key apart, with a token as a second check."""
    if not IS_WINDOWS:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        sock.bind(path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return None
    from voice_companion import winpipes
    token = secrets.token_hex(32)
    sock.bind(path)
    _write_endpoint(path, {"pipe": winpipes.pipe_name_for(path), "token": token})
    return token


def datagram_send(sock, path, message):
    """Send one message (a dict) to the datagram endpoint recorded at `path`. On Windows each key is one message
    on the named pipe and carries the endpoint's token."""
    if not IS_WINDOWS:
        sock.sendto(json.dumps(message).encode("utf-8"), path)
        return
    record = read_endpoint(path)
    if record is None:
        raise FileNotFoundError(2, "no endpoint", path)
    from voice_companion import winpipes
    payload = dict(message, token=record["token"])
    winpipes.send_message(record["pipe"], json.dumps(payload).encode("utf-8"), timeout=1.0)


# The most one request may be. A whole article in one request is far below it.
MAX_REQUEST_BYTES = 64 * 1024 * 1024
# A connection that has sent nothing waits at most this long for its first bytes, on every endpoint.
# A listener that serves connections one at a time (a controller) and one that serves each apart
# (an engine's server) are then held only for a moment by a silent connection — on Windows any
# program on the machine can open one to the loopback port.
FIRST_REQUEST_SECONDS = 0.1


def read_request(conn, first_timeout=None):
    """One request from a connection: its bytes up to the first newline, or up to where the sender stopped.

    Never more than MAX_REQUEST_BYTES. On Windows a local client that passed the pipe's DACL can
    connect before it has shown the token, and it must not be able to fill the memory of the
    program that listens. With `first_timeout`, the first bytes must arrive within that many seconds
    or socket.timeout is raised; once they have, the connection's own timeout applies to the rest.
    """
    data = b""
    waiting_first = first_timeout is not None and hasattr(conn, "settimeout")
    previous = None
    if waiting_first:
        try:
            previous = conn.gettimeout()
            conn.settimeout(first_timeout)
        except OSError:
            waiting_first = False
    try:
        while not data.endswith(b"\n"):
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
            if waiting_first:
                try:
                    conn.settimeout(previous)
                except OSError:
                    pass
                waiting_first = False
            if len(data) > MAX_REQUEST_BYTES:
                raise ValueError("request too large")
    finally:
        if waiting_first:
            try:
                conn.settimeout(previous)
            except OSError:
                pass
    return data


# --- replacing a file -------------------------------------------------------------

def replace_file(source, target, attempts=9, pause=0.025):
    """os.replace, tried again for a moment where the system refuses while another program reads the target.

    Windows will not rename a file another process has open (a hook reading the state folder,
    the settings, the pointer). It does for a moment: the attempt is repeated with a growing
    pause, up to about a second. On macOS and Linux the first attempt succeeds.
    """
    delay = pause
    for number in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if not IS_WINDOWS or number == attempts - 1:
                raise
            time.sleep(delay)
            delay = min(0.2, delay * 1.5)


# --- text -----------------------------------------------------------------------

def utf8_stdio():
    """Standard input, output and error as UTF-8, whatever the console's code page is.

    A Windows console or pipe has a code page of its own (932 on a Japanese machine, 1252 on
    an English one), and the product's words and texts are Japanese, Chinese and Spanish too.
    """
    if not IS_WINDOWS:
        return  # macOS and Linux keep what they have
    # What cannot be read is replaced, and an error message is never lost to its own encoding.
    for name, errors in (("stdin", "replace"), ("stdout", "strict"), ("stderr", "backslashreplace")):
        stream = getattr(sys, name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors=errors)
        except (ValueError, OSError):
            pass


# --- a pipe where select does not work --------------------------------------------

def pipe_selectable(stream):
    """True where select() can watch this pipe, as on macOS and Linux; never on Windows."""
    return not IS_WINDOWS


class PipeReader:
    """Read a pipe in a thread, for a platform that cannot select on one.

    Windows selects on sockets only. A thread reads whatever is there as it comes and keeps it
    until the caller asks for it; a caller may wait a moment for the first bytes.
    """

    def __init__(self, stream):
        import threading
        self.stream = stream
        self.buffer = b""
        self.eof = False
        self.cond = threading.Condition()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _fd(self):
        return self.stream if isinstance(self.stream, int) else self.stream.fileno()

    def _read(self):
        while True:
            try:
                piece = os.read(self._fd(), 4096)
            except (OSError, ValueError):
                piece = b""
            with self.cond:
                if piece:
                    self.buffer += piece
                else:
                    self.eof = True
                self.cond.notify_all()
            if not piece:
                return

    def read_available(self, wait=0.0, also=None):
        """What has arrived since the last look, waiting up to `wait` seconds for something to come.

        `also`, an object with a fileno() (a socket), is waited for too: the wait ends when the pipe has bytes
        or the socket is ready. Windows selects on sockets only, so a thread reads the pipe and the socket is
        looked at in short slices here.
        """
        if also is not None and wait > 0:
            deadline = time.monotonic() + wait
            while True:
                with self.cond:
                    if self.buffer or self.eof:
                        break
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                try:
                    if hasattr(also, "wait_ready"):
                        if also.wait_ready(min(0.02, left)):
                            break
                    else:
                        ready, _, _ = select.select([also], [], [], min(0.02, left))
                        if ready:
                            break
                except (OSError, ValueError):
                    pass
            with self.cond:
                found, self.buffer = self.buffer, b""
            return found
        with self.cond:
            if not self.buffer and not self.eof and wait > 0:
                self.cond.wait(wait)
            found, self.buffer = self.buffer, b""
        return found

    def close(self):
        if not isinstance(self.stream, int):
            try:
                self.stream.close()
            except OSError:
                pass
