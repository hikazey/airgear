"""Turn the gyro into cursor-like movement: degrees right and degrees down.

Sensor axes, checked against recordings: x points right, y out of the nose and
z up, and rotations follow the right-hand rule.
"""

import math

from .decode import ImuSample, Vector

SAMPLE_SECONDS = 0.0048  # three samples per packet, evenly spaced

# The gyro reads slightly off zero at rest. When a window of samples barely
# varies, the controller is still and the window's average is that offset. On a
# table the readings vary by 0.01-0.03 rad/s; in a hand, by more. The looser limit
# only applies until the first good calibration.
STILL_SAMPLES = 100
STILL_RANGE = 0.04
FIRST_STILL_RANGE = 0.15
MAX_OFFSET = 0.2

GRAVITY = 9.80665  # m/s^2
UP_CORRECTION_SECONDS = 2
TRUST_RETURN_SECONDS = 0.5


class Motion:
    def __init__(self, smoothing: float, steadiness: float):
        self._smoothing = smoothing  # seconds
        self._steadiness = steadiness  # degrees per second
        self._offset: Vector = (0.0, 0.0, 0.0)
        self._calibrated = False
        self.restart()

    def restart(self) -> None:
        """Forget recent movement, but keep the calibration."""
        self._window: list[Vector] = []
        self._up: Vector | None = None
        self._trust = 1.0
        self._speed = (0.0, 0.0)

    def update(self, samples: tuple[ImuSample, ...]) -> tuple[float, float]:
        """Degrees turned right and down during these samples."""
        right = down = 0.0
        for sample in samples:
            self._track_up(sample)
            self._calibrate(sample.gyro)
            r, d = self._aim_speed(sample.gyro)
            right += r / len(samples)
            down += d / len(samples)
        seconds = SAMPLE_SECONDS * len(samples)
        right, down = self._smooth(right, down, seconds)
        return right * seconds, down * seconds

    def _calibrate(self, gyro: Vector) -> None:
        self._window.append(gyro)
        if len(self._window) < STILL_SAMPLES:
            return
        axes = list(zip(*self._window))
        self._window = []
        spread = max(max(a) - min(a) for a in axes)
        offset = tuple(sum(a) / len(a) for a in axes)
        if max(abs(v) for v in offset) > MAX_OFFSET:
            return
        if spread < STILL_RANGE:
            self._calibrated = True
        elif self._calibrated or spread > FIRST_STILL_RANGE:
            return
        self._offset = offset

    def _track_up(self, sample: ImuSample) -> None:
        """Keep track of which way is up, as seen from the controller.

        The gyro turns the estimate, and the accelerometer only corrects it slowly,
        and not while the controller is being shaken. Following the accelerometer
        more closely makes the cursor climb during side-to-side shaking.
        """
        length = math.hypot(*sample.accel)
        if not length:  # an all-zero packet
            self._up = self._up or (0.0, 0.0, 1.0)
            return
        accel = tuple(a / length for a in sample.accel)
        if self._up is None:
            self._up = accel
            return
        x, y, z = self._up
        gx, gy, gz = (g - o for g, o in zip(sample.gyro, self._offset))
        turned = (
            x + (y * gz - z * gy) * SAMPLE_SECONDS,
            y + (z * gx - x * gz) * SAMPLE_SECONDS,
            z + (x * gy - y * gx) * SAMPLE_SECONDS,
        )
        # Trust returns gradually, because in the middle of each swing a shaken
        # accelerometer looks fine for a moment.
        trust = max(0.0, 1 - abs(length / GRAVITY - 1) / 0.2)
        self._trust = min(trust, self._trust + SAMPLE_SECONDS / TRUST_RETURN_SECONDS)
        blend = self._trust * SAMPLE_SECONDS / UP_CORRECTION_SECONDS
        mixed = tuple(t + (a - t) * blend for t, a in zip(turned, accel))
        scale = math.hypot(*mixed) or 1.0
        self._up = tuple(v / scale for v in mixed)

    def _aim_speed(self, gyro: Vector) -> tuple[float, float]:
        """How fast the nose moves right and down, in degrees per second.

        Twisting the controller around its nose does not move the nose, so gyro y
        is not used. If it is held twisted, the result is rotated to match.
        """
        x = math.degrees(gyro[0] - self._offset[0])
        z = math.degrees(gyro[2] - self._offset[2])
        # Held nearly upright, the twist cannot be measured. The 0.15 makes the
        # result settle on "not twisted" there.
        right_x = self._up[2] + 0.15
        right_z = -self._up[0]
        scale = math.hypot(right_x, right_z) or 1.0
        right_x, right_z = right_x / scale, right_z / scale
        return x * right_z - z * right_x, -(x * right_x + z * right_z)

    def _smooth(self, right: float, down: float, seconds: float) -> tuple[float, float]:
        # Less smoothing when moving fast, where lag is noticeable and tremor is not.
        lag = self._smoothing / (1 + math.hypot(right, down) / 30)
        blend = seconds / (seconds + lag)
        self._speed = (
            self._speed[0] + (right - self._speed[0]) * blend,
            self._speed[1] + (down - self._speed[1]) * blend,
        )
        speed = math.hypot(*self._speed)
        if speed < self._steadiness:  # shrink tremor instead of cutting it off
            return tuple(v * speed / self._steadiness for v in self._speed)
        return self._speed
