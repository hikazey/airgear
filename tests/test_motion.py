import math

import pytest

from gearvr.decode import ImuSample
from gearvr.motion import SAMPLE_SECONDS, Motion

G = 9.80665


def shake(motion, hertz, degrees=10, arm=0.3, roll=0.0, seconds=6):
    """Swing the controller level from side to side at the end of an arm (metres),
    the way a hand does. Returns the total movement right and down, and the travel."""
    swing, w = math.radians(degrees), 2 * math.pi * hertz
    c, s = math.cos(roll), math.sin(roll)
    right = down = travel = 0.0
    motion.update((ImuSample(0, (-s * G, 0, c * G), (0, 0, 0)),) * 3)  # held still first
    for packet in range(round(seconds / SAMPLE_SECONDS / 3)):
        samples = []
        for i in range(3):
            t = (packet * 3 + i) * SAMPLE_SECONDS
            turn = swing * w * math.cos(w * t)  # rad/s, positive is left
            sideways = arm * swing * w * w * math.sin(w * t)  # m/s^2, positive is right
            inwards = -arm * turn * turn
            # In a controller rolled clockwise by `roll`, up is (-sin, 0, cos).
            accel = (c * sideways - s * G, inwards, s * sideways + c * G)
            samples.append(ImuSample(0, accel, (-s * turn, 0.0, c * turn)))
        r, d = motion.update(tuple(samples))
        right, down, travel = right + r, down + d, travel + abs(r)
    return right, down, travel


@pytest.mark.parametrize("hertz", [1, 2, 3, 5])
@pytest.mark.parametrize("roll_degrees", [0, 25])
def test_level_shaking_does_not_climb(hertz, roll_degrees):
    motion = Motion(smoothing=0.05, steadiness=4)
    _, down, travel = shake(motion, hertz, roll=math.radians(roll_degrees))
    assert travel > 100
    assert abs(down) < 0.02 * travel


def test_up_follows_a_real_twist():
    """After rolling 60 degrees, the cursor directions must match the new grip."""
    motion = Motion(smoothing=0, steadiness=0)
    level = ImuSample(0, (0, 0, G), (0, 0, 0))
    motion.update((level,) * 3)
    roll, steps = math.radians(60), 60
    rate = roll / (steps * SAMPLE_SECONDS)
    for i in range(steps):
        a = roll * (i + 1) / steps
        motion.update((ImuSample(0, (-math.sin(a) * G, 0, math.cos(a) * G), (0, rate, 0)),))
    # Turn right around the real vertical.
    gyro = (math.sin(roll), 0, -math.cos(roll))
    held = ImuSample(0, (-math.sin(roll) * G, 0, math.cos(roll) * G), gyro)
    right, down = motion.update((held,) * 3)
    assert right > 0
    assert abs(down) < 0.2 * right
