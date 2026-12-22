import struct

import pytest

from gearvr.decode import BUTTONS, decode, decode_buttons, decode_touch


def make_packet(imu=((0,) * 7,) * 3, mag=(0, 0, 0), touch=b"\x00\x00\x00", temp=0, buttons=0x40):
    data = b"".join(struct.pack("<I6h", *sample) for sample in imu)
    data += struct.pack("<3h", *mag) + touch + bytes([temp, buttons, 0])
    assert len(data) == 60
    return data


def test_idle_packet():
    packet = decode(make_packet())
    assert packet.buttons == frozenset()
    assert packet.touch is None


@pytest.mark.parametrize("bits, name", [
    (0x01, "trigger"), (0x02, "home"), (0x04, "back"),
    (0x08, "touchpad"), (0x10, "volume_up"), (0x20, "volume_down"),
])
def test_each_button(bits, name):
    assert decode(make_packet(buttons=bits)).buttons == {name}


def test_buttons_together():
    assert decode_buttons(0x09) == {"trigger", "touchpad"}
    assert decode_buttons(0x3F) == set(BUTTONS)


@pytest.mark.parametrize("raw, expected", [
    ((0x00, 0x00, 0x00), None),
    ((0x04, 0xED, 0x3B), (315, 315)),
    ((0x00, 0x04, 0x00), (1, 0)),
    ((0x00, 0x00, 0x01), (0, 1)),
    ((0x0F, 0xFC, 0x00), (1023, 0)),
    ((0x00, 0x03, 0xFF), (0, 1023)),
    ((0xF0, 0x04, 0x00), (1, 0)),  # the high half of byte 54 is not part of x
])
def test_touch(raw, expected):
    assert decode_touch(*raw) == expected


def test_imu_scaling_and_sample_offsets():
    packet = decode(make_packet(imu=(
        (1000, 2048, 0, -2048, 0, 0, 0),
        (2000, 0, 0, 0, 14285, 0, -14285),
        (0xFFFFFFFF, 0, 1024, 0, 0, 0, 0),
    )))
    assert [s.timestamp_us for s in packet.imu] == [1000, 2000, 0xFFFFFFFF]
    assert packet.imu[0].accel == pytest.approx((9.80665, 0, -9.80665))
    assert packet.imu[1].gyro == pytest.approx((17.4532925, 0, -17.4532925))
    assert packet.imu[2].accel == pytest.approx((0, 4.903325, 0))


def test_magnetometer_order_and_temperature():
    packet = decode(make_packet(mag=(100, 200, -300), temp=27))
    assert packet.mag == pytest.approx((12, 6, -18))  # stored as y, x, z
    assert packet.temperature == 27


@pytest.mark.parametrize("size", [0, 20, 59, 61])
def test_wrong_size_is_rejected(size):
    with pytest.raises(ValueError):
        decode(bytes(size))


# Recorded from a real controller.
REAL_IDLE = bytes.fromhex("2f766d069fff9307d401f50038004400ef886d06baff8607cc01000145004400af9b6d06cdff8207cc01fe0049004500cb0a1de501fd200000184064")
REAL_TRIGGER = bytes.fromhex("2eed4c06330063086f0334054ff60f00eeff4c064cff6308c60379045af71d00ae124d060500d8078a037c03e5f8deffaf0acbe468fd200000170164")
REAL_CLICK_RIGHT_EDGE = bytes.fromhex("9f6a900610005a083f01adfe2d02f8ff5f7d9006eaff27085301b1fe2a02e6ff1f909006d4ff1608f800defec401d1ffbd0a5ee5b3fc14e086180864")


def test_real_idle_packet():
    packet = decode(REAL_IDLE)
    assert packet.buttons == frozenset()
    assert packet.touch is None
    times = [s.timestamp_us for s in packet.imu]
    assert times[1] - times[0] == pytest.approx(4800, abs=100)
    assert times[2] - times[1] == pytest.approx(4800, abs=100)
    for sample in packet.imu:  # held still, so only gravity
        assert sum(v * v for v in sample.accel) ** 0.5 == pytest.approx(9.81, abs=0.6)


def test_real_button_and_touch_packets():
    assert decode(REAL_TRIGGER).buttons == {"trigger"}
    packet = decode(REAL_CLICK_RIGHT_EDGE)
    assert packet.buttons == {"touchpad"}
    assert packet.touch == (312, 134)
