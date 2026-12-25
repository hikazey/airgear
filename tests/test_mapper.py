import math

import pytest
from pynput.keyboard import Key, KeyCode
from pynput.mouse import Button

from gearvr import config
from gearvr.decode import ImuSample, Packet
from gearvr.mapper import Mapper, parse_action

STEP = 0.0144
IN_HAND = (0, 9.0, 3.9)  # nose up, as recorded
FLAT = (0, 2.2, 9.6)  # as recorded on a desk


class FakeOutput:
    def __init__(self):
        self.events = []
        self.app = "claude.exe"

    reachable = True  # whether Claude's window can be brought to the front

    def visit(self, app, act):
        if not self.reachable:
            return False
        if self.app != app:
            self.events.append(("to", app))
        act()
        if self.app != app:
            self.events.append(("to", self.app))
        return True

    def mic_on(self, app):
        return self.mic

    mic = None  # cannot be told, unless a test sets it

    def move(self, dx, dy):
        self.events.append(("move", dx, dy))

    def scroll(self, steps):
        self.events.append(("scroll", steps))

    def press(self, key):
        self.events.append(("press", key))

    def release(self, key):
        self.events.append(("release", key))

    def laser(self, on):
        self.events.append(("laser", on))

    def laser_move(self, dx, dy):
        self.events.append(("laser_move", dx, dy))


class Rig:
    def __init__(self, profile="mouse", buttons=None, **sections):
        settings = config.load(None)
        settings["profile"] = profile
        settings["pointer"].update(sensitivity=2.5, acceleration=0, smoothing=0)
        for name, values in sections.items():
            settings[name].update(values)
        settings["profiles"][profile].update(buttons or {})
        self.out = FakeOutput()
        self.shown = []
        self.mapper = Mapper(settings, self.out, lambda *change: self.shown.append(change))
        self.now = 0.0

    def send(self, *buttons, touch=None, seconds=STEP, gyro=(0, 0, 0), up=IN_HAND):
        """One packet, or as many as fit in the given seconds."""
        for _ in range(max(1, round(seconds / STEP))):
            self.now += STEP
            sample = ImuSample(int(self.now * 1e6), up, gyro)
            self.mapper.handle(
                Packet((sample,) * 3, (0, 0, 0), touch, 20, frozenset(buttons)), self.now
            )

    def swipe(self, *points, buttons=()):
        for point in points:
            self.send(*buttons, touch=point)

    def moved(self):
        moves = [e for e in self.out.events if e[0] == "move"]
        return sum(e[1] for e in moves), sum(e[2] for e in moves)

    def scrolled(self):
        return sum(e[1] for e in self.out.events if e[0] == "scroll")

    def others(self):
        return [e for e in self.out.events if e[0] not in ("move", "scroll")]


def air_rig(up=IN_HAND, **sections):
    """With the air mouse switched on."""
    rig = Rig(**sections)
    rig.send("trigger", "touchpad", up=up)
    rig.send(up=up)
    assert rig.shown == [("air", "#2e9e4f")]
    assert rig.out.events == []
    return rig


def line(start, end, steps=20):
    return [
        tuple(round(a + (b - a) * i / steps) for a, b in zip(start, end))
        for i in range(steps + 1)
    ]


def arc(start_degrees, end_degrees, radius=150, steps=30):
    angles = [start_degrees + (end_degrees - start_degrees) * i / steps for i in range(steps + 1)]
    return [
        (round(157 + radius * math.cos(math.radians(a))),
         round(157 + radius * math.sin(math.radians(a))))
        for a in angles
    ]


def test_landing_and_lifting_do_not_move_the_cursor():
    rig = Rig()
    rig.send(touch=(100, 100))
    rig.send()
    rig.send(touch=(200, 200))
    rig.send()
    assert rig.out.events == []


def test_pointer_follows_the_finger():
    rig = Rig(pointer={"sensitivity": 2.0})
    rig.swipe(*line((100, 150), (160, 130)))
    assert rig.moved() == (120, -40)


def test_fractions_of_a_pixel_are_not_lost():
    rig = Rig(pointer={"sensitivity": 0.3, "deadzone": 0})
    rig.swipe(*line((100, 150), (200, 150), steps=100))
    assert rig.moved()[0] in (29, 30)


def test_acceleration_makes_fast_swipes_go_further():
    slow, fast = (Rig(pointer={"acceleration": 1.5}) for _ in range(2))
    slow.swipe(*line((100, 150), (200, 150), steps=100))
    fast.swipe(*line((100, 150), (200, 150), steps=5))
    assert 250 < slow.moved()[0] < 300
    assert fast.moved()[0] > 1.5 * slow.moved()[0]


def test_acceleration_builds_up_smoothly():
    rig = Rig(pointer={"acceleration": 1.5})
    rig.swipe(*line((20, 150), (300, 150), steps=14))  # 20 units per packet
    steps = [e[1] for e in rig.out.events]
    assert steps == sorted(steps)
    assert max(b / a for a, b in zip(steps, steps[1:])) < 1.4


def test_without_acceleration_swipe_speed_does_not_matter():
    slow, fast = Rig(), Rig()
    slow.swipe(*line((100, 150), (200, 150), steps=100))
    fast.swipe(*line((100, 150), (200, 150), steps=5))
    assert slow.moved() == fast.moved() == (250, 0)


def test_resting_finger_does_not_jitter():
    rig = Rig()
    rig.swipe(*[(150, 150), (151, 150), (150, 151), (150, 150)] * 10)
    assert rig.out.events == []


def test_click_slip_is_ignored_but_a_drag_is_not():
    rig = Rig()
    rig.send(touch=(150, 150))
    rig.swipe(*line((150, 150), (157, 155), 5), buttons=["touchpad"])
    assert rig.moved() == (0, 0)
    rig.swipe(*line((157, 155), (220, 155)), buttons=["touchpad"])
    assert rig.moved()[0] > 0
    rig.send(touch=(220, 155))
    assert rig.others() == [("press", Button.left), ("release", Button.left)]


def test_trigger_can_be_a_mouse_button():
    rig = Rig(scroll={"method": "edge"}, buttons={"trigger": "mouse:left"})
    rig.send("trigger", touch=(100, 100))
    rig.swipe(*line((100, 100), (150, 100)), buttons=["trigger"])
    assert rig.others() == [("press", Button.left)]
    assert rig.moved()[0] > 0
    rig.send()
    assert rig.others()[-1] == ("release", Button.left)


def test_edge_scroll_clockwise_is_down():
    rig = Rig(scroll={"method": "edge"})
    rig.swipe(*arc(-90, 0))
    assert rig.scrolled() in (-5, -6)  # 90 degrees at 15 per step
    assert rig.moved() == (0, 0)
    rig = Rig(scroll={"method": "edge"})
    rig.swipe(*arc(200, 110))  # across the point where angles wrap round
    assert rig.scrolled() in (5, 6)


def test_edge_scroll_can_be_reversed_or_turned_off():
    rig = Rig(scroll={"method": "edge", "reverse": True})
    rig.swipe(*arc(-90, 0))
    assert rig.scrolled() > 0
    rig = Rig(scroll={"method": "off"})
    rig.swipe(*arc(-90, 0))
    assert rig.scrolled() == 0 and rig.moved() != (0, 0)


def test_swipe_inwards_from_the_rim_moves_the_cursor():
    rig = Rig(scroll={"method": "edge"})
    rig.swipe(*line((5, 157), (150, 157)))
    assert rig.scrolled() == 0
    assert rig.moved()[0] > 0


@pytest.mark.parametrize("make_rig", [Rig, air_rig])
def test_hold_trigger_and_swipe_to_scroll(make_rig):
    rig = make_rig()
    rig.swipe(*line((150, 100), (150, 200)), buttons=["trigger"])
    rig.send()
    assert rig.scrolled() == -5
    assert rig.moved() == (0, 0)
    assert rig.others() == []


def test_combo_is_released_in_reverse():
    rig = Rig("media")
    rig.send("back")
    rig.send()
    assert rig.others() == [("press", Key.alt), ("press", Key.left),
                            ("release", Key.left), ("release", Key.alt)]


def test_short_home_press_acts_on_release():
    rig = Rig()
    rig.send("home", seconds=0.3)
    assert rig.others() == []
    rig.send()
    assert rig.others() == [("press", Key.cmd), ("release", Key.cmd)]


def test_holding_home_switches_profile_once():
    rig = Rig()
    rig.send("home", seconds=1.0)
    assert rig.mapper.profile == "talk"
    rig.send("home", seconds=2.0)
    rig.send()
    assert rig.mapper.profile == "talk"
    assert rig.others() == []


def test_home_only_goes_through_the_listed_profiles():
    rig = Rig("media", switch={"profiles": ["mouse", "presentation"]})
    seen = []
    for _ in range(3):
        rig.send("home", seconds=1.0)
        rig.send()
        seen.append(rig.mapper.profile)
    assert seen == ["mouse", "presentation", "mouse"]
    assert [name for name, color in rig.shown] == seen


def test_switching_profile_releases_what_is_held():
    rig = Rig()
    rig.send("touchpad")
    rig.send("touchpad", "home", seconds=1.0)
    rig.send()
    assert rig.others() == [("press", Button.left), ("release", Button.left)]


def test_presentation_swipe_fires_once():
    rig = Rig("presentation")
    rig.swipe(*line((280, 150), (30, 160)))
    rig.send()
    assert rig.out.events == [("press", Key.page_down), ("release", Key.page_down)]
    rig.swipe(*line((30, 150), (280, 160)))
    assert rig.out.events[2:] == [("press", Key.page_up), ("release", Key.page_up)]


def test_lost_connection_releases_everything():
    rig = Rig()
    rig.send("touchpad", touch=(100, 100), seconds=0.2)
    rig.mapper.release_all()
    assert rig.others() == [("press", Button.left), ("release", Button.left)]
    rig.send(touch=(200, 200))  # a new touch after reconnecting must not jump
    assert rig.moved() == (0, 0)


def test_bad_actions_are_rejected():
    for text in ("mouse:side", "ctrl+nope", ""):
        with pytest.raises(config.ConfigError):
            parse_action(text)


# Air mouse. Gyro axes: +x lifts the nose, +z turns it left.

TURN_RIGHT = (0, 0, -1)
NOSE_DOWN = (-1, 0, 0)
LEVEL = (0, 0, 9.8)


def test_air_mouse_directions():
    rig = air_rig(LEVEL)
    rig.send(seconds=0.3, gyro=TURN_RIGHT, up=LEVEL)
    x, y = rig.moved()
    assert 400 < x < 700 and y == 0  # about 17 degrees at 35 pixels each
    rig = air_rig(LEVEL)
    rig.send(seconds=0.3, gyro=NOSE_DOWN, up=LEVEL)
    x, y = rig.moved()
    assert x == 0 and 400 < y < 700


def test_air_mouse_when_held_twisted():
    # Rolled 90 degrees clockwise, the pad faces right and the sensor's x points down.
    rig = air_rig((-9.8, 0, 0))
    rig.send(seconds=0.3, gyro=(1, 0, 0), up=(-9.8, 0, 0))
    x, y = rig.moved()
    assert x > 400 and abs(y) < 0.2 * x


def test_gyro_does_nothing_until_switched_on():
    rig = Rig()
    rig.send(seconds=0.3, gyro=TURN_RIGHT)
    assert rig.out.events == []


def test_finger_on_the_pad_pauses_air_mouse():
    rig = air_rig()
    rig.send(seconds=0.3, gyro=TURN_RIGHT, touch=(150, 150))
    assert rig.out.events == []


def test_air_click_does_not_slip_but_drags():
    rig = air_rig()
    rig.send("touchpad", touch=(150, 150), seconds=0.1, gyro=(0, 0, -0.2))
    assert rig.moved() == (0, 0)
    rig.send("touchpad", touch=(150, 150), seconds=0.3, gyro=TURN_RIGHT)
    assert rig.moved()[0] > 300
    assert rig.others() == [("press", Button.left)]


def test_tilt_to_scroll():
    rig = air_rig()
    rig.send("trigger", seconds=0.3, gyro=NOSE_DOWN)
    assert rig.scrolled() in (-4, -5, -6)
    assert rig.moved() == (0, 0)
    assert rig.others() == []


def test_gyro_offset_is_removed_after_lying_still():
    offset = (0.027, -0.059, -0.032)  # what a real controller reads at rest
    rig = air_rig(air={"steadiness": 0})
    rig.send(seconds=1.0, gyro=offset)
    rig.send(seconds=0.5, gyro=offset)  # lets the smoothing settle
    rig.out.events.clear()
    rig.send(seconds=5.0, gyro=offset)
    assert rig.out.events == []


def test_fast_turn_is_not_mistaken_for_an_offset():
    rig = air_rig(LEVEL)
    rig.send(seconds=2.0, gyro=TURN_RIGHT, up=LEVEL)
    rig.out.events.clear()
    rig.send(seconds=0.5, gyro=TURN_RIGHT, up=LEVEL)
    assert rig.moved()[0] > 900


# Switching between touchpad and air mouse

def names(rig):
    return [name for name, color in rig.shown]


@pytest.mark.parametrize("first", [[], ["trigger"], ["touchpad"]])
def test_trigger_and_pad_together_start_the_air_mouse_without_clicking(first):
    rig = Rig()
    if first:
        rig.send(*first, touch=(150, 150), seconds=0.05)
    rig.send("trigger", "touchpad", touch=(150, 150), seconds=0.3)
    rig.send()
    assert names(rig) == ["air"]
    assert rig.others() == []
    rig.send(seconds=0.3, gyro=TURN_RIGHT)
    assert rig.moved()[0] > 300


@pytest.mark.parametrize("first", [[], ["trigger"], ["touchpad"]])
def test_the_same_press_goes_back_to_the_touchpad(first):
    rig = air_rig()
    if first:
        rig.send(*first, touch=(150, 150), seconds=0.05)
    rig.send("trigger", "touchpad", touch=(150, 150), seconds=0.3)
    rig.send()
    assert names(rig) == ["air", "mouse"]
    rig.send(seconds=0.5, gyro=TURN_RIGHT)
    assert rig.out.events == []
    rig.swipe(*line((100, 150), (200, 150)))
    assert rig.moved() == (250, 0)


def test_touchpad_speed_is_the_same_on_the_desk_and_in_the_hand():
    desk, hand = Rig(), Rig()
    for rig, up in ((desk, FLAT), (hand, IN_HAND)):
        rig.send(seconds=3, up=up)
        for point in line((100, 150), (200, 150)):
            rig.send(touch=point, up=up)
    assert desk.moved() == hand.moved() == (250, 0)


def test_lying_still_does_not_switch():
    rig = air_rig(FLAT)
    rig.send(seconds=10, up=FLAT)
    assert names(rig) == ["air"]


def test_quick_drag_presses_before_it_moves():
    rig = Rig()
    rig.swipe(*line((100, 150), (200, 150), steps=4), buttons=["touchpad"])
    assert rig.out.events[0] == ("press", Button.left)
    assert rig.moved()[0] > 0
    rig = air_rig()
    rig.send("touchpad", touch=(150, 150), seconds=0.1, gyro=(0, 0, -5))
    assert rig.out.events[0] == ("press", Button.left)
    assert rig.moved()[0] > 0


def test_changing_profile_ends_the_air_mouse():
    rig = air_rig()
    rig.send("home", seconds=1)
    rig.send()
    rig.send(seconds=0.3, gyro=TURN_RIGHT)
    assert names(rig) == ["air", "talk"]
    assert rig.moved() == (0, 0)


def test_pad_clicks_and_drags():
    rig = Rig()
    rig.send("touchpad", touch=(150, 150), seconds=0.05)
    rig.send()
    click = [("press", Button.left), ("release", Button.left)]
    assert rig.others() == click
    rig.send("touchpad", touch=(100, 150), seconds=0.3)
    assert rig.others() == click + click[:1]
    rig.swipe(*line((100, 150), (200, 150)), buttons=["touchpad"])
    assert rig.moved()[0] > 0
    rig.send()
    assert rig.others() == click * 2


def test_smoothing_spreads_a_jump_without_losing_distance():
    path = line((100, 150), (120, 150)) + [(128, 150)] + line((129, 150), (150, 150), 21)
    path += [(150, 150)] * 30
    raw, smooth = Rig(), Rig(pointer={"smoothing": 0.06})
    for rig in (raw, smooth):
        rig.swipe(*path)
    largest = [max(e[1] for e in rig.out.events) for rig in (raw, smooth)]
    assert largest[1] < 0.6 * largest[0]
    assert smooth.moved()[0] == pytest.approx(raw.moved()[0], abs=4)


# Drag lock

PRESS, RELEASE = ("press", Button.left), ("release", Button.left)


def tap(rig, *buttons, touch=None):
    rig.send(*buttons, touch=touch, seconds=0.06)
    rig.send()


def shift(arrow):
    return [("press", Key.shift), ("press", arrow), ("release", arrow), ("release", Key.shift)]


@pytest.mark.parametrize("make_rig, mode", [(Rig, "mouse"), (air_rig, "air")])
def test_trigger_tap_locks_the_drag_until_the_next_tap(make_rig, mode):
    rig = make_rig()
    tap(rig, "trigger")
    assert rig.others() == [PRESS]
    assert names(rig)[-1] == "drag"
    rig.swipe(*line((100, 150), (200, 150)))
    rig.send()
    rig.swipe(*line((100, 150), (200, 150)))
    rig.send()
    assert rig.others() == [PRESS]
    assert rig.moved()[0] == (500 if mode == "mouse" else 0)
    tap(rig, "trigger")
    assert rig.others() == [PRESS, RELEASE]
    assert names(rig)[-1] == mode


def test_scrolling_or_a_long_press_is_not_a_tap():
    rig = Rig()
    rig.swipe(*line((150, 100), (150, 180), 8), buttons=["trigger"])
    rig.send()
    assert rig.scrolled() == -4
    rig.send("trigger", seconds=0.5)
    rig.send()
    assert rig.others() == []


def test_scrolling_during_a_drag_keeps_it():
    rig = Rig()
    tap(rig, "trigger")
    rig.swipe(*line((150, 100), (150, 180), 8), buttons=["trigger"])
    rig.send()
    assert rig.scrolled() == -4
    assert rig.others() == [PRESS]


def test_dragging_sideways_keeps_the_row():
    rig = Rig()
    tap(rig, "trigger")
    rig.swipe(*line((50, 150), (250, 180), 40))
    assert rig.moved() == (500, 0)
    rig.send()
    rig.swipe(*line((150, 100), (150, 200), 40))  # clearly down
    assert 180 < rig.moved()[1] <= 250


def test_dragging_diagonally_is_not_locked():
    rig = Rig()
    tap(rig, "trigger")
    rig.swipe(*line((80, 80), (200, 200), 40))
    x, y = rig.moved()
    assert x == 300 and y > 240


def test_rows_are_only_kept_while_dragging():
    rig = Rig()
    rig.swipe(*line((50, 150), (250, 180), 40))
    assert rig.moved()[1] == 75


def test_edge_clicks_adjust_the_selection():
    rig = Rig()
    tap(rig, "trigger")
    tap(rig, "touchpad", touch=(312, 134))
    assert rig.others() == [PRESS, RELEASE] + shift(Key.right)
    rig.out.events.clear()
    for spot, arrow in (((7, 160), Key.left), ((157, 12), Key.up), ((126, 310), Key.down)):
        tap(rig, "touchpad", touch=spot)
        assert rig.others() == shift(arrow)
        rig.out.events.clear()
    tap(rig, "touchpad", touch=(160, 170))  # the centre ends it
    assert names(rig)[-1] == "mouse"
    assert rig.others() == []
    tap(rig, "touchpad", touch=(312, 134))
    assert rig.others() == [PRESS, RELEASE]  # an ordinary click again


def test_edge_click_whose_position_arrives_late():
    rig = Rig()
    tap(rig, "trigger")
    rig.send("touchpad", seconds=0.15)
    assert rig.others() == [PRESS]
    rig.send("touchpad", touch=(126, 311))
    rig.send()
    assert rig.others() == [PRESS, RELEASE] + shift(Key.down)


def test_switching_or_losing_the_connection_ends_the_drag():
    rig = Rig()
    tap(rig, "trigger")
    rig.send("trigger", "touchpad", touch=(150, 150), seconds=0.2)
    rig.send()
    assert rig.others() == [PRESS, RELEASE]
    assert names(rig) == ["drag", "air"]
    rig = Rig()
    tap(rig, "trigger")
    rig.mapper.release_all()
    assert rig.others() == [PRESS, RELEASE]


def test_no_drag_lock_when_the_trigger_has_another_job():
    rig = Rig(scroll={"method": "edge"}, buttons={"trigger": "mouse:right"})
    tap(rig, "trigger")
    assert rig.others() == [("press", Button.right), ("release", Button.right)]
    rig = Rig("presentation", buttons={"trigger": "page_down"})
    tap(rig, "trigger")
    assert rig.others() == [("press", Key.page_down), ("release", Key.page_down)]


# Hold actions

def test_back_tapped_does_its_normal_action():
    rig = Rig()
    tap(rig, "back")
    assert rig.others() == [("press", Button.right), ("release", Button.right)]


def test_back_held_starts_voice_typing_instead():
    rig = Rig()
    rig.send("back", seconds=0.7)
    rig.send()
    h = KeyCode.from_char("h")
    assert rig.others() == [("press", Key.cmd), ("press", h), ("release", h), ("release", Key.cmd)]


def test_unknown_key_in_a_hold_action_is_explained():
    with pytest.raises(config.ConfigError, match="nokey"):
        Rig(buttons={"back_hold": "nokey"})


def test_hold_action_fires_once_while_held():
    rig = Rig()
    rig.send("back", seconds=2)
    assert len(rig.others()) == 4


# Laser

def test_laser_follows_the_controller_while_held_and_leaves_the_cursor_alone():
    rig = Rig("presentation")
    rig.send("trigger", seconds=0.3, gyro=(0, 0, -0.5))
    rig.send(seconds=0.1, gyro=(0, 0, -0.5))
    kinds = [e[0] for e in rig.out.events]
    assert kinds[0] == "laser" and rig.out.events[0][1] is True
    assert ("laser", False) in rig.out.events
    assert "move" not in kinds
    off = rig.out.events.index(("laser", False))
    moved = sum(e[1] for e in rig.out.events[:off] if e[0] == "laser_move")
    assert moved > 50  # turned right
    assert not any(e[0] == "laser_move" for e in rig.out.events[off:])


def test_laser_is_switched_off_when_the_connection_is_lost():
    rig = Rig("presentation")
    rig.send("trigger", seconds=0.1)
    rig.mapper.release_all()
    assert rig.out.events[-1] == ("laser", False)


# Changing the profile from elsewhere, such as the tray menu

def test_set_profile():
    rig = Rig()
    rig.mapper.set_profile("media")
    assert rig.mapper.profile == "media"
    assert names(rig) == ["media"]
    rig.mapper.set_profile("media")
    assert names(rig) == ["media"]


def chord(modifier, letter):
    key = KeyCode.from_char(letter)
    return [("press", modifier), ("press", key), ("release", key), ("release", modifier)]


CTRL_D = chord(Key.ctrl, "d")
ENTER = [("press", Key.enter), ("release", Key.enter)]


def test_the_trigger_talks_at_once_in_talk_mode():
    rig = Rig("talk")
    rig.send("trigger")
    assert rig.others() == CTRL_D
    rig.send("trigger", seconds=2)
    rig.send()
    assert rig.others() == CTRL_D * 2
    assert rig.shown == []


def test_the_pad_does_not_scroll_while_talking():
    rig = Rig("talk")
    rig.swipe(*line((150, 100), (150, 200)), buttons=("trigger",))
    rig.send()
    assert rig.scrolled() == 0
    assert rig.moved()[1] > 0
    assert rig.others() == CTRL_D * 2


def test_clicking_the_pad_while_talking_does_not_end_it():
    rig = Rig("talk")
    rig.send("trigger", seconds=0.5)
    rig.send("trigger", "touchpad", touch=(150, 150), seconds=0.5)
    rig.send("trigger")
    assert rig.others() == CTRL_D + [("press", Button.left), ("release", Button.left)]
    assert rig.shown == []


def test_changing_profile_or_losing_the_controller_stops_talking():
    for stop in ("release_all", "set_profile"):
        rig = Rig("talk")
        rig.send("trigger", seconds=1)
        if stop == "release_all":
            rig.mapper.release_all()
        else:
            rig.mapper.set_profile("mouse")
        assert rig.others() == CTRL_D * 2


def visit(keys, back="godot.exe"):
    return [("to", "claude.exe"), *keys, ("to", back)]


def test_from_another_window_talking_visits_claude_and_comes_back():
    rig = Rig("talk")
    rig.out.app = "godot.exe"
    rig.send("trigger", seconds=1)
    assert rig.others() == visit(CTRL_D)
    rig.send()
    assert rig.others() == visit(CTRL_D) * 2


def test_no_keys_are_pressed_if_claude_cannot_be_brought_forward():
    rig = Rig("talk")
    rig.out.app = "godot.exe"
    rig.out.reachable = False
    rig.send("trigger", seconds=3)
    rig.send(seconds=3)
    rig.mapper.release_all()
    assert rig.others() == []


def test_the_mouse_profile_trigger_does_not_talk():
    rig = Rig()
    rig.send("trigger", seconds=2)
    rig.send()
    assert rig.others() == []


class SlowClaude(FakeOutput):
    """Opens and closes the microphone a while after Ctrl+D, and misses one in between."""

    def __init__(self, rig):
        super().__init__()
        self.rig, self.mic, self.due, self.lost = rig, False, None, 0

    def mic_on(self, app):
        if self.due is not None and self.rig.now >= self.due:
            self.mic, self.due = not self.mic, None
        return self.mic

    def press(self, key):
        super().press(key)
        if key == KeyCode.from_char("d"):
            if self.due is None:
                self.due = self.rig.now + 0.8
            else:
                self.lost += 1


def slow_rig():
    rig = Rig("talk")
    rig.out = rig.mapper._out = SlowClaude(rig)
    return rig


@pytest.mark.parametrize("seconds", [0.02, 0.15, 0.4, 0.9, 1.3])
def test_spamming_the_trigger_never_leaves_it_the_wrong_way_round(seconds):
    rig = slow_rig()
    for _ in range(15):
        rig.send("trigger", seconds=seconds)
        rig.send(seconds=seconds)
    rig.send(seconds=6)
    assert rig.out.mic_on("claude.exe") is False
    rig.send("trigger", seconds=3)
    assert rig.out.mic_on("claude.exe") is True
    rig.send(seconds=3)
    assert rig.out.mic_on("claude.exe") is False
    assert rig.out.lost == 0


def test_a_short_press_stops_once_claude_has_started():
    rig = slow_rig()
    rig.send("trigger", seconds=0.1)
    rig.send(seconds=0.5)
    assert rig.others() == CTRL_D  # too soon to stop: Claude would miss it
    rig.send(seconds=2)
    assert rig.others() == CTRL_D * 2
    assert rig.out.mic is False


def test_dictation_left_on_is_put_right_by_the_next_press():
    rig = slow_rig()
    rig.send("trigger", seconds=3)
    rig.send(seconds=3)
    rig.out.mic = True  # started by hand
    rig.send("trigger", seconds=3)
    assert rig.others() == CTRL_D * 2  # already on: nothing to press
    rig.send(seconds=3)
    assert rig.others() == CTRL_D * 3
    assert rig.out.mic is False


CTRL_BACKSPACE = [("press", Key.ctrl), ("press", Key.backspace),
                  ("release", Key.backspace), ("release", Key.ctrl)]


def test_back_deletes_one_word():
    rig = Rig("talk")
    rig.send("back", seconds=0.2)
    rig.send(seconds=1)
    assert rig.others() == CTRL_BACKSPACE


def test_holding_back_keeps_deleting_until_let_go():
    rig = Rig("talk")
    rig.send("back", seconds=1)
    words = len(rig.others()) // 4
    assert 5 <= words <= 7
    assert rig.others() == CTRL_BACKSPACE * words
    rig.send(seconds=1)
    assert rig.others() == CTRL_BACKSPACE * words


ENTER = [("press", Key.enter), ("release", Key.enter)]
CLICK = [("press", Button.left), ("release", Button.left)]
TOP, MIDDLE = (157, 40), (157, 160)


def press_pad(rig, touch):
    rig.send("touchpad", touch=touch, seconds=0.1)
    rig.send(seconds=1)


def test_the_top_of_the_pad_sends_and_the_rest_clicks():
    rig = Rig("talk")
    press_pad(rig, TOP)
    assert rig.others() == ENTER
    press_pad(rig, MIDDLE)
    assert rig.others() == ENTER + CLICK


def test_a_position_that_arrives_after_the_press_still_counts():
    rig = Rig("talk")
    rig.send("touchpad")
    assert rig.others() == []
    press_pad(rig, TOP)
    assert rig.others() == ENTER


def test_sending_waits_for_the_last_words():
    rig = Rig("talk")
    rig.send("trigger", seconds=1)
    rig.send(seconds=0.05)
    rig.out.events.clear()
    rig.send("touchpad", touch=TOP, seconds=0.1)
    rig.send(seconds=0.3)
    assert ENTER[0] not in rig.others()
    rig.send(seconds=1)
    assert rig.others()[-2:] == ENTER


def test_nothing_is_sent_while_still_talking():
    rig = Rig("talk")
    rig.send("trigger", seconds=1)
    rig.send("trigger", "touchpad", touch=TOP, seconds=0.2)
    rig.send("trigger", seconds=1)
    assert ENTER[0] not in rig.others()
    assert CLICK[0] not in rig.others()


def test_the_top_of_the_pad_only_sends_in_talk_mode():
    rig = Rig()
    press_pad(rig, TOP)
    assert rig.others() == CLICK


def test_sending_can_be_turned_off():
    rig = Rig("talk", talk={"send_keys": "none"})
    press_pad(rig, TOP)
    assert rig.others() == CLICK


def test_the_top_of_the_pad_sends_in_claude_from_another_window():
    rig = Rig("talk")
    rig.out.app = "godot.exe"
    rig.send("touchpad", touch=(150, 40), seconds=0.3)
    rig.send(seconds=1)
    assert rig.others() == visit(ENTER)
