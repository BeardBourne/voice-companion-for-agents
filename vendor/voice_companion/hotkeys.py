#!/usr/bin/env python3
"""Global keyboard shortcuts of the media helper: ⌃⌥R is the Play key, ⌃⌥V the switch.

The media Play key reaches whichever app macOS last made Now Playing, so after music or a
video played, Play goes there and not to Voice Companion. These shortcuts are registered on
the helper's own application event target (Carbon hot keys), so a press always comes here
whatever owns the media key.

⌃⌥R runs exactly what the media Play/Pause key runs: `on_press("play")`, which the helper
answers with its single/double press logic (a single press pauses, continues, or starts a
reading; two quick presses stop). ⌃⌥V, `on_press("switch")`, turns the whole engine on or off.
A press is handled on the application's run loop, the same thread as the media commands.
"""
import ctypes
import sys

PLAY = "play"
SWITCH = "switch"
# Hardware key codes: kVK_ANSI_R and kVK_ANSI_V, the same positions on every keyboard layout.
KEYCODES = {PLAY: 0x0F, SWITCH: 0x09}
# controlKey | optionKey (Carbon modifier masks).
MODIFIERS = 0x1000 | 0x0800
SHORTCUTS = {PLAY: "Control-Option-R", SWITCH: "Control-Option-V"}


def _fourcc(text):
    return int.from_bytes(text.encode("ascii"), "big")


_EVENT_CLASS_KEYBOARD = _fourcc("keyb")  # kEventClassKeyboard
_EVENT_HOT_KEY_PRESSED = 5  # kEventHotKeyPressed
_PARAM_DIRECT = _fourcc("----")  # kEventParamDirectObject
_TYPE_HOT_KEY_ID = _fourcc("hkid")  # typeEventHotKeyID
_SIGNATURE = _fourcc("vcky")  # tells our hot keys from any other Carbon user's


class EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


def _carbon():
    """Carbon.framework, or None where its hot keys do not exist (anything but macOS)."""
    if sys.platform != "darwin":
        return None
    carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
    carbon.InstallEventHandler.restype = ctypes.c_int32
    carbon.InstallEventHandler.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(EventTypeSpec),
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    carbon.RegisterEventHotKey.restype = ctypes.c_int32
    carbon.RegisterEventHotKey.argtypes = [
        ctypes.c_uint32, ctypes.c_uint32, EventHotKeyID, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p)]
    carbon.GetEventParameter.restype = ctypes.c_int32
    carbon.GetEventParameter.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    return carbon


class HotKeys:
    """The helper's shortcuts, registered on its running application (which the helper is).

    `register()` returns the names that took. A shortcut another program already holds is left
    with `errors[name]` (Carbon's eventHotKeyExistsErr, -9878), and the rest are registered.
    """

    def __init__(self, on_press):
        self.on_press = on_press
        self.carbon = None
        self.handler = None  # kept: the C callback is freed when this object goes
        self.handle = None
        self.refs = {}
        self.errors = {}

    def register(self):
        carbon = _carbon()
        if carbon is None:
            return []
        self.carbon = carbon
        callback_type = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)

        def callback(_call, event, _data):
            hot = EventHotKeyID()
            size = ctypes.c_uint32(0)
            status = carbon.GetEventParameter(event, _PARAM_DIRECT, _TYPE_HOT_KEY_ID, None,
                                              ctypes.sizeof(hot), ctypes.byref(size), ctypes.byref(hot))
            if status == 0 and hot.signature == _SIGNATURE:
                self.press(PLAY if hot.id == 1 else SWITCH)
            return 0

        self.handler = callback_type(callback)
        spec = EventTypeSpec(_EVENT_CLASS_KEYBOARD, _EVENT_HOT_KEY_PRESSED)
        handle = ctypes.c_void_p()
        target = carbon.GetApplicationEventTarget()
        if carbon.InstallEventHandler(target, ctypes.cast(self.handler, ctypes.c_void_p), 1,
                                      ctypes.byref(spec), None, ctypes.byref(handle)) != 0:
            return []
        self.handle = handle
        taken = []
        for number, name in enumerate((PLAY, SWITCH), 1):
            ref = ctypes.c_void_p()
            status = carbon.RegisterEventHotKey(KEYCODES[name], MODIFIERS,
                                                EventHotKeyID(_SIGNATURE, number), target, 0,
                                                ctypes.byref(ref))
            if status == 0:
                self.refs[name] = ref
                taken.append(name)
            else:
                self.errors[name] = status
        return taken

    def press(self, name):
        """What a press of one shortcut does. The event handler calls this; tests call it too."""
        self.on_press(name)
