"""Hardware-free tests for BLE transactions and the bundled protocol."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch


class BleakError(Exception):
    """Mock Bleak error."""


class BleakNotFoundError(BleakError):
    """Mock device-not-found error."""


class BleakDBusError(BleakError):
    """Mock DBus error."""


def _install_bleak_stubs() -> None:
    """Provide the Bleak types needed to import the integration without HA."""
    for name in (
        "bleak",
        "bleak.backends",
        "bleak.backends.device",
        "bleak.backends.scanner",
        "bleak.backends.service",
        "bleak.backends.characteristic",
        "bleak.exc",
        "bleak_retry_connector",
    ):
        module = ModuleType(name)
        if name in {"bleak", "bleak.backends", "bleak_retry_connector"}:
            module.__path__ = []  # type: ignore[attr-defined]
        sys.modules[name] = module

    class BLEDevice:
        address = "AA:BB:CC:DD:EE:FF"
        name = "CCT smart bulb"

    class AdvertisementData:
        rssi = -50

    class BleakGATTCharacteristic:
        def __init__(self, uuid: str) -> None:
            self.uuid = uuid

    class BleakGATTServiceCollection:
        def __init__(self) -> None:
            self.characteristics: dict[str, BleakGATTCharacteristic] = {}

        def get_characteristic(self, uuid: str) -> BleakGATTCharacteristic | None:
            return self.characteristics.get(uuid)

    class BleakClientWithServiceCache:
        pass

    sys.modules["bleak.backends.device"].BLEDevice = BLEDevice
    sys.modules["bleak.backends.scanner"].AdvertisementData = AdvertisementData
    sys.modules["bleak.backends.characteristic"].BleakGATTCharacteristic = (
        BleakGATTCharacteristic
    )
    sys.modules["bleak.backends.service"].BleakGATTServiceCollection = (
        BleakGATTServiceCollection
    )
    sys.modules["bleak.exc"].BleakError = BleakError
    sys.modules["bleak.exc"].BleakDBusError = BleakDBusError
    connector = sys.modules["bleak_retry_connector"]
    connector.BLEAK_RETRY_EXCEPTIONS = (BleakError,)
    connector.BleakClientWithServiceCache = BleakClientWithServiceCache
    connector.BleakNotFoundError = BleakNotFoundError
    connector.establish_connection = None


_install_bleak_stubs()

_repository = Path(__file__).parents[1]
for _package, _path in (
    ("custom_components", _repository / "custom_components"),
    ("custom_components.lexman_ble", _repository / "custom_components/lexman_ble"),
    (
        "custom_components.lexman_ble.vendor",
        _repository / "custom_components/lexman_ble/vendor",
    ),
):
    _module = ModuleType(_package)
    _module.__path__ = [str(_path)]  # type: ignore[attr-defined]
    sys.modules[_package] = _module

from custom_components.lexman_ble.vendor import cct_smart_bulb  # noqa: E402
from custom_components.lexman_ble.vendor.cct_smart_bulb import (  # noqa: E402
    LexmanCCTSmartBulb,
)
from custom_components.lexman_ble.vendor.const import (  # noqa: E402
    CctSmartBulbCommand,
    READ_CHAR_UUID,
    WRITE_CHAR_UUID,
)


class FakeClient:
    """Minimal async BLE client that can emit notifications."""

    def __init__(self, disconnected_callback, write_hook=None) -> None:
        self.is_connected = True
        self.disconnected_callback = disconnected_callback
        self.write_hook = write_hook
        self.services = sys.modules[
            "bleak.backends.service"
        ].BleakGATTServiceCollection()
        self.read_characteristic = sys.modules[
            "bleak.backends.characteristic"
        ].BleakGATTCharacteristic(READ_CHAR_UUID)
        self.write_characteristic = sys.modules[
            "bleak.backends.characteristic"
        ].BleakGATTCharacteristic(WRITE_CHAR_UUID)
        self.services.characteristics = {
            READ_CHAR_UUID: self.read_characteristic,
            WRITE_CHAR_UUID: self.write_characteristic,
        }
        self.notification_handler = None
        self.writes: list[bytes] = []
        self.disconnect_count = 0

    async def start_notify(self, _characteristic, handler) -> None:
        self.notification_handler = handler

    async def stop_notify(self, _characteristic) -> None:
        pass

    async def write_gatt_char(self, _characteristic, data, response=True) -> None:
        self.writes.append(bytes(data))
        if self.write_hook:
            await self.write_hook(self, bytes(data))
        else:
            self._respond(bytes(data))

    def _respond(self, command: bytes) -> None:
        if command[:3] == bytes((0, 0, 0x10)):
            value = command[5] if len(command) > 5 else 0
            response = bytes((0, 0, 0x10, 3, 2, value, value))
        elif command[:3] == bytes((0, 0, 0x11)):
            value = command[5] if len(command) > 5 else 100
            response = bytes((0, 0, 0x11, 3, 2, value, value))
        elif command[:3] == bytes((0, 0, 0x12)):
            high, low = (command[5:7] if len(command) > 6 else (1, 0x65))
            response = bytes((0, 0, 0x12, 3, 4, high, low, high, low))
        else:
            response = bytes((0, 0, 0x20, 3, 2, 0, 2))
        if self.notification_handler:
            self.notification_handler(self.read_characteristic, bytearray(response))

    async def disconnect(self) -> None:
        self.disconnect_count += 1
        was_connected = self.is_connected
        self.is_connected = False
        if was_connected:
            self.disconnected_callback(self)

    def unexpected_disconnect(self) -> None:
        self.is_connected = False
        self.disconnected_callback(self)


class BleStabilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clients: list[FakeClient] = []
        self.write_hooks = []

        async def establish(_client_type, _device, _name, disconnected, **_kwargs):
            hook = self.write_hooks.pop(0) if self.write_hooks else None
            client = FakeClient(disconnected, hook)
            self.clients.append(client)
            return client

        self.establish_patch = patch.object(
            cct_smart_bulb, "establish_connection", establish
        )
        self.establish_patch.start()
        self.addCleanup(self.establish_patch.stop)
        self.bulb = LexmanCCTSmartBulb(sys.modules["bleak.backends.device"].BLEDevice())

    async def asyncTearDown(self) -> None:
        await self.bulb.stop()

    async def test_initial_connection_and_command(self) -> None:
        await self.bulb.ping()
        self.assertEqual(len(self.clients), 1)
        self.assertEqual(self.clients[0].writes, [bytes.fromhex("00002001020002")])

    async def test_unexpected_disconnect_clears_gatt_and_reconnects(self) -> None:
        await self.bulb.ping()
        old_client = self.clients[0]
        old_client.unexpected_disconnect()

        self.assertIsNone(self.bulb._client)
        self.assertIsNone(self.bulb._read_char)
        self.assertIsNone(self.bulb._write_char)
        await self.bulb.ping()
        self.assertEqual(len(self.clients), 2)
        self.assertIs(self.bulb._client, self.clients[1])
        self.assertIs(self.bulb._read_char, self.clients[1].read_characteristic)
        self.assertIs(self.bulb._write_char, self.clients[1].write_characteristic)

    async def test_gatt_write_error_reconnects_before_retry(self) -> None:
        async def fail_once(_client, _command) -> None:
            raise BleakError("write failed")

        self.write_hooks.append(fail_once)
        await self.bulb.ping()
        self.assertEqual(len(self.clients), 2)
        self.assertEqual(self.clients[1].writes, [bytes.fromhex("00002001020002")])

    async def test_failed_connection_is_retried_with_a_limit(self) -> None:
        calls = 0

        async def fail_connect(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            raise BleakError("connection failed")

        with patch.object(cct_smart_bulb, "establish_connection", fail_connect):
            with self.assertRaises(BleakError):
                await self.bulb.ping()
        self.assertEqual(calls, cct_smart_bulb.DEFAULT_ATTEMPTS)

    async def test_connection_timeout_is_retried_with_a_limit(self) -> None:
        calls = 0

        async def timeout_connect(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            await asyncio.sleep(1)

        with (
            patch.object(cct_smart_bulb, "establish_connection", timeout_connect),
            patch.object(cct_smart_bulb, "CONNECTION_TIMEOUT", 0.001),
        ):
            with self.assertRaises(TimeoutError):
                await self.bulb.ping()
        self.assertEqual(calls, cct_smart_bulb.DEFAULT_ATTEMPTS)
        self.assertIsNone(self.bulb._client)

    async def test_simultaneous_commands_are_serialized(self) -> None:
        started = asyncio.Event()
        release = asyncio.Event()
        active_writes = 0
        max_active_writes = 0

        async def pause_first(client, command) -> None:
            nonlocal active_writes, max_active_writes
            active_writes += 1
            max_active_writes = max(max_active_writes, active_writes)
            if len(client.writes) == 1:
                started.set()
                await release.wait()
            client._respond(command)
            active_writes -= 1

        self.write_hooks.append(pause_first)
        first = asyncio.create_task(self.bulb.turn_on())
        await started.wait()
        second = asyncio.create_task(self.bulb.turn_off())
        await asyncio.sleep(0)
        self.assertEqual(len(self.clients[0].writes), 1)
        release.set()
        await asyncio.gather(first, second)

        self.assertEqual(max_active_writes, 1)
        self.assertEqual(
            self.clients[0].writes,
            [bytes.fromhex("0000100103010000"), bytes.fromhex("0000100103000000")],
        )
        self.assertFalse(self.bulb.on)

    async def test_cancelled_write_releases_lock_and_disconnects(self) -> None:
        started = asyncio.Event()
        never_release = asyncio.Event()

        async def block_write(_client, _command) -> None:
            started.set()
            await never_release.wait()

        self.write_hooks.append(block_write)
        operation = asyncio.create_task(self.bulb.ping())
        await started.wait()
        operation.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await operation

        self.assertFalse(self.bulb._operation_lock.locked())
        self.assertIsNone(self.bulb._client)
        self.assertEqual(self.clients[0].disconnect_count, 1)

    async def test_stop_is_idempotent_and_cancels_disconnect_timer(self) -> None:
        await self.bulb.ping()
        timer = self.bulb._disconnect_timer
        self.assertIsNotNone(timer)

        await self.bulb.stop()
        await self.bulb.stop()

        self.assertTrue(timer.cancelled())
        self.assertEqual(self.clients[0].disconnect_count, 1)
        self.assertIsNone(self.bulb._disconnect_timer)
        self.assertIsNone(self.bulb._disconnect_task)
        self.assertFalse(self.bulb._disconnect_tasks)
        self.assertIsNone(self.bulb._client)
        self.assertIsNone(self.bulb._read_char)
        self.assertIsNone(self.bulb._write_char)

    async def test_stop_waits_for_pending_idle_disconnect_task(self) -> None:
        await self.bulb.ping()
        self.bulb._disconnect()
        task = self.bulb._disconnect_task
        await self.bulb.stop()
        self.assertTrue(task.done())
        self.assertFalse(task.cancelled())
        self.assertEqual(self.clients[0].disconnect_count, 1)
        self.assertIsNone(self.bulb._disconnect_task)

    async def test_decodes_power_brightness_and_temperature_notifications(self) -> None:
        self.bulb._last_command = CctSmartBulbCommand.SWITCH.query
        self.bulb._notification_handler(
            None, bytearray.fromhex("00001003020101")
        )
        self.assertTrue(self.bulb.on)

        self.bulb._last_command = CctSmartBulbCommand.SWITCH.query
        self.bulb._notification_handler(
            None, bytearray.fromhex("00001003020000")
        )
        self.assertFalse(self.bulb.on)

        self.bulb._last_command = CctSmartBulbCommand.BRIGHTNESS.query
        self.bulb._notification_handler(
            None, bytearray.fromhex("00001103026464")
        )
        self.assertEqual(self.bulb.state.brightness, 100)

        self.bulb._last_command = CctSmartBulbCommand.TEMPERATURE.query
        self.bulb._notification_handler(
            None, bytearray.fromhex("000012030401650165")
        )
        self.assertEqual(self.bulb.state.temperature, 0x165)

    async def test_invalid_or_incomplete_notifications_are_ignored(self) -> None:
        original_state = self.bulb.state
        self.bulb._last_command = CctSmartBulbCommand.TEMPERATURE.query
        self.bulb._notification_handler(None, bytearray.fromhex("000012030401"))
        self.bulb._notification_handler(None, bytearray.fromhex("ffffffff"))
        self.assertEqual(self.bulb.state, original_state)

    async def test_manifest_and_protocol_identifiers_are_preserved(self) -> None:
        root = Path(__file__).parents[1]
        manifest = json.loads(
            (root / "custom_components/lexman_ble/manifest.json").read_text()
        )
        hacs = json.loads((root / "hacs.json").read_text())

        self.assertEqual(manifest["domain"], "lexman_ble")
        self.assertEqual(manifest["version"], "0.3.0")
        self.assertEqual(manifest["bluetooth"][0]["local_name"], "CCT smart bulb")
        self.assertEqual(hacs["homeassistant"], "2024.1.0")
        self.assertEqual(READ_CHAR_UUID, "0000a102-1115-1000-0001-617573746f6d")
        self.assertEqual(WRITE_CHAR_UUID, "0000a101-1115-1000-0001-617573746f6d")
        self.assertEqual(
            CctSmartBulbCommand.SWITCH.set(1).request,
            "00:00:10:01:03:01:00:00",
        )
        self.assertEqual(
            CctSmartBulbCommand.BRIGHTNESS.set(100).request,
            "00:00:11:01:03:64:00:00",
        )
        self.assertEqual(
            CctSmartBulbCommand.TEMPERATURE.set(0x165).request,
            "00:00:12:01:04:01:65:00:00",
        )


if __name__ == "__main__":
    unittest.main()
