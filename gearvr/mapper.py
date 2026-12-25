"""Turn decoded packets into mouse and keyboard actions."""

import logging
import math
import sys
from collections.abc import Callable

from pynput import keyboard, mouse

from . import mic
from .config import SWIPES, ConfigError
from .decode import BUTTONS, Packet
from .motion import Motion

PAD_RADIUS = 157  # the pad's centre is at (PAD_RADIUS, PAD_RADIUS)
EDGE_DECIDE = 10  # movement needed to tell a swipe along the rim from one across the pad
REST_SECONDS = 0.15  # a finger this long without movement has to pass the deadzone again
PACKET_SECONDS = 0.0144
SPEED_BLEND = 0.3  # share of each new speed reading, so acceleration builds up smoothly
SMOOTH_BELOW = 150  # touchpad units per second; smoothing fades out above this
MAX_ACCELERATED_SPEED = 3000  # touchpad units per second
CHORD_SECONDS = 0.12  # how far apart trigger and pad may be pressed to count as together
LASER = "laser"  # the action that shows the laser dot while held
DICTATE = "dictate"  # the action that types what you say while held
REPEAT = "repeat"  # "repeat:keys" presses them again and again while held
REPEAT_DELAY = 0.4  # seconds held before the second press
REPEAT_EVERY = 0.12  # and between the ones after it
CLAUDE = "claude.exe"
MIC_GAP = 0.3  # seconds; dictation is never started or stopped faster than this
MIC_POLL = 0.1  # between looks at the microphone
MIC_SETTLE = 2.0  # the longest Claude is given to open or close it
MIC_TRIES = 2  # key presses for one press or release of the button, at most
SEND_WAIT = 0.7  # seconds after talking before sending, for the last words to be typed
log = logging.getLogger("gearvr.session")  # kept in airgear.log


class Output:
    """The real mouse and keyboard."""

    def __init__(self, laser=None):
        self._mouse = mouse.Controller()
        self._keyboard = keyboard.Controller()
        self._laser = laser

    def move(self, dx: int, dy: int) -> None:
        self._mouse.move(dx, dy)

    def scroll(self, steps: int) -> None:
        self._mouse.scroll(0, steps)

    def press(self, key) -> None:
        (self._mouse if isinstance(key, mouse.Button) else self._keyboard).press(key)

    def release(self, key) -> None:
        (self._mouse if isinstance(key, mouse.Button) else self._keyboard).release(key)

    def laser(self, on: bool) -> None:
        if self._laser:
            self._laser.show() if on else self._laser.hide()

    def laser_move(self, dx: float, dy: float) -> None:
        if self._laser:
            self._laser.move(dx, dy)

    def focused_app(self) -> str:
        """The file name of the program in front, such as "claude.exe". Windows only."""
        if sys.platform != "win32":
            return ""
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
        return mic.process_name(pid.value)

    def mic_on(self, app: str) -> bool | None:
        """Whether that program is recording, or None if that cannot be told."""
        return mic.recording(app)


def parse_action(text: str) -> list:
    """The mouse button or keys to press for a config value, in order."""
    if text == "none":
        return []
    if text in (LASER, DICTATE):
        return [text]
    if text.startswith("repeat:"):
        return [REPEAT, *parse_action(text.removeprefix("repeat:"))]
    if text.startswith("mouse:"):
        name = text.removeprefix("mouse:")
        if name not in ("left", "right", "middle"):
            raise ConfigError(f"unknown mouse button in {text!r}")
        return [mouse.Button[name]]
    keys = []
    for name in text.split("+"):
        if name in keyboard.Key.__members__:
            keys.append(keyboard.Key[name])
        elif len(name) == 1:
            keys.append(keyboard.KeyCode.from_char(name.lower()))
        else:
            raise ConfigError(f"unknown key {name!r} in {text!r}")
    return keys


class AxisLock:
    """Keeps movement on one row, unless it clearly goes up or down.

    The direction is judged again after every `size` of movement, so going sideways
    returns to a fixed row. Thumbs swipe at a slant, so up to 35 degrees is sideways.
    """

    def __init__(self, size: float):
        self._size = size
        self.restart()

    def restart(self) -> None:
        self._x = self._y = 0.0
        self._free = False

    def vertical(self, dx: float, dy: float) -> float:
        """The part of dy to use."""
        self._x += dx
        self._y += dy
        across, along = abs(self._y), abs(self._x) * 0.7
        if max(across, along) >= self._size:
            self._free = across > along
            self._x = self._y = 0.0
        return dy if self._free else 0.0


class Mapper:
    """Feed it every packet. Call release_all() when packets stop arriving.

    With pad = "pointer" the controller is a touchpad or an air mouse. Pressing the
    trigger and the pad together switches between the two. Tapping the trigger holds
    the left mouse button down until the next tap, see [drag] in the settings.

    on_change is called with a name and a colour for the label when that changes, or
    when the profile does.
    """

    def __init__(self, config: dict, output,
                 on_change: Callable[[str, str], None] = lambda name, color: None):
        self._out = output
        self._on_change = on_change
        self._pointer = config["pointer"]
        self._air = config["air"]
        self._scroll = config["scroll"]
        self._switch = config["switch"]
        self._swipe_distance = config["swipe"]["distance"]
        self._pads = {name: p["pad"] for name, p in config["profiles"].items()}
        self._actions = {
            name: {key: parse_action(p.get(key, "none")) for key in (*BUTTONS, *SWIPES)}
            for name, p in config["profiles"].items()
        }
        self._hold_actions = {
            name: {b: parse_action(p[f"{b}_hold"]) for b in BUTTONS if f"{b}_hold" in p}
            for name, p in config["profiles"].items()
        }
        self._hold_seconds = config["hold"]["seconds"]
        self._claude_keys = parse_action(config["talk"]["claude_keys"])
        self._other_keys = parse_action(config["talk"]["other_keys"])
        self._send_keys = parse_action(config["talk"]["send_keys"])
        self._send_top = config["talk"]["send_top"]
        self._laser_config = config["laser"]
        self.profile = config["profile"]
        self._motion = Motion(self._air["smoothing"], self._air["steadiness"])
        self._colors = {name: p["color"] for name, p in config["profiles"].items()}
        self._in_air = False
        self._drag_config = config["drag"]
        self._drag = ""  # "mouse": holding the left button, "keys": adjusting by keyboard
        self._pad_lock, self._air_lock = AxisLock(20), AxisLock(1.5)
        # Dictation is one key that both starts and stops, so what is wanted is kept
        # apart from what was last asked for, and checked against the microphone.
        self._mic_want = self._mic_asked = False
        self._mic_pending = False  # there may still be a key to press
        self._mic_seen = False  # the microphone has been seen recording, so can be trusted
        self._mic_sent = self._mic_checked = -math.inf
        self._mic_tries = 0
        self._dictate_keys: list = []  # what started it, and so what stops it
        self._now = 0.0
        self._reset()

    def _reset(self) -> None:
        self._buttons: frozenset[str] = frozenset()
        self._held: dict[str, list] = {}  # button -> what it is holding down
        self._switch_since: float | None = None
        self._left_over = [0.0, 0.0]  # fractions of a pixel not moved yet
        self._scrolled = 0.0  # fractions of a scroll step
        self._click_turn: list[float] | None = None  # degrees turned since a pad click
        self._click_due: float | None = None  # when a pad click that may be a chord counts
        self._click_spot: tuple[int, int] | None = None  # where the pad was clicked
        self._tap_since: float | None = None  # when a tap of the drag button began
        self._hold_since: dict[str, float] = {}  # buttons that may still become a hold
        self._laser_button: str | None = None
        self._dictate_button: str | None = None
        self._repeats: dict[str, float] = {}  # button -> when to press its keys again
        self._talked_at = -math.inf
        self._send_due: float | None = None
        self._motion.restart()
        self._end_touch()

    def _end_touch(self) -> None:
        self._last: tuple[int, int] | None = None
        self._gesture = ""
        self._click_at: tuple[int, int] | None = None

    def release_all(self) -> None:
        self._drop_drag()
        for name in [*self._held, self._laser_button, self._dictate_button]:
            if name:
                self._release(name)
        # No more packets may come, so there is no waiting to stop the dictation.
        if self._mic_asked and self._may_send():
            self._tap_keys(self._dictate_keys)
            self._mic_asked = False
        self._mic_pending = False
        self._reset()

    def handle(self, packet: Packet, now: float) -> None:
        """now is in seconds, from any clock that only goes forward."""
        self._now = now
        for name in BUTTONS:  # fixed order, so simultaneous presses are predictable
            if name in packet.buttons - self._buttons:
                self._button_down(name, packet, now)
            elif name in self._buttons - packet.buttons:
                self._button_up(name, now)
        self._buttons = packet.buttons
        if self._click_spot is None and "touchpad" in packet.buttons:
            self._click_spot = packet.touch  # sometimes this arrives after the click
            if self._click_spot and self._talks("trigger"):
                self._click_now()
        if self._click_due is not None and now >= self._click_due:
            if not self._drag or self._click_spot:
                self._click_now()
        if self._switch_since is not None and (
            now - self._switch_since >= self._switch["hold_seconds"]
        ):
            self._switch_since = None
            self._next_profile()
        for name, since in list(self._hold_since.items()):
            if now - since >= self._hold_seconds:
                del self._hold_since[name]
                keys = self._hold_actions[self.profile][name]
                if keys == [DICTATE]:
                    self._start_dictation(name)
                else:
                    self._tap_keys(keys)

        for name, due in list(self._repeats.items()):
            if now >= due:
                self._repeats[name] = now + REPEAT_EVERY
                self._tap_keys(self._actions[self.profile][name])
        if self._mic_pending:
            self._sync_dictation()
        if self._send_due is not None and now >= self._send_due and not self._mic_pending:
            self._send_due = None
            self._tap_keys(self._send_keys)

        if packet.touch is None:
            self._end_touch()
        elif self._last is None:
            self._start_touch(packet.touch)
        else:
            self._continue_touch(packet.touch)

        # Always fed, so the gyro is calibrated before it is needed.
        right, down = self._motion.update(packet.imu)
        if self._laser_button:
            speed = self._laser_config["sensitivity"]
            self._out.laser_move(right * speed, down * speed)
        if self._in_air:
            self._move_air(right, down, packet)

    def set_profile(self, name: str) -> None:
        """Change to this profile, as if chosen with the switch button."""
        if name != self.profile:
            self.profile = name
            self._set_air(False)

    def _set_air(self, in_air: bool) -> None:
        self._stop_everything()
        self._in_air = in_air
        self._announce_mode()

    def _announce_mode(self) -> None:
        if self._in_air:
            self._on_change("air", self._air["color"])
        else:
            self._on_change(self.profile, self._colors[self.profile])

    def _stop_everything(self) -> None:
        self._drop_drag()
        self._tap_since = None
        self._hold_since.clear()
        self._repeats.clear()
        self._send_due = None
        for name in [*self._held, self._laser_button, self._dictate_button]:
            if name:
                self._release(name)
        self._gesture = "done"  # a finger already on the pad does nothing until lifted
        self._click_at = self._click_turn = self._click_due = None

    # Drag lock

    def _can_drag(self, name: str) -> bool:
        """The drag button only works while it has nothing else to do than scroll."""
        return (
            name == self._drag_config["button"]
            and self._pads[self.profile] == "pointer"
            and (self._only_scrolls(name) or not self._actions[self.profile][name])
        )

    def _toggle_drag(self) -> None:
        if self._drag:
            self._drop_drag()
            self._announce_mode()
            return
        self._out.press(mouse.Button.left)
        self._drag = "mouse"
        self._pad_lock.restart()
        self._air_lock.restart()
        self._on_change("drag", self._drag_config["color"])

    def _drop_drag(self) -> None:
        if self._drag == "mouse":
            self._out.release(mouse.Button.left)
        self._drag = ""

    def _drag_click(self) -> None:
        """A pad click during a drag: the centre ends it, the edges adjust the selected
        text by one letter or line."""
        if not self._click_spot:
            return
        x, y = self._click_spot[0] - PAD_RADIUS, self._click_spot[1] - PAD_RADIUS
        if math.hypot(x, y) < self._drag_config["edge"]:
            self._toggle_drag()
            return
        if self._drag == "mouse":
            self._drop_drag()
            self._drag = "keys"
        if abs(x) > abs(y):
            arrow = keyboard.Key.right if x > 0 else keyboard.Key.left
        else:
            arrow = keyboard.Key.down if y > 0 else keyboard.Key.up
        self._out.press(keyboard.Key.shift)
        self._out.press(arrow)
        self._out.release(arrow)
        self._out.release(keyboard.Key.shift)

    # Buttons

    def _only_scrolls(self, name: str) -> bool:
        return (
            self._scroll["method"] == "hold"
            and name == self._scroll["hold_button"]
            and self._pads[self.profile] == "pointer"
            and not self._talks(name)
        )

    def _talks(self, name: str) -> bool:
        return self._actions[self.profile].get(name) == [DICTATE]

    def _scroll_held(self) -> bool:
        button = self._scroll["hold_button"]
        return (
            self._scroll["method"] == "hold"
            and button in self._buttons
            and not self._talks(button)
        )

    def _button_down(self, name: str, packet: Packet, now: float) -> None:
        if name == "touchpad":
            self._click_at = packet.touch
            self._click_turn = [0.0, 0.0]
            self._click_spot = packet.touch
        # Not while the trigger talks: a pad click then must not end it.
        if self._pads[self.profile] == "pointer" and not self._talks("trigger"):
            together = {"trigger", "touchpad"} <= packet.buttons
            if together and (name == "touchpad" or name == "trigger" and self._click_due):
                self._set_air(not self._in_air)
                return
            if name == "touchpad":
                self._click_due = now + CHORD_SECONDS
                return
        if name == "touchpad" and self._talks("trigger") and self._send_keys:
            self._click_due = now + CHORD_SECONDS  # until it is known where it was pressed
            if self._click_spot:
                self._click_now()
            return
        self._tap_since = None  # another button spoils a tap
        if self._can_drag(name) and packet.buttons == {name}:
            self._tap_since = now
            self._scrolled = 0.0
        if name == self._switch["button"]:
            self._switch_since = now  # tap or hold? decided later
        elif name in self._hold_actions[self.profile]:
            self._hold_since[name] = now  # the same, for a hold action
        elif not self._only_scrolls(name):
            self._press(name)

    def _sends(self) -> bool:
        """Whether this pad press is one on its top, which sends instead of clicking."""
        return (
            bool(self._send_keys)
            and self._talks("trigger")
            and self._click_spot is not None
            and self._click_spot[1] < self._send_top
        )

    def _click_now(self) -> None:
        """Press the pad's button if that was still waiting for the trigger."""
        if self._click_due is not None:
            self._click_due = None
            if self._sends():
                if not self._dictate_button:  # never halfway through talking
                    self._send_due = max(self._now, self._talked_at + SEND_WAIT)
            elif self._drag:
                self._drag_click()
            else:
                self._press("touchpad")

    def _button_up(self, name: str, now: float) -> None:
        if self._tap_since is not None and self._can_drag(name):
            if now - self._tap_since <= self._drag_config["tap_seconds"]:
                self._toggle_drag()
            self._tap_since = None
        if name == "touchpad":
            self._click_at = None
            self._click_turn = None
            self._click_now()
        if name == self._switch["button"]:
            if self._switch_since is not None:
                self._switch_since = None
                self._tap(name)
        elif name in self._hold_since:
            del self._hold_since[name]
            self._tap(name)
        else:
            self._release(name)

    def _press(self, name: str) -> None:
        keys = self._actions[self.profile][name]
        if keys == [LASER]:
            if not self._laser_button:
                self._laser_button = name
                self._out.laser(True)
            return
        if keys == [DICTATE]:
            self._start_dictation(name)
            return
        if keys[:1] == [REPEAT]:
            self._repeats[name] = self._now + REPEAT_DELAY
            self._tap_keys(keys)
            return
        self._held[name] = keys
        for key in keys:
            self._out.press(key)

    def _release(self, name: str) -> None:
        self._repeats.pop(name, None)
        if name == self._laser_button:
            self._laser_button = None
            self._out.laser(False)
        if name == self._dictate_button:
            self._dictate_button = None
            self._stop_dictation()
        for key in reversed(self._held.pop(name, [])):
            self._out.release(key)

    def _tap(self, name: str) -> None:
        self._tap_keys(self._actions[self.profile][name])

    def _tap_keys(self, keys: list) -> None:
        if keys in ([LASER], [DICTATE]):
            return  # these only work while a button is held
        if keys[:1] == [REPEAT]:
            keys = keys[1:]
        for key in keys:
            self._out.press(key)
        for key in reversed(keys):
            self._out.release(key)

    def _start_dictation(self, name: str) -> None:
        if self._dictate_button:
            return
        self._dictate_button = name
        self._send_due = None
        self._tap_since = None  # no longer a tap, however long tap_seconds is
        keys = self._claude_keys if self._out.focused_app() == CLAUDE else self._other_keys
        if keys != self._dictate_keys:
            self._dictate_keys, self._mic_asked = keys, False
        self._want_dictation(True)

    def _stop_dictation(self) -> None:
        self._want_dictation(False)
        self._talked_at = self._now

    def _want_dictation(self, on: bool) -> None:
        self._mic_want, self._mic_pending, self._mic_tries = on, True, 0
        self._mic_checked = -math.inf
        self._sync_dictation()

    def _may_send(self) -> bool:
        # Elsewhere Claude's keys mean something else: Ctrl+D closes a terminal.
        return self._dictate_keys != self._claude_keys or self._out.focused_app() == CLAUDE

    def _sync_dictation(self) -> None:
        """Press the dictation keys if that is what it takes to get what is wanted."""
        since = self._now - self._mic_sent
        if since < MIC_GAP or self._now - self._mic_checked < MIC_POLL:
            return
        self._mic_checked = self._now
        claude = self._dictate_keys == self._claude_keys
        on = self._out.mic_on(CLAUDE) if claude else None
        self._mic_seen = self._mic_seen or on is True
        if on is None:
            on = self._mic_asked  # nothing to go by but the keys pressed so far
        elif on != self._mic_asked and since < MIC_SETTLE:
            return  # still opening or closing, when a key press could get lost
        elif not self._mic_seen:
            on = self._mic_asked  # it may be that its recording cannot be seen
        if on == self._mic_want:
            self._mic_asked, self._mic_pending = on, False
        elif self._mic_tries >= MIC_TRIES:
            self._mic_pending = False
        elif self._may_send():
            log.info("Dictation: %s", "start" if self._mic_want else "stop")
            self._tap_keys(self._dictate_keys)
            self._mic_asked, self._mic_sent = self._mic_want, self._now
            self._mic_tries += 1

    def _next_profile(self) -> None:
        names = self._switch["profiles"]
        position = names.index(self.profile) if self.profile in names else -1
        self.profile = names[(position + 1) % len(names)]
        self._set_air(False)

    # Touchpad

    def _start_touch(self, pos: tuple[int, int]) -> None:
        self._start = self._last = self._anchor = pos
        self._moving = False
        self._resting = 0.0
        self._finger_speed = 0.0  # touchpad units per second, smoothed
        self._left_over = [0.0, 0.0]
        self._scrolled = 0.0
        self._pad_lock.restart()
        self._gesture = self._pads[self.profile]
        x, y = pos[0] - PAD_RADIUS, pos[1] - PAD_RADIUS
        on_rim = math.hypot(x, y) > PAD_RADIUS - self._scroll["edge_width"]
        if self._gesture == "pointer" and self._scroll["method"] == "edge" and on_rim:
            self._gesture = "rim"

    def _continue_touch(self, pos: tuple[int, int]) -> None:
        previous, self._last = self._last, pos
        if self._gesture == "rim":
            self._decide_rim(pos)
        elif self._gesture == "edge_scroll":
            self._edge_scroll(previous, pos)
        elif self._gesture == "swipe":
            self._detect_swipe(pos)
        elif self._gesture == "pointer":
            if self._scroll_held():
                self._scroll_by((pos[1] - previous[1]) / self._scroll["hold_distance"])
                self._anchor = pos
            elif not self._in_air:
                self._move_pointer(previous, pos)

    def _decide_rim(self, pos: tuple[int, int]) -> None:
        dx, dy = pos[0] - self._start[0], pos[1] - self._start[1]
        if math.hypot(dx, dy) < EDGE_DECIDE:
            return
        x, y = self._start[0] - PAD_RADIUS, self._start[1] - PAD_RADIUS
        along, across = abs(x * dy - y * dx), abs(x * dx + y * dy)
        if along > across:
            self._gesture = "edge_scroll"
            self._edge_scroll(self._start, pos)
        else:
            self._gesture = "pointer"
            self._anchor = pos

    def _edge_scroll(self, previous: tuple[int, int], pos: tuple[int, int]) -> None:
        x0, y0 = previous[0] - PAD_RADIUS, previous[1] - PAD_RADIUS
        x1, y1 = pos[0] - PAD_RADIUS, pos[1] - PAD_RADIUS
        if math.hypot(x1, y1) < PAD_RADIUS * 0.4:
            return  # angles mean little near the centre
        # Positive is clockwise, because y grows downwards.
        angle = math.degrees(math.atan2(x0 * y1 - y0 * x1, x0 * x1 + y0 * y1))
        self._scroll_by(angle / self._scroll["edge_degrees"])

    def _scroll_by(self, steps_down: float) -> None:
        self._scrolled += -steps_down if self._scroll["reverse"] else steps_down
        steps = int(self._scrolled)
        if steps:
            self._scrolled -= steps
            self._tap_since = None  # it was used for scrolling
            self._out.scroll(-steps)

    def _detect_swipe(self, pos: tuple[int, int]) -> None:
        dx, dy = pos[0] - self._start[0], pos[1] - self._start[1]
        if max(abs(dx), abs(dy)) < self._swipe_distance:
            return
        self._gesture = "done"  # one action per swipe
        if abs(dx) > abs(dy):
            self._tap("swipe_right" if dx > 0 else "swipe_left")
        else:
            self._tap("swipe_down" if dy > 0 else "swipe_up")

    def _move_pointer(self, previous: tuple[int, int], pos: tuple[int, int]) -> None:
        speed = min(math.dist(previous, pos) / PACKET_SECONDS, MAX_ACCELERATED_SPEED)
        self._finger_speed += (speed - self._finger_speed) * SPEED_BLEND
        if self._click_at:
            if math.dist(pos, self._click_at) < self._pointer["click_slop"]:
                self._anchor = pos
                return
            self._click_at = None  # a real drag
            self._click_now()

        if not self._moving:
            if math.dist(pos, self._anchor) < self._pointer["deadzone"]:
                return
            self._moving = True
            self._resting = 0.0
        self._resting = self._resting + PACKET_SECONDS if pos == previous else 0.0
        if self._resting >= REST_SECONDS:
            self._moving = False

        # The pad reports sudden jumps of several units during slow movement. Spread
        # them out, but follow a fast finger closely.
        lag = self._pointer["smoothing"] / (1 + self._finger_speed / SMOOTH_BELOW)
        blend = PACKET_SECONDS / (PACKET_SECONDS + lag)
        boost = 1 + self._pointer["acceleration"] * self._finger_speed / 1000
        gain = self._pointer["sensitivity"] * boost
        step = [(p - a) * blend for p, a in zip(pos, self._anchor)]
        self._anchor = (self._anchor[0] + step[0], self._anchor[1] + step[1])
        if self._drag == "mouse" and self._drag_config["keep_row"]:
            step[1] = self._pad_lock.vertical(*step)
        self._move_by(step[0] * gain, step[1] * gain)

    def _move_by(self, dx: float, dy: float) -> None:
        pixels = []
        for i, distance in enumerate((dx, dy)):
            wanted = distance + self._left_over[i]
            pixels.append(int(wanted))
            self._left_over[i] = wanted - pixels[i]
        if any(pixels):
            self._out.move(*pixels)

    # Air mouse

    def _move_air(self, right: float, down: float, packet: Packet) -> None:
        if self._click_turn is not None:  # the pad is pressed: a click until it turns enough
            self._click_turn[0] += right
            self._click_turn[1] += down
            if math.hypot(*self._click_turn) < self._air["drag_degrees"]:
                return
            self._click_turn = [math.inf, 0.0]  # a drag, until the pad is let go
            self._click_now()
        elif packet.touch is not None:
            return
        elif self._scroll_held():
            self._scroll_by(down / self._air["scroll_degrees"])
            return
        if self._drag == "mouse" and self._drag_config["keep_row"]:
            down = self._air_lock.vertical(right, down)
        self._move_by(right * self._air["sensitivity"], down * self._air["sensitivity"])
