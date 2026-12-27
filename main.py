"""Use a Samsung Gear VR Controller as a mouse or remote."""

import argparse
import asyncio
import logging
import logging.handlers
import math
import sys
import time
from contextlib import nullcontext
from pathlib import Path

from bleak.exc import BleakError

from gearvr import ble
from gearvr.decode import BUTTONS, Packet, decode
from gearvr.idle import IdleTimer, LastUse

# Next to main.py, or to AirGear.exe in the built app.
APP_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).parent
DEFAULT_CONFIG = APP_DIR / "config.toml"
LOG_FILE = APP_DIR / "airgear.log"
log_file = logging.getLogger("gearvr.session")
status_listeners = []  # called with each message, such as the tray's status line
LOW_BATTERY_COLOR = "#d0342c"
LOW_BATTERY_REPEAT = 3600  # seconds between warnings


def say(message: str) -> None:
    """Print a message and also keep it in the log file."""
    print(message)
    log_file.info(message)
    for listener in status_listeners:
        listener(message)


async def run_scan(args) -> int:
    print(f"Scanning for {args.timeout:g} s. Press a button on the controller to wake it.")
    found = await ble.scan(args.timeout)
    for f in found:
        signal = f"{f.rssi} dBm" if f.rssi is not None else "not advertising"
        notes = ["paired"] * f.paired + ["<-- controller"] * f.is_controller
        print(f"{f.device.address}  {signal:>15}  {f.device.name or '(no name)'}  {' '.join(notes)}")
    if any(f.is_controller for f in found):
        return 0
    print("\nNo controller found. Hold Home for a few seconds until its light blinks, then retry.")
    return 1


def describe(p: Packet) -> str:
    touch = "touch   -   - " if p.touch is None else f"touch {p.touch[0]:3d} {p.touch[1]:3d} "
    accel = " ".join(f"{v:6.1f}" for v in p.imu[0].accel)
    gyro = " ".join(f"{v:6.2f}" for v in p.imu[0].gyro)
    pressed = " ".join(n for n in BUTTONS if n in p.buttons) or "-"
    return f"{touch}| accel {accel} | gyro {gyro} | {p.temperature} C | buttons: {pressed}"


class Dumper:
    """Prints packets and keeps the totals shown at the end."""

    def __init__(self, print_all: bool):
        self.print_all = print_all
        self.count = 0
        self.first = self.last = 0.0
        self.printed = 0.0
        self.buttons: frozenset[str] = frozenset()
        self.presses = dict.fromkeys(BUTTONS, 0)
        self.touches: list[tuple[int, int]] = []

    def __call__(self, data: bytes) -> None:
        now = time.monotonic()
        self.first = self.first or now
        self.last = now
        self.count += 1
        try:
            packet = decode(data)
        except ValueError as e:
            print(f"{data.hex(' ')}\n  not decoded: {e}")
            return

        changed = packet.buttons != self.buttons
        for name in packet.buttons - self.buttons:
            self.presses[name] += 1
        self.buttons = packet.buttons
        if packet.touch:
            self.touches.append(packet.touch)

        # About 5 lines a second is readable; button changes are never skipped.
        if self.print_all or changed or now - self.printed >= 0.2:
            self.printed = now
            print(f"{data.hex(' ')}\n  {describe(packet)}")

    def summary(self) -> str:
        if not self.count:
            return "No packets received."
        seconds = self.last - self.first
        rate = f"{(self.count - 1) / seconds:.0f} per second" if seconds else "single packet"
        lines = [f"{self.count} packets, {rate}"]
        lines += [f"  {name:<12} pressed {n}x" for name, n in self.presses.items()]
        if self.touches:
            xs, ys = zip(*self.touches)
            lines.append(f"  touchpad     x {min(xs)}-{max(xs)}, y {min(ys)}-{max(ys)}")
        else:
            lines.append("  touchpad     never touched")
        return "\n".join(lines)


async def run_dump(args) -> int:
    dumper = Dumper(args.all)
    print("Press each button and swipe the touchpad. Ctrl+C to stop.")
    try:
        return await use_controller(args, dumper)
    finally:
        print("\n" + dumper.summary())


async def run_remote(args) -> int:
    # Imported here because pynput needs a desktop, and --scan and --dump do not.
    from gearvr import config, tray
    from gearvr.label import Label
    from gearvr.laser import Laser
    from gearvr.mapper import Mapper, Output

    path = args.config or (DEFAULT_CONFIG if DEFAULT_CONFIG.exists() else None)
    try:
        settings = config.load(path)
        if args.profile:
            if args.profile not in settings["profiles"]:
                raise config.ConfigError(
                    f"no profile {args.profile!r}, there is: {', '.join(settings['profiles'])}"
                )
            settings["profile"] = args.profile
    except config.ConfigError as e:
        return complain(f"Config error: {e}")
    label = Label(settings["label"]["seconds"])
    if tray.already_running():
        label.show("AirGear is already running", "#555555")
        return complain("The app is already running. Look for its icon by the clock.")

    tray.move_old_autostart()
    laser = Laser(settings["laser"]["color"], settings["laser"]["size"])
    icon = None

    def show_change(name: str, color: str) -> None:
        say(f"Now: {name}")
        if icon:
            icon.update(profile=name)
        if settings["label"]["show"]:
            label.show(name, color)

    try:
        mapper = Mapper(settings, Output(laser), show_change)
    except config.ConfigError as e:
        return complain(f"Config error: {e}")

    loop, task = asyncio.get_running_loop(), asyncio.current_task()
    warn_below = settings["battery"]["warn_below"]
    if settings["tray"]["show"]:
        try:
            colors = {name: p["color"] for name, p in settings["profiles"].items()}
            icon = tray.Tray(colors, lambda name: loop.call_soon_threadsafe(mapper.set_profile, name),
                             lambda: loop.call_soon_threadsafe(task.cancel), warn_below)
            icon.update(profile=mapper.profile)
            status_listeners.append(lambda message: icon.update(status=message))
        except Exception as e:  # no tray on this desktop: carry on without it
            logging.warning("No tray icon: %s", e)

    warned = -math.inf

    def on_battery(level: int) -> None:
        nonlocal warned
        if icon:
            icon.update(battery=level)
        if level < warn_below and time.monotonic() - warned > LOW_BATTERY_REPEAT:
            warned = time.monotonic()
            say(f"Controller battery low: {level}%")
            label.show(f"Controller battery low: {level}%", LOW_BATTERY_COLOR)

    last_use = LastUse(time.monotonic())
    idle = IdleTimer(last_use, settings["battery"]["idle_minutes"] * 60)

    def on_data(data: bytes) -> None:
        try:
            packet = decode(data)
        except ValueError as e:
            logging.debug("Skipped a packet: %s", e)
            return
        now = time.monotonic()
        last_use.update(packet, now)
        mapper.handle(packet, now)

    stop = "Quit in the tray menu" if icon else "Ctrl+C"
    say(f"Settings: {path or 'defaults'}. Profile: {mapper.profile}. {stop} to stop.")
    try:
        return await use_controller(args, on_data, mapper.release_all, idle, on_battery)
    finally:
        mapper.release_all()
        label.close()
        laser.close()
        if icon:
            icon.close()


def complain(message: str) -> int:
    """Report a problem that stops the app. Without a console, the log file has it."""
    print(message, file=sys.stderr)
    log_file.info(message)
    return 1


async def use_controller(args, on_data, on_lost=lambda: None, idle=None,
                         on_battery=lambda level: None) -> int:
    say("Looking for the controller. Press a button on it to wake it.")
    device = await ble.find_controller(args.address, args.timeout)
    if device is None:
        say("Controller not found. Try --scan.")
        return 1
    with open(args.save, "w", encoding="utf-8") if args.save else nullcontext() as file:
        receive = recorder(file, on_data) if file else on_data
        try:
            async with asyncio.timeout(args.seconds):
                await stay_connected(device, receive, on_lost, args.timeout, idle, on_battery)
        except TimeoutError:
            pass  # --seconds is up
    return 0


def recorder(file, on_data):
    """Write each packet to the file as "seconds hex", then pass it on."""
    start = time.monotonic()

    def receive(data: bytes) -> None:
        file.write(f"{time.monotonic() - start:.3f} {data.hex()}\n")
        on_data(data)

    return receive


async def stay_connected(device, on_data, on_lost, timeout: float,
                         idle: IdleTimer | None, on_battery=lambda level: None) -> None:
    """Connect, and reconnect whenever the connection is lost, until cancelled.
    With an idle timer, also disconnect while the controller is not used."""
    problem = None  # the last one printed, so a sleeping controller is reported once
    while True:
        resting = False
        try:
            async with ble.Controller(device, on_data, timeout, on_battery) as controller:
                say(f"Connected to {device.name}.")
                problem = None
                if idle:
                    resting = await idle.wait(controller.disconnected)
                else:
                    await controller.disconnected.wait()
            if idle and not resting:
                log_file.info("Connection lost %.1f minutes after the controller was last used.",
                              (time.monotonic() - idle.last_use.time) / 60)
            new_problem = "Connection lost. Press a button on the controller if it went to sleep."
        except TimeoutError:
            new_problem = "No answer yet. Press a button on the controller to wake it."
        except (BleakError, OSError) as e:
            new_problem = f"Connection failed, retrying: {e}"
        on_lost()
        if resting:
            rest = idle.next_rest()
            say("Disconnected the unused controller to save its batteries. "
                f"Connecting again is possible in {rest / 60:.0f} min.")
            problem = None
            await asyncio.sleep(rest)
            continue
        if new_problem != problem:
            say(new_problem)
            problem = new_problem
        await asyncio.sleep(1)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--scan", action="store_true", help="list nearby and paired BLE devices")
    action.add_argument("--dump", action="store_true", help="print raw and decoded packets live")
    parser.add_argument("--config", type=Path, metavar="FILE",
                        help="settings file (default: config.toml next to main.py, if it exists)")
    parser.add_argument("--profile", help="start with this profile")
    parser.add_argument("--address", help="connect to this device (as shown by --scan)")
    parser.add_argument("--timeout", type=float, metavar="S",
                        help="seconds to scan or wait for a connection (default: 8 / 30)")
    parser.add_argument("--seconds", type=float, metavar="S", help="stop after this long")
    parser.add_argument("--save", metavar="FILE", help="also write every raw packet to FILE as hex")
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug logging")
    dump = parser.add_argument_group("with --dump")
    dump.add_argument("--all", action="store_true", help="print every packet, not about 5 a second")
    args = parser.parse_args()
    if args.timeout is None:
        args.timeout = 8 if args.scan else 30
    return args


def main() -> int:
    if sys.argv[1:2] == ["--child"]:  # the built exe starting its label or laser
        from gearvr import child
        child.run(sys.argv[2], sys.argv[3:])
        return 0
    args = parse_args()
    # Started with pythonw.exe, as by "Start with Windows", there is no console.
    console = [logging.StreamHandler()] if sys.stderr else [logging.NullHandler()]
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, handlers=console,
                        format="%(asctime)s %(levelname)s: %(message)s", datefmt="%H:%M:%S")
    # Everything shown while connecting, with the date and time, to look at later.
    keep = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=1,
                                                encoding="utf-8")
    keep.setLevel(logging.INFO)
    keep.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    logging.getLogger().addHandler(keep)
    log_file.propagate = False  # say() has printed it already
    log_file.addHandler(keep)
    log_file.setLevel(logging.INFO)
    try:
        run = run_scan if args.scan else run_dump if args.dump else run_remote
        return asyncio.run(run(args))
    except (KeyboardInterrupt, asyncio.CancelledError):  # Ctrl+C, or Quit in the tray menu
        return 0
    except (BleakError, OSError) as e:
        return complain(f"Bluetooth error: {e}")
    except Exception:
        log_file.exception("The app stopped because of an error")  # no console in the exe
        raise


if __name__ == "__main__":
    sys.exit(main())
