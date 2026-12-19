#!/usr/bin/env python3
"""Global keyboard shortcuts on Windows: RegisterHotKey, and the message that says one was pressed.

The Windows key helper (media_windows.py) owns seven shortcuts, one for each thing the voice's
keys do on the Mac and in the Ubuntu app:

    Ctrl+Alt+Shift+R        Play/pause; twice quickly: Stop
    Ctrl+Alt+Shift+Period   Stop
    Ctrl+Alt+Shift+Left     Previous sentence; twice quickly: the paragraph before
    Ctrl+Alt+Shift+Right    Next sentence; twice quickly: the paragraph after
    Ctrl+Alt+Shift+Up       Faster
    Ctrl+Alt+Shift+Down     Slower
    Ctrl+Alt+Shift+V        The voice off, and on again

Why Ctrl+Alt+Shift, when the Mac's keys are Control-Option and the Ubuntu app's are
Control+Super? The Mac's Control-Option is Control+Alt on Windows, but Windows and the programs
people run there already hold too much of that set for our keys to be reliable:

- Ctrl+Alt+Del and Ctrl+Alt+Tab are Windows's own. Alt+R and Alt+Shift+R are the NVIDIA App's
  overlay on this PC, and while that overlay runs RegisterHotKey refuses Ctrl+Alt+R as well
  (error 1409). Play cannot be a key the owner's own PC refuses.
- Ctrl+Win+Left and Ctrl+Win+Right switch virtual desktops (Windows's own), and Win+Alt+R is
  the Xbox Game Bar's record key; Win+Shift+arrows move windows between screens.
- Ctrl+Shift is free for registering, but it is how every app is told to reload a page, inspect
  it, paste plain text or select by word: taking it would break those everywhere. That is the
  same reason the Ubuntu app did not take Shift+Alt.
- Ctrl+Alt+Shift holds none of the eight keys in Microsoft's list of Windows 11 default
  shortcuts, and on this PC all seven registered (and a synthetic Ctrl+Alt+Shift+R reached the
  helper as WM_HOTKEY; tests/test_windows_keys.py presses it again). It is the Mac's
  Control-Option set with Shift added; the Windows app's Show Controls takes the eighth key,
  Ctrl+Alt+Shift+C, which is free for it.

`RegisterHotKey` registers a key for this thread; `WM_HOTKEY` arrives on the thread's own
message queue, which the helper drains with `PeekMessage` in its loop (drain() here). Nothing
is installed, hooked or left behind: a shortcut is let go when the helper exits, and the
helper holds the same single-instance lock as the Mac and Linux ones.

Standard library and ctypes only.
"""
import ctypes
import sys

PLAY = "play"
STOP = "stop"
PREVIOUS = "previous"
NEXT = "next"
FASTER = "faster"
SLOWER = "slower"
SWITCH = "switch"
ACTIONS = (PLAY, STOP, PREVIOUS, NEXT, FASTER, SLOWER, SWITCH)

# Windows virtual-key codes. The letters are positions, the same on every keyboard layout.
KEYCODES = {
    PLAY: 0x52,      # R
    SWITCH: 0x56,    # V
    STOP: 0xBE,      # VK_OEM_PERIOD, the period key
    PREVIOUS: 0x25,  # VK_LEFT
    NEXT: 0x27,      # VK_RIGHT
    FASTER: 0x26,    # VK_UP
    SLOWER: 0x28,    # VK_DOWN
}
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000  # holding a key down is one press, as a media key is
MODIFIERS = MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT

SHORTCUTS = {
    PLAY: "Ctrl+Alt+Shift+R",
    STOP: "Ctrl+Alt+Shift+Period",
    PREVIOUS: "Ctrl+Alt+Shift+Left Arrow",
    NEXT: "Ctrl+Alt+Shift+Right Arrow",
    FASTER: "Ctrl+Alt+Shift+Up Arrow",
    SLOWER: "Ctrl+Alt+Shift+Down Arrow",
    SWITCH: "Ctrl+Alt+Shift+V",
}
# The keys' names as the Mac app's Keys and Shortcuts table has them.
ACTIONS_IN_WORDS = {
    PLAY: "Play/Pause",
    STOP: "Stop",
    PREVIOUS: "Previous Sentence",
    NEXT: "Next Sentence",
    FASTER: "Faster",
    SLOWER: "Slower",
    SWITCH: "Voice On or Off",
}

WM_HOTKEY = 0x0312
PM_REMOVE = 0x0001

if sys.platform == "win32":
    from ctypes import wintypes

    class MSG(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
                    ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", wintypes.POINT)]
else:  # imported on macOS and Linux only by tests; nothing here registers a key there
    MSG = None


def summary():
    """One line for `vc doctor`: the modifier, then each key and what it does."""
    keys = ", ".join("%s %s" % (SHORTCUTS[name].rsplit("+", 1)[-1], ACTIONS_IN_WORDS[name]) for name in ACTIONS)
    return "Ctrl+Alt+Shift with %s" % keys


def _user32():
    """The user32 functions used here, or None where Windows hot keys do not exist."""
    if sys.platform != "win32":
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
    user32.RegisterHotKey.restype = ctypes.c_int
    user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.UnregisterHotKey.restype = ctypes.c_int
    user32.PeekMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
    user32.PeekMessageW.restype = ctypes.c_int
    return user32


def _last_error(user32):
    value = getattr(user32, "last_error", None)  # a stand-in in a test says what RegisterHotKey reported
    if value is not None:
        return int(value)
    try:
        return int(ctypes.get_last_error())
    except Exception:
        return 0


def refusal(status):
    """What a refused registration's error number means in words: 1409 is another program's key."""
    if status == 1409:
        return "another program holds it"
    return "error %s" % status


class HotKeys:
    """The seven shortcuts, registered for the calling thread.

    `register()` returns the names that took. A shortcut another program already holds (or
    Windows refuses) is left with `errors[name]`, and the rest are registered. `press(name)`
    is what a press does and what tests call too.
    """

    def __init__(self, on_press, user32=None):
        self.on_press = on_press
        self._given = user32  # a stand-in in a test; None asks Windows
        self.user32 = None
        self.ids = {}
        self.taken = []
        self.errors = {}

    def name_for(self, number):
        for name, value in self.ids.items():
            if value == number:
                return name
        return None

    def register(self):
        user32 = self._given if self._given is not None else _user32()
        self.user32 = user32
        self.taken, self.errors = [], {}
        if user32 is None:
            return []
        for number, name in enumerate(ACTIONS, 1):
            self.ids[name] = number
            try:
                ok = user32.RegisterHotKey(None, number, MODIFIERS, KEYCODES[name])
            except Exception:  # a registration that raises is a key not taken, never a helper that dies
                ok = False
            if ok:
                self.taken.append(name)
            else:
                self.errors[name] = _last_error(user32)
        return list(self.taken)

    def retry(self):
        """Ask again for the shortcuts a program held at registration, and return the names taken over.

        The helper calls this every couple of seconds: a Windows app that owns the same keys while
        it runs lets them go when it closes, and the helper then has them without a restart.
        """
        if self.user32 is None or not self.errors:
            return []
        returned = []
        for name in list(self.errors):
            try:
                ok = self.user32.RegisterHotKey(None, self.ids[name], MODIFIERS, KEYCODES[name])
            except Exception:
                ok = False
            if ok:
                self.errors.pop(name, None)
                self.taken.append(name)
                returned.append(name)
            else:
                self.errors[name] = _last_error(self.user32)
        return returned

    def unregister(self):
        """Let go of the shortcuts that took. Safe to call twice, or after a failed registration."""
        if self.user32 is None:
            return
        for name in self.taken:
            try:
                self.user32.UnregisterHotKey(None, self.ids[name])
            except Exception:
                pass
        self.taken = []

    def press(self, name):
        """What a press of one shortcut does. The message loop calls this; tests call it too."""
        self.on_press(name)


def drain(hotkeys):
    """The hotkey presses waiting on this thread's message queue, as action names, oldest first.

    PeekMessage takes each message off the queue and returns at once; other messages of the thread
    are left for whoever made a window for them (the helper has none). A stand-in user32 in a test
    has no queue and gets none.
    """
    user32 = hotkeys.user32
    if user32 is None or MSG is None or not hasattr(user32, "PeekMessageW"):
        return []
    names = []
    message = MSG()
    while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, PM_REMOVE):
        if message.message == WM_HOTKEY:
            name = hotkeys.name_for(int(message.wParam))
            if name is not None:
                names.append(name)
    return names
