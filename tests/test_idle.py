import asyncio
import time

import pytest

from gearvr import idle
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


def test_held_button_is_not_use():
    last = LastUse(now=0)
    last.update(packet(buttons=["trigger"]), 100)
    last.update(packet(buttons=["trigger"]), 200)
    assert last.time == 100
    last.update(packet(), 300)
    assert last.time == 300


def test_rests_get_longer_until_used(monkeypatch):
    monkeypatch.setattr(idle, "UNUSED_AFTER_REST", 0.02)

    async def run():
        timer = idle.IdleTimer(LastUse(0), 0.2)
        never = asyncio.Event()
        rests = []
        for _ in range(4):
            assert await timer.wait(never)
            rests.append(timer.next_rest())
        assert rests == [60, 120, 240, 300]

        async def use():
            await asyncio.sleep(0.01)
            timer.last_use.update(packet(buttons=["home"]), time.monotonic())

        task = asyncio.create_task(use())
        start = time.monotonic()
        assert await timer.wait(never)
        await task
        assert time.monotonic() - start > 0.15  # the full time again, not the short one
        assert timer.next_rest() == 60

    asyncio.run(run())


@pytest.mark.parametrize("seconds", [0, 5])
def test_lost_connection_is_not_idle(seconds):
    async def run():
        lost = asyncio.Event()
        asyncio.get_running_loop().call_later(0.05, lost.set)
        assert not await idle.IdleTimer(LastUse(0), seconds).wait(lost)

    asyncio.run(run())
