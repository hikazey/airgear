import asyncio
import pytest

from gearvr import ble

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
