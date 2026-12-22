"""A laser pointer dot that follows the controller.

It runs as a separate process (python -m gearvr.laser COLOR SIZE) and reads commands
from stdin: "show", "hide" and "move DX DY" in screen pixels. A process of its own
keeps its window loop away from the Bluetooth connection. Windows only.
"""

import subprocess
import sys
import threading
from pathlib import Path

from gearvr import child


class Laser:
    def __init__(self, color: str, size: int):
        self._command = child.command("gearvr.laser", color, str(size))
        self._process: subprocess.Popen | None = None
        self._left_over = [0.0, 0.0]

    def _send(self, line: str) -> None:
        if sys.platform != "win32":
            return
        if self._process is None or self._process.poll() is not None:
            self._process = subprocess.Popen(
                self._command, cwd=Path(__file__).parent.parent, stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        try:
            self._process.stdin.write(line + "\n")
            self._process.stdin.flush()
        except OSError:
            self._process = None

    def show(self) -> None:
        self._left_over = [0.0, 0.0]
        self._send("show")

    def hide(self) -> None:
        self._send("hide")

    def move(self, dx: float, dy: float) -> None:
        dx, dy = dx + self._left_over[0], dy + self._left_over[1]
        whole = int(dx), int(dy)
        self._left_over = [dx - whole[0], dy - whole[1]]
        if any(whole):
            self._send(f"move {whole[0]} {whole[1]}")

    def close(self) -> None:
        if self._process:
            if self._process.poll() is None:
                self._process.terminate()
            self._process.wait()
            self._process = None


def run(color: str, size: int) -> None:
    import ctypes
    from ctypes import wintypes as w

    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    result = ctypes.c_ssize_t
    window_proc = ctypes.WINFUNCTYPE(result, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class WindowClass(ctypes.Structure):
        _fields_ = [("style", w.UINT), ("proc", window_proc), ("class_extra", ctypes.c_int),
                    ("window_extra", ctypes.c_int), ("instance", w.HINSTANCE),
                    ("icon", w.HICON), ("cursor", w.HANDLE), ("background", w.HBRUSH),
                    ("menu_name", w.LPCWSTR), ("class_name", w.LPCWSTR)]

    def declare(function, returns, *arguments):
        function.restype, function.argtypes = returns, arguments
        return function

    default = declare(user32.DefWindowProcW, result, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    create = declare(user32.CreateWindowExW, w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                     *[ctypes.c_int] * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
    set_alpha = declare(user32.SetLayeredWindowAttributes, w.BOOL, w.HWND, w.COLORREF,
                        w.BYTE, w.DWORD)
    set_region = declare(user32.SetWindowRgn, ctypes.c_int, w.HWND, w.HRGN, w.BOOL)
    ellipse = declare(gdi32.CreateEllipticRgn, w.HRGN, *[ctypes.c_int] * 4)
    show = declare(user32.ShowWindow, w.BOOL, w.HWND, ctypes.c_int)
    place = declare(user32.SetWindowPos, w.BOOL, w.HWND, w.HWND, *[ctypes.c_int] * 4, w.UINT)
    set_timer = declare(user32.SetTimer, ctypes.c_size_t, w.HWND, ctypes.c_size_t, w.UINT,
                        w.LPVOID)
    cursor = declare(user32.GetCursorPos, w.BOOL, ctypes.POINTER(w.POINT))
    metric = declare(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)

    WM_DESTROY, WM_TIMER = 0x02, 0x113
    # Layered, click-through, always on top, not in the taskbar, never activated.
    EXTENDED_STYLE = 0x80000 | 0x20 | 0x08 | 0x80 | 0x08000000
    POPUP, OPAQUENESS, SHOW_WITHOUT_ACTIVATING, HIDE = 0x80000000, 0x02, 4, 0
    TOPMOST = w.HWND(-1)
    KEEP_SIZE, NO_ACTIVATE = 0x01, 0x10

    user32.SetProcessDPIAware()  # so the dot and the cursor use the same pixels
    dc = user32.GetDC(None)
    size = size * gdi32.GetDeviceCaps(w.HDC(dc), 88) // 96
    user32.ReleaseDC(None, dc)

    state = {"visible": False, "x": 0, "y": 0, "shown": False, "done": False}
    lock = threading.Lock()

    def read_commands() -> None:
        for line in sys.stdin:
            word, *numbers = line.split()
            with lock:
                if word == "show" and not state["visible"]:
                    point = w.POINT()
                    cursor(ctypes.byref(point))
                    state.update(visible=True, x=point.x, y=point.y)
                elif word == "hide":
                    state["visible"] = False
                elif word == "move" and len(numbers) == 2:
                    left, top = metric(76), metric(77)  # the whole desktop, all screens
                    right, bottom = left + metric(78) - 1, top + metric(79) - 1
                    state["x"] = min(max(state["x"] + int(numbers[0]), left), right)
                    state["y"] = min(max(state["y"] + int(numbers[1]), top), bottom)
        state["done"] = True  # the app has closed

    def handle(window, message, wparam, lparam):
        if message == WM_TIMER:
            with lock:
                visible, x, y = state["visible"], state["x"], state["y"]
            if state["done"]:
                user32.PostQuitMessage(0)
            elif visible:
                place(window, TOPMOST, x - size // 2, y - size // 2, 0, 0,
                      KEEP_SIZE | NO_ACTIVATE)
                if not state["shown"]:
                    show(window, SHOW_WITHOUT_ACTIVATING)
            elif state["shown"]:
                show(window, HIDE)
            state["shown"] = visible
            return 0
        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return default(window, message, wparam, lparam)

    red, green, blue = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    window_class = WindowClass(
        proc=window_proc(handle), class_name="GearVRLaser",
        background=gdi32.CreateSolidBrush(red | green << 8 | blue << 16),
    )
    user32.RegisterClassW(ctypes.byref(window_class))
    window = create(EXTENDED_STYLE, "GearVRLaser", "laser", POPUP, 0, 0, size, size,
                    None, None, None, None)
    set_region(window, ellipse(0, 0, size + 1, size + 1), True)
    set_alpha(window, 0, 220, OPAQUENESS)
    set_timer(window, 1, 8, None)
    threading.Thread(target=read_commands, daemon=True).start()
    message = w.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        user32.DispatchMessageW(ctypes.byref(message))


def main(args: list[str]) -> None:
    run(args[0], int(args[1]))


if __name__ == "__main__":
    main(sys.argv[1:])
