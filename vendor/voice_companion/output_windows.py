"""The default Windows playback endpoint, through ctypes and no extra package.

Windows Core Audio gives every endpoint an ID that stays with the hardware. The engine uses
it to notice the user changing the default output while a reading is going on. Querying it
is independent of PortAudio's device list, which is only read again after a move is noticed.
Nothing here runs on macOS or Linux; when Windows cannot answer, None means "cannot tell".
"""
import ctypes
import threading
import uuid
from ctypes import wintypes

_ole32 = ctypes.WinDLL("ole32", use_last_error=True)
_HRESULT = ctypes.c_long
_CLSID_MMDeviceEnumerator = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
_IID_IMMDeviceEnumerator = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
_CLSCTX_ALL = 23
_COINIT_APARTMENTTHREADED = 0x2
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106
_S_OK = 0
_S_FALSE = 1
_eRender = 0
_eConsole = 0


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid(text):
    value = uuid.UUID(text)
    result = _GUID()
    result.Data1 = value.time_low
    result.Data2 = value.time_mid
    result.Data3 = value.time_hi_version
    for index, byte in enumerate(value.bytes[8:]):
        result.Data4[index] = byte
    return result


_CLSID = _guid(_CLSID_MMDeviceEnumerator)
_IID = _guid(_IID_IMMDeviceEnumerator)

_CoInitializeEx = _ole32.CoInitializeEx
_CoInitializeEx.restype = _HRESULT
_CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
_CoCreateInstance = _ole32.CoCreateInstance
_CoCreateInstance.restype = _HRESULT
_CoCreateInstance.argtypes = [ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD,
                               ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
_CoTaskMemFree = _ole32.CoTaskMemFree
_CoTaskMemFree.restype = None
_CoTaskMemFree.argtypes = [ctypes.c_void_p]
_CoUninitialize = _ole32.CoUninitialize
_CoUninitialize.restype = None
_CoUninitialize.argtypes = []

_local = threading.local()  # COM is initialized once for each thread that asks (main and watcher)


def _com_ready():
    if getattr(_local, "ready", False):
        return True
    result = _CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
    if result not in (_S_OK, _S_FALSE, _RPC_E_CHANGED_MODE):
        return False
    _local.ready = True
    return True


def uninitialize_thread():
    """Let go of COM on a thread that is ending (the output watcher)."""
    if getattr(_local, "ready", False):
        _CoUninitialize()
        _local.ready = False


def _method(pointer, slot, restype, *argtypes):
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    prototype = ctypes.WINFUNCTYPE(restype, *argtypes)
    cell = table[slot]
    return prototype(getattr(cell, "value", cell))


def _release(pointer):
    _method(pointer, 2, wintypes.ULONG, ctypes.c_void_p)(pointer)


def default_output_id():
    """The Core Audio ID of the default playback endpoint, or None when it cannot be read."""
    if not _com_ready():
        return None
    enumerator = ctypes.c_void_p()
    try:
        result = _CoCreateInstance(ctypes.byref(_CLSID), None, _CLSCTX_ALL, ctypes.byref(_IID),
                                   ctypes.byref(enumerator))
        if result < 0 or not enumerator.value:
            return None
        device = ctypes.c_void_p()
        result = _method(enumerator, 4, _HRESULT, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                         ctypes.POINTER(ctypes.c_void_p))(enumerator, _eRender, _eConsole, ctypes.byref(device))
        if result < 0 or not device.value:
            return None
        try:
            text = ctypes.c_void_p()
            result = _method(device, 5, _HRESULT, ctypes.c_void_p,
                             ctypes.POINTER(ctypes.c_void_p))(device, ctypes.byref(text))
            if result < 0 or not text.value:
                return None
            try:
                return ctypes.wstring_at(text.value)
            finally:
                _CoTaskMemFree(text)
        finally:
            _release(device)
    except Exception:
        return None
    finally:
        if enumerator.value:
            _release(enumerator)
