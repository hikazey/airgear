"""The icon by the clock, its menu, and starting with Windows."""

import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

MAIN = Path(__file__).parent.parent / "main.py"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "AirGear"
OLD_RUN_NAME = "Gear VR remote"  # before the app was renamed


def icon_image(color: str, low_battery: bool):
    """A ring in the profile's colour; red in the middle when the battery is low."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((4, 4, 60, 60), fill=color)
    draw.ellipse((18, 18, 46, 46), fill="#d0342c" if low_battery else "white")
    return image


class Tray:
    """Runs pystray in a thread of its own. The callbacks are called from that thread."""

    def __init__(self, profiles: dict[str, str], on_profile: Callable[[str], None],
                 on_quit: Callable[[], None], warn_below: int):
        import pystray

        self._colors = profiles  # name -> colour
        self._warn_below = warn_below
        self.profile = next(iter(profiles))
        self.battery: int | None = None
        self.status = "Starting"
        item, menu = pystray.MenuItem, pystray.Menu

        def choose(name):
            return lambda: on_profile(name)

        def chosen(name):
            return lambda _: self.profile == name

        self._icon = pystray.Icon(
            "airgear", icon_image("#555555", False), "AirGear",
            menu(
                item(lambda _: self.status, None, enabled=False),
                item(lambda _: f"Battery: {self.battery}%" if self.battery is not None
                     else "Battery: not known yet", None, enabled=False),
                menu.SEPARATOR,
                item("Profile", menu(*(item(name, choose(name), checked=chosen(name),
                                            radio=True) for name in profiles))),
                item("Start with Windows", lambda: set_autostart(not autostart()),
                     checked=lambda _: autostart(), visible=sys.platform == "win32"),
                menu.SEPARATOR,
                item("Quit", lambda: on_quit()),
            ),
        )
        threading.Thread(target=self._icon.run, daemon=True, name="tray").start()

    def update(self, profile: str | None = None, battery: int | None = None,
               status: str | None = None) -> None:
        if profile in self._colors:
            self.profile = profile
        if battery is not None:
            self.battery = battery
        if status:
            self.status = status
        low = self.battery is not None and self.battery < self._warn_below
        battery_text = f", battery {self.battery}%" if self.battery is not None else ""
        self._icon.icon = icon_image(self._colors[self.profile], low)
        # Windows cuts the tooltip off at 127 characters.
        self._icon.title = f"AirGear: {self.profile}{battery_text}\n{self.status}"[:127]
        self._icon.update_menu()

    def close(self) -> None:
        self._icon.stop()


def _command() -> str:
    """Starts the app without a console window."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw}" "{MAIN}"'


def move_old_autostart() -> None:
    """Start with Windows, if it was switched on under the app's old name."""
    if sys.platform != "win32":
        return
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
            winreg.QueryValueEx(key, OLD_RUN_NAME)
            winreg.DeleteValue(key, OLD_RUN_NAME)
    except OSError:
        return  # not there
    set_autostart(True)


def autostart() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, RUN_NAME)[0] == _command()
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if on:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, _command())
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass
    log.info("Start with Windows: %s", "on" if on else "off")


_instance = None  # kept open for as long as the app runs


def already_running() -> bool:
    """True if another copy of the app is running. Windows only; elsewhere False."""
    global _instance
    if sys.platform != "win32":
        return False
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    _instance = kernel32.CreateMutexW(None, False, "Local\\AirGear")
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
