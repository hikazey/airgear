"""Remember when the controller was last used, for the log."""

import math

from .decode import Packet

# rad/s. Lying still, the gyro reads up to 0.1, including its offset; picking the
# controller up goes well past this.
MOVING = 0.2


class LastUse:
    def __init__(self, now: float):
        self.time = now

    def update(self, packet: Packet, now: float) -> None:
        if packet.buttons or packet.touch or any(math.hypot(*s.gyro) > MOVING for s in packet.imu):
            self.time = now
