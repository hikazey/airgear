"""Find the controller, connect to it, and send it commands."""

import asyncio
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

log = logging.getLogger(__name__)

DEVICE_NAME = "Gear VR Controller"
SERVICE_UUID = "4f63756c-7573-2054-6872-65656d6f7465"
COMMAND_UUID = "c8c51726-81bc-483b-a052-f7a14ea3d282"
DATA_UUID = "c8c51726-81bc-483b-a052-f7a14ea3d281"
BATTERY_UUID = "00002a19-0000-1000-8000-00805f9b34fb"

CMD_STOP = b"\x00\x00"
CMD_SENSOR = b"\x01\x00"
CMD_KEEP_ALIVE = b"\x04\x00"
# In low-power mode the controller asks for a 90 ms connection interval and drops
# over a third of its packets. With it off, it asks for about 14 ms by itself. Do
# not override the interval from this side: the controller then disconnects after
# about 14 s.
CMD_LOW_POWER_OFF = b"\x07\x00"
# VR mode (08 00) is left out: it pauses the data until sensor mode is sent again,
# and then the packets arrive no faster than with low-power mode off.

# The reference projects use 10 s and 60 s. The command is two bytes, so the
# shorter interval costs nothing.
KEEP_ALIVE_SECONDS = 10
BATTERY_SECONDS = 300  # how often to read the battery level again
# Keep-alives or not, the controller sleeps and disconnects after about 5 minutes without
# use. A button press wakes it. The app does not rely on that, see idle.py.


@dataclass
class Found:
    device: BLEDevice
    rssi: int | None  # None when the device is paired but not advertising
    is_controller: bool
    paired: bool = False


async def _paired_devices() -> list[BLEDevice]:
    """Devices paired in Windows. Once paired, the controller often stops
    advertising, so a scan alone would not find it."""
    if sys.platform != "win32":
        return []
    from winrt.windows.devices.bluetooth import BluetoothLEDevice
    from winrt.windows.devices.enumeration import DeviceInformation

    selector = BluetoothLEDevice.get_device_selector_from_pairing_state(True)
    infos = await DeviceInformation.find_all_async_aqs_filter(selector)
    # The id ends with the address: "BluetoothLE#BluetoothLE<adapter>-<device>"
    return [BLEDevice(i.id.rsplit("-", 1)[1].upper(), i.name, None) for i in infos]


def _is_controller(name: str | None, services: list[str]) -> bool:
    return (name or "").startswith(DEVICE_NAME) or SERVICE_UUID in services


async def scan(seconds: float) -> list[Found]:
    """Nearby and paired devices, controllers first, then by signal strength."""
    results = {
        device.address: Found(
            device, adv.rssi, _is_controller(adv.local_name or device.name, adv.service_uuids)
        )
        for device, adv in (await BleakScanner.discover(seconds, return_adv=True)).values()
    }
    for device in await _paired_devices():
        found = results.setdefault(device.address, Found(device, None, False))
        found.paired = True
        found.is_controller |= _is_controller(device.name, [])
    return sorted(results.values(), key=lambda f: (not f.is_controller, -(f.rssi or -999)))


async def find_controller(address: str | None, seconds: float) -> BLEDevice | None:
    """The paired controller if there is one, otherwise the first one advertising."""

    def wanted(device: BLEDevice, name: str | None, services: list[str]) -> bool:
        if address:
            return device.address.upper() == address.upper()
        return _is_controller(name, services)

    for device in await _paired_devices():
        if wanted(device, device.name, []):
            return device
    return await BleakScanner.find_device_by_filter(
        lambda d, adv: wanted(d, adv.local_name or d.name, adv.service_uuids), timeout=seconds
    )


class Controller:
    """One connection. Use as an async context manager; leaving it sends the
    stop command and disconnects."""

    def __init__(self, device: BLEDevice, on_data: Callable[[bytes], None],
                 timeout: float = 30, on_battery: Callable[[int], None] = lambda level: None):
        self.disconnected = asyncio.Event()
        self.battery: int | None = None
        self._on_data = on_data
        self._on_battery = on_battery
        self._keep_alive: asyncio.Task | None = None
        self._client = BleakClient(
            device, disconnected_callback=lambda _: self.disconnected.set(), timeout=timeout
        )

    async def __aenter__(self) -> "Controller":
        try:
            # If this times out, bleak leaves the services open, which would block every
            # later attempt. Disconnecting below closes them.
            await self._client.connect()
            if not self._client.services.get_characteristic(DATA_UUID):
                # Windows gives the service to one program at a time.
                raise BleakError("another program is using it. Is this app already running?")
            await self._read_battery()
            await self._client.start_notify(DATA_UUID, self._notified)
            # In this order: low-power off right after sensor mode stops the data.
            await self.send(CMD_LOW_POWER_OFF)
            await self.send(CMD_SENSOR)
        except BaseException:
            await self._close()
            raise
        self._keep_alive = asyncio.create_task(self._keep_alive_loop())
        return self

    async def __aexit__(self, *exc) -> None:
        if self._keep_alive:
            self._keep_alive.cancel()
        await self._close()

    def _notified(self, _, data: bytearray) -> None:
        if len(data) == 2:  # the controller echoes some commands back
            log.debug("Command acknowledged: %s", data.hex())
        else:
            self._on_data(bytes(data))

    async def send(self, command: bytes) -> None:
        await self._client.write_gatt_char(COMMAND_UUID, command)

    async def _read_battery(self) -> None:
        try:
            level = (await self._client.read_gatt_char(BATTERY_UUID))[0]
        except (BleakError, OSError) as e:
            log.warning("Could not read the battery level: %s", e)
            return
        if level != self.battery:
            log.info("Battery: %d%%", level)
        self.battery = level
        self._on_battery(level)

    async def _keep_alive_loop(self) -> None:
        ticks = 0
        while True:
            await asyncio.sleep(KEEP_ALIVE_SECONDS)
            try:
                await self.send(CMD_KEEP_ALIVE)
            except (BleakError, OSError) as e:
                log.warning("Keep-alive failed: %s", e)
            ticks += 1
            if ticks % (BATTERY_SECONDS // KEEP_ALIVE_SECONDS) == 0:
                await self._read_battery()

    async def _close(self) -> None:
        try:
            if self._client.is_connected and self._client.services.get_characteristic(COMMAND_UUID):
                await self.send(CMD_STOP)
        except (BleakError, OSError) as e:
            log.warning("Could not send the stop command: %s", e)
        finally:
            await self._client.disconnect()
