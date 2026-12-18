#!/usr/bin/env python3
"""The programs that started a hook, as Windows tells them.

macOS and Linux have `ps` (see places.chain and command_output.agent_pid). Windows has no `ps`, but its
Toolhelp snapshot lists every process with its parent and its program file; ctypes, from the standard
library, reads it. Nothing here is used on macOS or Linux: their walks are as they were.

Only program names, parents and process numbers are read, never arguments.
"""
import os

MAX_DEPTH = 40
SHELLS = ("sh", "bash", "zsh", "dash", "fish", "cmd", "powershell", "pwsh")


def _snapshot():
    """{pid: (ppid, program file name)} for this machine, or {} when there is no snapshot to read."""
    if os.name != "nt":
        return {}
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    try:
        snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    except OSError:
        return {}
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return {}
    table = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            table[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), str(entry.szExeFile))
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return table


def _plain(name):
    """A program's name without the `.exe` Windows puts at the end, so that names read as on the other systems."""
    name = (name or "").strip()
    return name[:-4] if name.lower().endswith(".exe") else name


def parent_names(pid=None, depth=MAX_DEPTH):
    """What the process list says of the parents of `pid` (this process's parent by default), nearest first."""
    table = _snapshot()
    current = os.getppid() if pid is None else int(pid)
    said, seen = [], set()
    while current > 1 and current in table and current not in seen and len(said) < depth:
        seen.add(current)
        parent, program = table[current]
        said.append(_plain(program))
        current = parent
    return said


def first_non_shell(start, shells=SHELLS, depth=8):
    """The number of the first parent of `start` that is not a shell, or None when none is found."""
    table = _snapshot()
    known = {name.lower() for name in shells}
    current = int(start or 0)
    for _ in range(depth):
        if current <= 1 or current not in table:
            return None
        parent, program = table[current]
        if _plain(program).lower() not in known:
            return current
        current = parent
    return None
