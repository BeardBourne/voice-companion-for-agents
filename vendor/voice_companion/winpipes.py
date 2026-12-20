"""Windows named pipes for Voice Companion's local endpoints.

Only the current user and SYSTEM may open a pipe. The client side and the server side are
small overlapped-I/O wrappers with the few methods the rest of the engine uses on a socket:
sendall, recv, settimeout, accept and close. Nothing here runs on macOS or Linux.

The security boundary is the pipe's DACL, set when the first instance is created from SDDL.
The endpoint's random token stays as a second check on each request.
"""
import ctypes
import errno
import hashlib
import os
import socket
import threading
import time
from ctypes import wintypes

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)

_HANDLE = wintypes.HANDLE
_LPVOID = wintypes.LPVOID
_DWORD = wintypes.DWORD
_BOOL = wintypes.BOOL
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_INFINITE = 0xFFFFFFFF
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 258
_ERROR_IO_PENDING = 997
_ERROR_FILE_NOT_FOUND = 2
_ERROR_ACCESS_DENIED = 5
_ERROR_PIPE_BUSY = 231
_ERROR_PIPE_CONNECTED = 535
_ERROR_PIPE_LISTENING = 536
_ERROR_NO_DATA = 232
_ERROR_BROKEN_PIPE = 109
_ERROR_PIPE_NOT_CONNECTED = 233
_ERROR_OPERATION_ABORTED = 995
_ERROR_MORE_DATA = 234
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_READ_CONTROL = 0x00020000
_FILE_FLAG_OVERLAPPED = 0x40000000
_FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
_OPEN_EXISTING = 3
_PIPE_ACCESS_DUPLEX = 0x00000003
_PIPE_TYPE_BYTE = 0
_PIPE_TYPE_MESSAGE = 4
_PIPE_READMODE_BYTE = 0
_PIPE_READMODE_MESSAGE = 2
_PIPE_WAIT = 0
_PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
_PIPE_UNLIMITED_INSTANCES = 255
_SDDL_REVISION_1 = 1
_SE_KERNEL_OBJECT = 6
_DACL_SECURITY_INFORMATION = 0x00000004
_TOKEN_QUERY = 0x0008
_TokenUser = 1
_EOF_ERRORS = (_ERROR_BROKEN_PIPE, _ERROR_PIPE_NOT_CONNECTED, _ERROR_NO_DATA, _ERROR_OPERATION_ABORTED)


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                ("Offset", _DWORD), ("OffsetHigh", _DWORD), ("hEvent", _HANDLE)]


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", _DWORD), ("lpSecurityDescriptor", _LPVOID), ("bInheritHandle", _BOOL)]


def _sig(lib, name, restype, *argtypes):
    function = getattr(lib, name)
    function.restype = restype
    function.argtypes = argtypes
    return function


_CreateNamedPipeW = _sig(_k32, "CreateNamedPipeW", _HANDLE, wintypes.LPCWSTR, _DWORD, _DWORD, _DWORD,
                         _DWORD, _DWORD, _DWORD, ctypes.POINTER(_SECURITY_ATTRIBUTES))
_CreateFileW = _sig(_k32, "CreateFileW", _HANDLE, wintypes.LPCWSTR, _DWORD, _DWORD, _LPVOID, _DWORD, _DWORD, _HANDLE)
_ConnectNamedPipe = _sig(_k32, "ConnectNamedPipe", _BOOL, _HANDLE, ctypes.POINTER(_OVERLAPPED))
_WaitNamedPipeW = _sig(_k32, "WaitNamedPipeW", _BOOL, wintypes.LPCWSTR, _DWORD)
_CreateEventW = _sig(_k32, "CreateEventW", _HANDLE, _LPVOID, _BOOL, _BOOL, wintypes.LPCWSTR)
_ResetEvent = _sig(_k32, "ResetEvent", _BOOL, _HANDLE)
_WaitForSingleObject = _sig(_k32, "WaitForSingleObject", _DWORD, _HANDLE, _DWORD)
_GetOverlappedResult = _sig(_k32, "GetOverlappedResult", _BOOL, _HANDLE, ctypes.POINTER(_OVERLAPPED),
                            ctypes.POINTER(_DWORD), _BOOL)
_CancelIoEx = _sig(_k32, "CancelIoEx", _BOOL, _HANDLE, ctypes.POINTER(_OVERLAPPED))
_ReadFile = _sig(_k32, "ReadFile", _BOOL, _HANDLE, _LPVOID, _DWORD, ctypes.POINTER(_DWORD), ctypes.POINTER(_OVERLAPPED))
_WriteFile = _sig(_k32, "WriteFile", _BOOL, _HANDLE, _LPVOID, _DWORD, ctypes.POINTER(_DWORD), ctypes.POINTER(_OVERLAPPED))
_PeekNamedPipe = _sig(_k32, "PeekNamedPipe", _BOOL, _HANDLE, _LPVOID, _DWORD, ctypes.POINTER(_DWORD),
                      ctypes.POINTER(_DWORD), ctypes.POINTER(_DWORD))
_CloseHandle = _sig(_k32, "CloseHandle", _BOOL, _HANDLE)
_LocalFree = _sig(_k32, "LocalFree", _LPVOID, _LPVOID)
_GetCurrentProcess = _sig(_k32, "GetCurrentProcess", _HANDLE)
_GetLastError = _sig(_k32, "GetLastError", _DWORD)
_ConvertStringSecurityDescriptorToSecurityDescriptorW = _sig(
    _adv, "ConvertStringSecurityDescriptorToSecurityDescriptorW", _BOOL, wintypes.LPCWSTR, _DWORD,
    ctypes.POINTER(_LPVOID), ctypes.POINTER(_DWORD))
_GetSecurityInfo = _sig(_adv, "GetSecurityInfo", _DWORD, _HANDLE, ctypes.c_int, _DWORD, ctypes.POINTER(_LPVOID),
                        ctypes.POINTER(_LPVOID), ctypes.POINTER(_LPVOID), ctypes.POINTER(_LPVOID), ctypes.POINTER(_LPVOID))
_ConvertSecurityDescriptorToStringSecurityDescriptorW = _sig(
    _adv, "ConvertSecurityDescriptorToStringSecurityDescriptorW", _BOOL, _LPVOID, _DWORD, _DWORD,
    ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(wintypes.ULONG))
_OpenProcessToken = _sig(_adv, "OpenProcessToken", _BOOL, _HANDLE, _DWORD, ctypes.POINTER(_HANDLE))
_GetTokenInformation = _sig(_adv, "GetTokenInformation", _BOOL, _HANDLE, ctypes.c_int, _LPVOID, _DWORD, ctypes.POINTER(_DWORD))
_ConvertSidToStringSidW = _sig(_adv, "ConvertSidToStringSidW", _BOOL, _LPVOID, ctypes.POINTER(wintypes.LPWSTR))


def _milliseconds(timeout):
    if timeout is None:
        return _INFINITE
    return max(0, min(0xFFFFFFFE, int(timeout * 1000)))


def current_user_sid():
    """The SID text of the account running this process, from its access token."""
    token = _HANDLE()
    if not _OpenProcessToken(_GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = _DWORD(0)
        _GetTokenInformation(token, _TokenUser, None, 0, ctypes.byref(size))
        if not size.value:
            raise ctypes.WinError(ctypes.get_last_error())
        buffer = ctypes.create_string_buffer(size.value)
        if not _GetTokenInformation(token, _TokenUser, buffer, size.value, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        text = wintypes.LPWSTR()
        if not _ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return text.value
        finally:
            _LocalFree(text)
    finally:
        _CloseHandle(token)


def pipe_name_for(path):
    """The pipe a controller, engine or reader-key endpoint at `path` uses.

    It is derived from the endpoint's absolute path under VC_HOME (normalised for Windows), so
    sessions and private homes get different pipes and every process computes the same name.
    """
    normal = os.path.normcase(os.path.abspath(path))
    digest = hashlib.sha256(normal.encode("utf-8")).hexdigest()[:32]
    return "\\\\.\\pipe\\voice-companion-" + digest


def _security_descriptor():
    sddl = "D:P(A;;GA;;;SY)(A;;GA;;;%s)" % current_user_sid()
    descriptor = _LPVOID()
    if not _ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, _SDDL_REVISION_1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    return descriptor


def _overlapped_io(handle, starter, timeout):
    """Run an overlapped read/write/connect starter. Return (True, bytes) or (False, error code).

    Raises socket.timeout when the operation did not finish in `timeout`, after cancelling it.
    """
    event = _CreateEventW(None, True, False, None)
    if not event:
        raise ctypes.WinError(ctypes.get_last_error())
    overlapped = _OVERLAPPED()
    overlapped.hEvent = event
    moved = _DWORD(0)
    try:
        if starter(ctypes.byref(overlapped), ctypes.byref(moved)):
            return True, moved.value
        error = ctypes.get_last_error()
        if error != _ERROR_IO_PENDING:
            return False, error
        waited = _WaitForSingleObject(event, _milliseconds(timeout))
        if waited == _WAIT_TIMEOUT:
            _CancelIoEx(handle, ctypes.byref(overlapped))
            _GetOverlappedResult(handle, ctypes.byref(overlapped), ctypes.byref(moved), True)
            raise socket.timeout("timed out")
        if waited != _WAIT_OBJECT_0:
            raise ctypes.WinError(ctypes.get_last_error())
        if not _GetOverlappedResult(handle, ctypes.byref(overlapped), ctypes.byref(moved), False):
            return False, ctypes.get_last_error()
        return True, moved.value
    finally:
        _CloseHandle(event)


class NamedPipeConn:
    """One connected end of a byte or message pipe, with socket-like calls."""

    def __init__(self, handle, timeout=None):
        self.handle = handle
        self.timeout = timeout
        self.closed = False

    def settimeout(self, timeout):
        self.timeout = timeout

    def gettimeout(self):
        return self.timeout

    def sendall(self, data):
        if self.closed:
            raise OSError(errno.EBADF, "pipe is closed")
        view = memoryview(data)
        while view:
            piece = bytes(view[:65536])
            buffer = ctypes.create_string_buffer(piece, len(piece))
            ok, moved = _overlapped_io(
                self.handle,
                lambda ov, count: _WriteFile(self.handle, buffer, len(piece), count, ov),
                self.timeout)
            if not ok:
                if moved in _EOF_ERRORS:
                    raise BrokenPipeError(errno.EPIPE, "pipe is closed")
                raise ctypes.WinError(moved)
            if not moved:
                raise BrokenPipeError(errno.EPIPE, "nothing was written")
            view = view[moved:]

    def recv(self, size):
        if self.closed:
            return b""
        if size <= 0:
            return b""
        buffer = ctypes.create_string_buffer(size)
        ok, moved = _overlapped_io(
            self.handle,
            lambda ov, count: _ReadFile(self.handle, buffer, size, count, ov),
            self.timeout)
        if not ok:
            if moved in _EOF_ERRORS:
                return b""
            if moved == _ERROR_MORE_DATA:
                return buffer.raw
            raise ctypes.WinError(moved)
        return buffer.raw[:moved]

    def recvfrom(self, size):
        return self.recv(size), None

    def is_closed(self):
        """True when the other end has closed this pipe (or this end is closed)."""
        if self.closed:
            return True
        available = _DWORD(0)
        if _PeekNamedPipe(self.handle, None, 0, None, ctypes.byref(available), None):
            return False
        return ctypes.get_last_error() in _EOF_ERRORS + (6,)  # 6: ERROR_INVALID_HANDLE

    def close(self):
        if not self.closed:
            self.closed = True
            _CloseHandle(self.handle)


class NamedPipeServer:
    """Listening pipe; each accept hands out the connected instance and a new listener waits."""

    def __init__(self, path, message=False):
        self.path = path
        self.name = pipe_name_for(path)
        self.message = message
        self.handle = None
        self._pending = None
        self._closed = False
        self._lock = threading.Lock()

    def _make_instance(self, first):
        descriptor = _security_descriptor()
        attributes = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), descriptor, False)
        access = _PIPE_ACCESS_DUPLEX | _FILE_FLAG_OVERLAPPED | (_FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
        mode = ((_PIPE_TYPE_MESSAGE | _PIPE_READMODE_MESSAGE) if self.message else (_PIPE_TYPE_BYTE | _PIPE_READMODE_BYTE))
        mode |= _PIPE_WAIT | _PIPE_REJECT_REMOTE_CLIENTS
        try:
            handle = _CreateNamedPipeW(self.name, access, mode, _PIPE_UNLIMITED_INSTANCES,
                                       65536, 65536, 0, ctypes.byref(attributes))
            if handle == _INVALID_HANDLE_VALUE or handle is None:
                error = ctypes.get_last_error()
                if error in (_ERROR_ACCESS_DENIED, _ERROR_PIPE_BUSY) and first and os.path.exists(self.name):
                    raise FileExistsError(errno.EEXIST, "pipe already exists", self.name)
                raise ctypes.WinError(error)
            return handle
        finally:
            _LocalFree(descriptor)

    def _begin_connect(self, handle):
        event = _CreateEventW(None, True, False, None)
        if not event:
            raise ctypes.WinError(ctypes.get_last_error())
        overlapped = _OVERLAPPED()
        overlapped.hEvent = event
        if _ConnectNamedPipe(handle, ctypes.byref(overlapped)):
            return {"event": event, "overlapped": overlapped, "ready": True}
        error = ctypes.get_last_error()
        if error in (_ERROR_PIPE_CONNECTED, _ERROR_NO_DATA):
            return {"event": event, "overlapped": overlapped, "ready": True}
        if error == _ERROR_IO_PENDING:
            return {"event": event, "overlapped": overlapped, "ready": False}
        _CloseHandle(event)
        raise ctypes.WinError(error)

    def bind(self):
        self.handle = self._make_instance(True)
        try:
            self._pending = self._begin_connect(self.handle)
        except Exception:
            _CloseHandle(self.handle)
            self.handle = None
            raise
        return self

    def setblocking(self, flag):
        return None

    def listen(self, backlog=None):
        return None

    def accept(self, timeout=None):
        if self._closed:
            raise OSError(errno.EBADF, "pipe is closed")
        pending = self._pending
        if pending["ready"]:
            error = 0
        else:
            waited = _WaitForSingleObject(pending["event"], _milliseconds(timeout))
            if waited == _WAIT_TIMEOUT:
                return None
            if waited != _WAIT_OBJECT_0:
                raise ctypes.WinError(ctypes.get_last_error())
            moved = _DWORD(0)
            if not _GetOverlappedResult(self.handle, ctypes.byref(pending["overlapped"]), ctypes.byref(moved), False):
                error = ctypes.get_last_error()
            else:
                error = 0
        _CloseHandle(pending["event"])
        accepted = self.handle
        if error and error not in (_ERROR_PIPE_CONNECTED, _ERROR_NO_DATA):
            self.handle = None
            _CloseHandle(accepted)
            self.handle = self._make_instance(False)
            self._pending = self._begin_connect(self.handle)
            if error in (_ERROR_BROKEN_PIPE, _ERROR_PIPE_NOT_CONNECTED, _ERROR_OPERATION_ABORTED):
                return self.accept(max(0.0, timeout) if timeout is not None else None)
            raise ctypes.WinError(error)
        # A new listening instance exists before the connection is handed out: the server is
        # ready for the next caller even while this one is being answered.
        self.handle = self._make_instance(False)
        self._pending = self._begin_connect(self.handle)
        return NamedPipeConn(accepted, None)

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            pending, self._pending, handle = self._pending, None, self.handle
            self.handle = None
        if pending is not None:
            if not pending["ready"]:
                _CancelIoEx(handle, ctypes.byref(pending["overlapped"]))
                # CancelIoEx only asks for cancellation. The kernel still owns the OVERLAPPED
                # and the event until the connect completes as cancelled; waiting here keeps
                # them, and handle, alive until then. Closing them at once could let a delayed
                # completion write into freed memory on a busy runner (a native crash in tests
                # that open and close reader-key pipes quickly).
                moved = _DWORD(0)
                _GetOverlappedResult(handle, ctypes.byref(pending["overlapped"]), ctypes.byref(moved), True)
            _CloseHandle(pending["event"])
        if handle is not None:
            _CloseHandle(handle)


def connect(pipe_name, timeout=2.0):
    """Open the client end of a pipe, waiting for an instance to become free."""
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        handle = _CreateFileW(pipe_name, _GENERIC_READ | _GENERIC_WRITE, 0, None, _OPEN_EXISTING,
                              _FILE_FLAG_OVERLAPPED, None)
        if handle != _INVALID_HANDLE_VALUE and handle is not None:
            return NamedPipeConn(handle, timeout)
        error = ctypes.get_last_error()
        if error == _ERROR_PIPE_BUSY:
            remaining = 0 if deadline is None else max(0, int((deadline - time.monotonic()) * 1000))
            if deadline is not None and remaining <= 0:
                raise TimeoutError(errno.ETIMEDOUT, "the pipe is busy", pipe_name)
            _WaitNamedPipeW(pipe_name, remaining if deadline is not None else 100)
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError(errno.ETIMEDOUT, "the pipe is busy", pipe_name)
            continue
        if error == _ERROR_FILE_NOT_FOUND:
            raise FileNotFoundError(errno.ENOENT, "the pipe does not exist", pipe_name)
        raise ctypes.WinError(error)


def dacl_sids(pipe_name, timeout=2.0):
    """The trustee SID strings of a pipe's DACL, read back from Windows with GetSecurityInfo.

    The ACL's ACCESS_ALLOWED/DENIED ACEs are walked as binary structures and each SID is
    converted with ConvertSidToStringSidW. Asking Windows to turn the whole descriptor into
    SDDL would abbreviate well-known trustees (the built-in Administrator becomes "LA",
    SYSTEM becomes "SY"); a SID string is what compares with the account's own SID.
    """
    deadline = time.monotonic() + timeout
    while True:
        handle = _CreateFileW(pipe_name, _GENERIC_READ | _READ_CONTROL, 0, None, _OPEN_EXISTING, 0, None)
        if handle != _INVALID_HANDLE_VALUE and handle is not None:
            break
        error = ctypes.get_last_error()
        if error != _ERROR_PIPE_BUSY or time.monotonic() >= deadline:
            raise ctypes.WinError(error)
        _WaitNamedPipeW(pipe_name, 50)
    dacl = _LPVOID()
    descriptor = _LPVOID()
    try:
        error = _GetSecurityInfo(handle, _SE_KERNEL_OBJECT, _DACL_SECURITY_INFORMATION, None, None,
                                 ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if error:
            raise ctypes.WinError(error)
        if not dacl.value:
            return []
        base = ctypes.cast(dacl, ctypes.POINTER(ctypes.c_ubyte))
        count = base[4] | (base[5] << 8)
        offset = 8  # sizeof(ACL)
        trustees = []
        for _index in range(count):
            ace_type = base[offset]
            size = base[offset + 2] | (base[offset + 3] << 8)
            if size < 8:
                break
            if ace_type in (0, 1):  # ACCESS_ALLOWED_ACE_TYPE, ACCESS_DENIED_ACE_TYPE
                sid = ctypes.c_void_p(dacl.value + offset + 8)  # ACE_HEADER (4) + Mask (4)
                text = wintypes.LPWSTR()
                if not _ConvertSidToStringSidW(sid, ctypes.byref(text)):
                    raise ctypes.WinError(ctypes.get_last_error())
                try:
                    trustees.append(text.value)
                finally:
                    _LocalFree(text)
            offset += size
        return trustees
    finally:
        if descriptor.value:
            _LocalFree(descriptor)
        _CloseHandle(handle)


class PipeDatagram:
    """A message pipe used where Unix has a datagram socket: reader keys handed to a bridge."""

    def __init__(self):
        self.receiver = None
        self.timeout = None

    def bind(self, path):
        self.receiver = PipeDatagramReceiver(path)
        self.receiver.start()

    def setblocking(self, flag):
        return None

    def settimeout(self, timeout):
        self.timeout = timeout

    def gettimeout(self):
        return self.timeout

    def fileno(self):
        return -1

    def recv(self, size):
        return self.recvfrom(size)[0]

    def recvfrom(self, size):
        wait = self.timeout if self.timeout is not None else 0.25
        try:
            return self.receiver.recvfrom(size, wait=wait if wait > 0 else 0.0)
        except BlockingIOError:
            if self.timeout is not None and self.timeout > 0:
                raise socket.timeout("timed out")
            raise

    def wait_ready(self, timeout):
        return self.receiver.wait_ready(timeout)

    def close(self):
        if self.receiver is not None:
            self.receiver.close()
            self.receiver = None


class PipeDatagramReceiver:
    """Serve each key message apart; a silent client never holds the receiving loop."""

    def __init__(self, path):
        self.server = NamedPipeServer(path, message=True)
        self.queue = []
        self.cond = threading.Condition()
        self.running = False
        self.thread = None

    def start(self):
        self.server.bind()
        self.running = True
        self.thread = threading.Thread(target=self._serve, name="vc-key-pipe", daemon=True)
        self.thread.start()

    def _serve(self):
        while self.running:
            try:
                conn = self.server.accept(0.2)
            except OSError:
                break
            if conn is None:
                continue
            try:
                conn.settimeout(0.5)
                data = conn.recv(65536)
                if data:
                    with self.cond:
                        self.queue.append(data)
                        self.cond.notify_all()
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def recvfrom(self, size, wait=0.25):
        # The receiver runs in its own thread: a sender's WriteFile returning does not mean the
        # message has been moved from the pipe into our queue yet. Give that hand-off a moment,
        # as recvfrom on a Unix datagram socket would already have the message queued.
        deadline = time.monotonic() + wait
        with self.cond:
            while not self.queue and self.running:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.cond.wait(left)
            if not self.queue:
                raise BlockingIOError(errno.EAGAIN, "no key waiting")
            return self.queue.pop(0)[:size], None

    def wait_ready(self, timeout):
        deadline = time.monotonic() + timeout
        with self.cond:
            while not self.queue and self.running:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self.cond.wait(left)
            return bool(self.queue)

    def close(self):
        self.running = False
        with self.cond:
            self.cond.notify_all()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(1.0)
        self.server.close()


def send_message(pipe_name, data, timeout=1.0):
    """Send one framed message on a fresh client connection, then close it."""
    conn = connect(pipe_name, timeout=timeout)
    try:
        conn.settimeout(timeout)
        conn.sendall(data)
    finally:
        conn.close()
