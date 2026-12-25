"""Whether a program is recording from a microphone. Windows only.

Read from the audio sessions Windows keeps for each recording device, which opens no
microphone itself.
"""

import ctypes
import logging
import sys
import uuid
from ctypes import wintypes

log = logging.getLogger(__name__)

ENUMERATOR_CLASS = "bcde0395-e52f-467c-8e3d-c4579291692e"
ENUMERATOR = "a95664d2-9614-4f35-a746-de8db63617e6"
SESSION_MANAGER = "77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f"
SESSION_CONTROL = "bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"
CAPTURE, ACTIVE_DEVICE, ACTIVE_SESSION, EVERYWHERE = 1, 1, 1, 23


def process_name(pid: int) -> str:
    """The program's file name in lower case, such as "claude.exe", or ""."""
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    process = kernel32.OpenProcess(0x1000, False, pid)  # to ask for its name only
    if not process:
        return ""
    path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    found = kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
    kernel32.CloseHandle(process)
    return path.value.rsplit("\\", 1)[-1].lower() if found else ""


def _guid(text: str):
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


def _call(this, index: int, types: list, *args) -> None:
    """Call a COM object's method by its place in the table. Raises OSError."""
    table = ctypes.cast(this, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    method = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(table[index])
    method(this, *args)


def _get(this, index: int, types: list, *args) -> ctypes.c_void_p:
    """Call a method whose last argument returns another object."""
    result = ctypes.c_void_p()
    out = ctypes.POINTER(ctypes.c_void_p)
    _call(this, index, [*types, out], *args, ctypes.byref(result))
    return result


def _release(this) -> None:
    table = ctypes.cast(this, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(this)


def _count(this) -> int:
    count = ctypes.c_int()
    _call(this, 3, [ctypes.POINTER(ctypes.c_int)], ctypes.byref(count))
    return count.value


def capture_sessions() -> list[tuple[str, bool]]:
    """(program, recording now) for every session on every recording device."""
    ole32 = ctypes.OleDLL("ole32")
    try:
        ole32.CoInitializeEx(None, 0)  # multithreaded, as Bluetooth needs
    except OSError:
        pass  # this thread has COM already
    enumerator = ctypes.c_void_p()
    ole32.CoCreateInstance(_guid(ENUMERATOR_CLASS), None, EVERYWHERE, _guid(ENUMERATOR),
                           ctypes.byref(enumerator))
    found, opened = [], [enumerator]
    try:
        devices = _get(enumerator, 3, [ctypes.c_int, wintypes.DWORD], CAPTURE, ACTIVE_DEVICE)
        opened.append(devices)
        count = ctypes.c_uint()
        _call(devices, 3, [ctypes.POINTER(ctypes.c_uint)], ctypes.byref(count))
        for i in range(count.value):
            device = _get(devices, 4, [ctypes.c_uint], i)
            opened.append(device)
            manager = _get(device, 3, [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p],
                           _guid(SESSION_MANAGER), EVERYWHERE, None)
            opened.append(manager)
            sessions = _get(manager, 5, [])
            opened.append(sessions)
            for j in range(_count(sessions)):
                session = _get(sessions, 4, [ctypes.c_int], j)
                opened.append(session)
                control = _get(session, 0, [ctypes.c_void_p], _guid(SESSION_CONTROL))
                opened.append(control)
                state, pid = ctypes.c_int(), wintypes.DWORD()
                _call(control, 3, [ctypes.POINTER(ctypes.c_int)], ctypes.byref(state))
                try:
                    _call(control, 14, [ctypes.POINTER(wintypes.DWORD)], ctypes.byref(pid))
                except OSError:
                    continue  # shared by several programs
                found.append((process_name(pid.value), state.value == ACTIVE_SESSION))
    finally:
        for thing in reversed(opened):
            _release(thing)
    return found


def recording(program: str) -> bool | None:
    """True or False, or None if that cannot be told."""
    if sys.platform != "win32":
        return None
    try:
        return any(active for name, active in capture_sessions() if name == program)
    except OSError as e:
        log.debug("Cannot read the microphone's sessions: %s", e)
        return None
