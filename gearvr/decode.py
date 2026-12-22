"""Decode Gear VR Controller notification packets. Pure functions, no I/O.

Packet layout (60 bytes, little-endian):

    0-47   three IMU samples of 16 bytes each:
             u32 timestamp in microseconds, i16 accel x/y/z, i16 gyro x/y/z
    48-53  magnetometer, i16, in the order y, x, z
    54-56  touchpad x and y, 10 bits each (roughly 0-315); 0,0 = not touched
    57     temperature
    58     button bits
    59     unknown; read 100 while the battery was at 100%, so perhaps the battery level

Sources: jsyang/gearvr-controller-webbluetooth and uutzinger/gearVRC.
"""

import math
import struct
from dataclasses import dataclass

PACKET_SIZE = 60

# Button name -> bit in byte 58. Bit 0x40 is set when no button is pressed.
BUTTONS = {
    "trigger": 0x01,
    "home": 0x02,
    "back": 0x04,
    "touchpad": 0x08,
    "volume_up": 0x10,
    "volume_down": 0x20,
}

ACCEL_SCALE = 9.80665 / 2048  # raw -> m/s^2
GYRO_SCALE = math.radians(1) / 14.285  # raw -> rad/s
MAG_SCALE = 0.06  # raw -> microtesla

_IMU = struct.Struct("<I6h")
_MAG = struct.Struct("<3h")

Vector = tuple[float, float, float]


@dataclass(frozen=True)
class ImuSample:
    timestamp_us: int
    accel: Vector  # m/s^2
    gyro: Vector  # rad/s


@dataclass(frozen=True)
class Packet:
    imu: tuple[ImuSample, ImuSample, ImuSample]
    mag: Vector  # microtesla
    touch: tuple[int, int] | None  # None when no finger is on the pad
    temperature: int
    buttons: frozenset[str]


def decode_buttons(bits: int) -> frozenset[str]:
    return frozenset(name for name, mask in BUTTONS.items() if bits & mask)


def decode_touch(b54: int, b55: int, b56: int) -> tuple[int, int] | None:
    x = (b54 & 0x0F) << 6 | b55 >> 2
    y = (b55 & 0x03) << 8 | b56
    return (x, y) if x or y else None


def decode_imu(data: bytes, offset: int) -> ImuSample:
    timestamp, ax, ay, az, gx, gy, gz = _IMU.unpack_from(data, offset)
    return ImuSample(
        timestamp,
        (ax * ACCEL_SCALE, ay * ACCEL_SCALE, az * ACCEL_SCALE),
        (gx * GYRO_SCALE, gy * GYRO_SCALE, gz * GYRO_SCALE),
    )


def decode(data: bytes) -> Packet:
    """Decode one notification. Raises ValueError if it is not a full packet."""
    if len(data) != PACKET_SIZE:
        raise ValueError(f"expected {PACKET_SIZE} bytes, got {len(data)}")
    my, mx, mz = _MAG.unpack_from(data, 48)
    return Packet(
        imu=(decode_imu(data, 0), decode_imu(data, 16), decode_imu(data, 32)),
        mag=(mx * MAG_SCALE, my * MAG_SCALE, mz * MAG_SCALE),
        touch=decode_touch(data[54], data[55], data[56]),
        temperature=data[57],
        buttons=decode_buttons(data[58]),
    )
