"""Notice when the controller is not being used, to save its batteries."""

import asyncio
import math
import time

from .decode import Packet

# rad/s. Lying still, the gyro reads up to 0.1, including its offset; picking the
# controller up goes well past this.
MOVING = 0.2

# After an idle disconnect the controller may stay awake for a while, and connecting
# then would only keep it up. So wait before trying again, longer each time it turns
# out to be still awake but unused. Once it sleeps, only a button press lets us connect.
FIRST_REST = 60
LONGEST_REST = 300
UNUSED_AFTER_REST = 30  # seconds to wait for a sign of use after reconnecting


class LastUse:
    def __init__(self, now: float):
        self.time = now
        self._held = (frozenset(), None)

    def update(self, packet: Packet, now: float) -> None:
        # Only a change counts, so a button held down by whatever the controller lies
        # in does not look like use. In a hand, the gyro notices anyway.
        held = (packet.buttons, packet.touch)
        if held != self._held or any(math.hypot(*s.gyro) > MOVING for s in packet.imu):
            self.time = now
        self._held = held


class IdleTimer:
    """Decides when to disconnect, and how long to leave the controller alone then."""

    def __init__(self, last_use: LastUse, seconds: float):
        self.last_use = last_use
        self.seconds = seconds  # 0 = never disconnect
        self._rest = 0  # the previous rest, or 0 if the controller was used since

    async def wait(self, disconnected: asyncio.Event) -> bool:
        """Wait for the connection to end (False) or the controller to be idle (True)."""
        start = self.last_use.time = time.monotonic()
        while self.seconds:
            if self.last_use.time > start:
                self._rest = 0
            limit = min(self.seconds, UNUSED_AFTER_REST) if self._rest else self.seconds
            left = self.last_use.time + limit - time.monotonic()
            if left <= 0:
                return True
            try:
                await asyncio.wait_for(disconnected.wait(), left)
                break
            except TimeoutError:
                pass  # look again: it may have been used in the meantime
        await disconnected.wait()
        self._rest = 0
        return False

    def next_rest(self) -> float:
        self._rest = min(self._rest * 2, LONGEST_REST) or FIRST_REST
        return self._rest
