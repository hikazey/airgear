import pytest

from gearvr.decode import ImuSample, Packet
from gearvr.idle import LastUse


def packet(gyro=(0.0, 0.0, 0.0), touch=None, buttons=()):
    still = ImuSample(0, (0.0, 0.0, 9.8), (0.0, 0.0, 0.0))
    return Packet((still, still, ImuSample(0, (0.0, 0.0, 9.8), gyro)), (0.0, 0.0, 0.0),
                  touch, 25, frozenset(buttons))


def test_lying_still_is_not_use():
    last = LastUse(now=0)
    last.update(packet(gyro=(0.06, 0.06, 0.05)), 100)
    assert last.time == 0


@pytest.mark.parametrize("used", [
    {"buttons": ["home"]}, {"touch": (150, 150)}, {"gyro": (0.0, 0.5, 0.0)},
])
def test_use(used):
    last = LastUse(now=0)
    last.update(packet(**used), 100)
    assert last.time == 100
