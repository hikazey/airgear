"""Show a small coloured label on screen for a moment.

It runs as a separate process (python -m gearvr.label TEXT COLOR SECONDS), so its
window loop cannot hold up the Bluetooth connection.
"""

import subprocess
import sys
from pathlib import Path

from gearvr import child


class Label:
    def __init__(self, seconds: float):
        self._seconds = seconds
        self._process: subprocess.Popen | None = None

    def show(self, text: str, color: str) -> None:
        self.close()
        # Its own process group or session, so Ctrl+C in the terminal is not sent to it.
        options = (
            {"creationflags": subprocess.CREATE_NO_WINDOW}
            if sys.platform == "win32"
            else {"start_new_session": True}
        )
        self._process = subprocess.Popen(
            child.command("gearvr.label", text, color, str(self._seconds)),
            cwd=Path(__file__).parent.parent,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **options,
        )

    def close(self) -> None:
        if self._process:
            if self._process.poll() is None:
                self._process.terminate()
            self._process.wait()
            self._process = None


def text_color(background: str) -> str:
    """Black or white, whichever is easier to read on the background."""
    red, green, blue = (int(background[i:i + 2], 16) for i in (1, 3, 5))
    return "black" if 0.299 * red + 0.587 * green + 0.114 * blue > 150 else "white"


def show_windows(text: str, color: str, seconds: float) -> None:
    """A plain Win32 window. Tk always activates its first window, which would take
    the focus away from whatever is being typed in or presented."""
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

    class Paint(ctypes.Structure):
        _fields_ = [("dc", w.HDC), ("erase", w.BOOL), ("area", w.RECT), ("restore", w.BOOL),
                    ("update", w.BOOL), ("reserved", ctypes.c_byte * 32)]

    def declare(function, returns, *arguments):
        function.restype, function.argtypes = returns, arguments
        return function

    pointer = ctypes.POINTER
    get_dc = declare(user32.GetDC, w.HDC, w.HWND)
    release_dc = declare(user32.ReleaseDC, ctypes.c_int, w.HWND, w.HDC)
    select = declare(gdi32.SelectObject, w.HGDIOBJ, w.HDC, w.HGDIOBJ)
    create_font = declare(gdi32.CreateFontW, w.HFONT, *[ctypes.c_int] * 5,
                          *[w.DWORD] * 8, w.LPCWSTR)
    create_brush = declare(gdi32.CreateSolidBrush, w.HBRUSH, w.COLORREF)
    set_text_color = declare(gdi32.SetTextColor, w.COLORREF, w.HDC, w.COLORREF)
    set_background = declare(gdi32.SetBkMode, ctypes.c_int, w.HDC, ctypes.c_int)
    draw_text = declare(user32.DrawTextW, ctypes.c_int, w.HDC, w.LPCWSTR, ctypes.c_int,
                        pointer(w.RECT), w.UINT)
    begin_paint = declare(user32.BeginPaint, w.HDC, w.HWND, pointer(Paint))
    end_paint = declare(user32.EndPaint, w.BOOL, w.HWND, pointer(Paint))
    client_area = declare(user32.GetClientRect, w.BOOL, w.HWND, pointer(w.RECT))
    default = declare(user32.DefWindowProcW, result, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    create = declare(user32.CreateWindowExW, w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                     *[ctypes.c_int] * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
    set_alpha = declare(user32.SetLayeredWindowAttributes, w.BOOL, w.HWND, w.COLORREF,
                        w.BYTE, w.DWORD)
    show = declare(user32.ShowWindow, w.BOOL, w.HWND, ctypes.c_int)
    set_timer = declare(user32.SetTimer, ctypes.c_size_t, w.HWND, ctypes.c_size_t, w.UINT,
                        w.LPVOID)

    WM_DESTROY, WM_PAINT, WM_TIMER = 0x02, 0x0F, 0x113
    CENTERED, MEASURE = 0x01 | 0x04 | 0x20, 0x20 | 0x400
    # Layered, click-through, always on top, not in the taskbar, never activated.
    EXTENDED_STYLE = 0x80000 | 0x20 | 0x08 | 0x80 | 0x08000000
    POPUP, OPAQUENESS, SHOW_WITHOUT_ACTIVATING = 0x80000000, 0x02, 4

    user32.SetProcessDPIAware()  # sharp text on scaled screens
    dc = get_dc(None)
    dpi = gdi32.GetDeviceCaps(w.HDC(dc), 90)
    font = create_font(-20 * dpi // 72, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
    select(dc, font)
    size = w.RECT()
    draw_text(dc, text, -1, ctypes.byref(size), MEASURE)
    release_dc(None, dc)
    width, height = size.right + 72 * dpi // 96, size.bottom + 28 * dpi // 96

    def handle(window, message, wparam, lparam):
        if message == WM_PAINT:
            paint, area = Paint(), w.RECT()
            dc = begin_paint(window, ctypes.byref(paint))
            client_area(window, ctypes.byref(area))
            select(dc, font)
            set_background(dc, 1)  # keep the window's colour behind the letters
            set_text_color(dc, 0 if text_color(color) == "black" else 0xFFFFFF)
            draw_text(dc, text, -1, ctypes.byref(area), CENTERED)
            end_paint(window, ctypes.byref(paint))
            return 0
        if message in (WM_TIMER, WM_DESTROY):
            user32.PostQuitMessage(0)
            return 0
        return default(window, message, wparam, lparam)

    red, green, blue = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    window_class = WindowClass(
        proc=window_proc(handle), class_name="GearVRLabel",
        background=create_brush(red | green << 8 | blue << 16),
    )
    user32.RegisterClassW(ctypes.byref(window_class))
    x = (user32.GetSystemMetrics(0) - width) // 2
    y = user32.GetSystemMetrics(1) * 85 // 100 - height
    window = create(EXTENDED_STYLE, "GearVRLabel", text, POPUP, x, y, width, height,
                    None, None, None, None)
    set_alpha(window, 0, 230, OPAQUENESS)
    show(window, SHOW_WITHOUT_ACTIVATING)
    set_timer(window, 1, int(seconds * 1000), None)
    message = w.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        user32.DispatchMessageW(ctypes.byref(message))


def show_tk(text: str, color: str, seconds: float) -> None:
    import tkinter

    root = tkinter.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.9)
    tkinter.Label(root, text=text, bg=color, fg=text_color(color),
                  font=("Helvetica", 20, "bold"), padx=36, pady=14).pack()
    root.update_idletasks()
    x = (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2
    y = int(root.winfo_screenheight() * 0.85) - root.winfo_reqheight()
    root.geometry(f"+{x}+{y}")
    root.after(int(seconds * 1000), root.destroy)
    root.mainloop()


def main(args: list[str]) -> None:
    show = show_windows if sys.platform == "win32" else show_tk
    show(args[0], args[1], float(args[2]))


if __name__ == "__main__":
    main(sys.argv[1:])
