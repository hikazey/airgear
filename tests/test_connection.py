import asyncio
from types import SimpleNamespace

import pytest

import main
from gearvr import ble, idle
from gearvr.idle import IdleTimer, LastUse

class FakeClient:
    """Stands in for BleakClient. Records commands; can fail to connect."""

    def __init__(self, *_, disconnected_callback=None, **__):
        self.lost = disconnected_callback
        self.sent = []
        self.connects = True
        self.closed = False
        self.is_connected = False
        self.services = self

    def get_characteristic(self, _):
        return True

    async def connect(self):
        if not self.connects:
            raise TimeoutError
        self.is_connected = True

    async def disconnect(self):
        self.closed = True

    async def read_gatt_char(self, _):
        return b"\x64"

    async def start_notify(self, *_):
        pass

    async def write_gatt_char(self, _, command):
        self.sent.append(command)


@pytest.fixture
def controller(monkeypatch):
    monkeypatch.setattr(ble, "BleakClient", FakeClient)
    return ble.Controller(None, lambda _: None)


def test_failed_connection_is_cleaned_up(controller):
    controller._client.connects = False

    async def run():
        async with controller:
            pass

    with pytest.raises(TimeoutError):
        asyncio.run(run())
    assert controller._client.closed


def test_idle_controller_is_stopped_and_left_alone(monkeypatch):
    clients, rests = [], []

    class Client(FakeClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            clients.append(self)

    class Timer(IdleTimer):
        def next_rest(self):
            rests.append(super().next_rest())
            return 0.05

    monkeypatch.setattr(ble, "BleakClient", Client)
    monkeypatch.setattr(idle, "UNUSED_AFTER_REST", 0.05)
    device = SimpleNamespace(name="controller")
    lost = []

    async def run():
        async with asyncio.timeout(0.5):
            await main.stay_connected(device, lambda _: None, lambda: lost.append(1), 1,
                                      Timer(LastUse(0), 0.1))

    with pytest.raises(TimeoutError):
        asyncio.run(run())
    assert rests[:2] == [60, 120]
    assert len(lost) >= 2  # held buttons are let go
    assert clients[0].sent[-1] == ble.CMD_STOP
    assert clients[0].closed
