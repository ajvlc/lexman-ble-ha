"""Minimal implementation of the Lexman CCT BLE protocol."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .const import (
    DEVICE_TEMP_MAX,
    DEVICE_TEMP_MIN,
    READ_CHAR_UUID,
    TEMP_MAX,
    TEMP_MIN,
    WRITE_CHAR_UUID,
)


def _wire_value(value: int) -> tuple[int, int]:
    """Return the low and high byte order used by the bulb."""
    return value & 0xFF, (value >> 8) & 0xFF


def _request(kind: int, value: int | None = None) -> bytes:
    """Build a command packet from the reverse-engineered command table."""
    if kind == 0x20:  # Ping
        return bytes.fromhex("00 00 20 01 02 00 02")
    if value is None:
        return bytes((0, 0, kind, 2))
    if kind in (0x10, 0x11):
        return bytes((0, 0, kind, 1, 3, value & 0xFF, 0, 0))
    if kind == 0x12:
        low, high = _wire_value(value)
        return bytes((0, 0, kind, 1, 4, high, low, 0, 0))
    raise ValueError(f"Unsupported command type: {kind:#x}")


def _decode_response(data: bytes, kind: int) -> int | None:
    """Extract a value from a matching command response."""
    expected_prefix = bytes((0, 0, kind, 3))
    if len(data) < 7 or data[:4] != expected_prefix:
        return None
    if kind == 0x12:
        return data[5] << 8 | data[6]
    return data[5]


class LexmanBulb:
    """Own the short BLE sessions used to control and query the bulb."""

    def __init__(
        self, device: BLEDevice, connection_lock: asyncio.Lock | None = None
    ) -> None:
        self.device = device
        self.state: dict[str, int | bool | None] = {
            "power": None,
            "brightness": None,
            "temperature": None,
        }
        self._lock = asyncio.Lock()
        self._connection_lock = connection_lock or asyncio.Lock()

    async def _command(self, client: BleakClient, kind: int, value: int | None = None):
        """Send one request and wait for its response notification."""
        loop = asyncio.get_running_loop()
        response: asyncio.Future[bytes] = loop.create_future()

        def notified(_sender, data: bytearray) -> None:
            if not response.done():
                response.set_result(bytes(data))

        await client.start_notify(READ_CHAR_UUID, notified)
        try:
            await client.write_gatt_char(WRITE_CHAR_UUID, _request(kind, value), response=True)
            data = await asyncio.wait_for(response, timeout=3.0)
            return _decode_response(data, kind)
        finally:
            await client.stop_notify(READ_CHAR_UUID)

    async def _session(self, commands: list[tuple[int, int | None]]) -> list[int | None]:
        """Run commands through Home Assistant's Bluetooth-discovered device."""
        async with self._lock:
            async with self._connection_lock:
                client = await establish_connection(
                    BleakClientWithServiceCache,
                    self.device,
                    name="Lexman CCT bulb",
                    timeout=15.0,
                )
                try:
                    services = client.services
                    if services.get_characteristic(WRITE_CHAR_UUID) is None:
                        raise RuntimeError("Lexman write characteristic not found")
                    if services.get_characteristic(READ_CHAR_UUID) is None:
                        raise RuntimeError("Lexman notification characteristic not found")
                    return [await self._command(client, kind, value) for kind, value in commands]
                finally:
                    await client.disconnect()

    async def refresh(self) -> dict[str, int | bool | None]:
        """Read power, brightness, and color temperature."""
        power, brightness, temperature = await self._session(
            [(0x10, None), (0x11, None), (0x12, None)]
        )
        if power is not None:
            self.state["power"] = power == 1
        if brightness is not None:
            self.state["brightness"] = round(brightness / 254 * 255)
        if temperature is not None:
            self.state["temperature"] = round(
                TEMP_MIN
                + (TEMP_MAX - TEMP_MIN)
                * (temperature - DEVICE_TEMP_MIN)
                / (DEVICE_TEMP_MAX - DEVICE_TEMP_MIN)
            )
        return self.state

    async def set_power(self, on: bool) -> None:
        """Set the on/off state."""
        await self._session([(0x10, int(on))])
        self.state["power"] = on

    async def set_brightness(self, brightness: int) -> None:
        """Set brightness on Home Assistant's 0–255 scale."""
        raw = round(max(0, min(255, brightness)) / 255 * 254)
        await self._session([(0x11, raw)])
        self.state["brightness"] = brightness

    async def set_temperature(self, kelvin: int) -> None:
        """Set color temperature in kelvin."""
        kelvin = max(TEMP_MIN, min(TEMP_MAX, kelvin))
        raw = round(
            DEVICE_TEMP_MIN
            + (kelvin - TEMP_MIN)
            * (DEVICE_TEMP_MAX - DEVICE_TEMP_MIN)
            / (TEMP_MAX - TEMP_MIN)
        )
        await self._session([(0x12, raw)])
        self.state["temperature"] = kelvin
