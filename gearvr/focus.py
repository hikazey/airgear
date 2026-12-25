"""Bring a program's window to the front for a moment, then go back. Windows only."""

import ctypes
import sys
import time
from collections.abc import Callable
from ctypes import wintypes

from . import mic

SETTLE = 0.08  # seconds a window needs to be ready for keys, and to take them
TIMEOUT = 0.5  # the longest a window is given to come to the front
RESTORE, MINIMIZE, OWNER = 9, 6, 4
MOUSE_INPUT = 0


def _user32():
    user32 = ctypes.WinDLL("user32")
    for name in ("GetForegroundWindow", "GetWindow"):
        getattr(user32, name).restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    for name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow", "GetWindowTextLengthW"):
        getattr(user32, name).argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    return user32


def _program(user32, window) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    return mic.process_name(pid.value)


def _find(user32, program: str):
    """That program's main window that was in front most recently, or None."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(window, _):
        if (user32.IsWindowVisible(window) and not user32.GetWindow(window, OWNER)
                and user32.GetWindowTextLengthW(window) and _program(user32, window) == program):
            found.append(window)
            return False
        return True

    user32.EnumWindows(look, 0)  # from the front to the back
    return found[0] if found else None


def _bring(user32, window) -> bool:
    """Bring a window to the front, and say whether it got there."""
    if user32.IsIconic(window):
        user32.ShowWindow(window, RESTORE)
    # Windows lets a program change the front window only just after it sent input, so
    # send a mouse movement of nothing.
    empty = (ctypes.c_byte * (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28))()
    ctypes.cast(empty, ctypes.POINTER(wintypes.DWORD))[0] = MOUSE_INPUT
    ctypes.cast(ctypes.byref(empty, ctypes.sizeof(ctypes.c_void_p) + 12),
                ctypes.POINTER(wintypes.DWORD))[0] = 1  # moved
    user32.SendInput(1, empty, len(empty))
    user32.SetForegroundWindow(window)
    until = time.monotonic() + TIMEOUT
    while user32.GetForegroundWindow() != window:
        if time.monotonic() > until:
            return False
        time.sleep(0.01)
    return True


def visit(program: str, act: Callable[[], None]) -> bool:
    """Run act with that program in front, then go back to what was there.

    False, without running it, if the program could not be brought to the front.
    """
    if sys.platform != "win32":
        return False
    user32 = _user32()
    before = user32.GetForegroundWindow()
    if before and _program(user32, before) == program:
        act()
        return True
    window = _find(user32, program)
    if not window:
        return False
    was_minimized = user32.IsIconic(window)
    there = _bring(user32, window)
    if there:
        time.sleep(SETTLE)
        act()
        time.sleep(SETTLE)
    if was_minimized:
        user32.ShowWindow(window, MINIMIZE)
    if before:
        _bring(user32, before)
    return there
