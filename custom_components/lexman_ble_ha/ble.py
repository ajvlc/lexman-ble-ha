"""BLE protocol and persistent connection for Lexman CCT bulbs."""

from __future__ import annotations

import asyncio
import logging

from bleak import BleakClient, BleakError
from bleak.backends.characteristic import BleakGATTCharacteristic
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

_LOGGER = logging.getLogger(__name__)
DISCONNECT_DELAY = 120
RESPONSE_TIMEOUT = 3.0
COMMAND_ATTEMPTS = 2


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
    """Control a bulb through a cached BLE connection kept warm while in use."""

    def __init__(
        self, device: BLEDevice, connection_lock: asyncio.Lock | None = None
    ) -> None:
        self.device = device
        self.state: dict[str, int | bool | None] = {
            "power": None,
            "brightness": None,
            "temperature": None,
        }
        self._operation_lock = asyncio.Lock()
        self._connect_lock = asyncio.Lock()
        self._connection_lock = connection_lock or asyncio.Lock()
        self._client: BleakClientWithServiceCache | None = None
        self._read_char: BleakGATTCharacteristic | None = None
        self._write_char: BleakGATTCharacteristic | None = None
        self._pending_response: asyncio.Future[bytes] | None = None
        self._pending_kind: int | None = None
        self._disconnect_timer: asyncio.TimerHandle | None = None
        self._last_activity = 0.0

    def set_ble_device(self, device: BLEDevice) -> None:
        """Keep the most recent device path supplied by Home Assistant Bluetooth."""
        self.device = device

    def _notification_handler(
        self, _sender: BleakGATTCharacteristic, data: bytearray
    ) -> None:
        """Deliver only the expected command reply to the pending request."""
        response = self._pending_response
        kind = self._pending_kind
        if (
            response is not None
            and kind is not None
            and not response.done()
            and _decode_response(bytes(data), kind) is not None
        ):
            response.set_result(bytes(data))

    def _disconnected(self, client: BleakClient) -> None:
        """Forget a client when Bleak reports an unexpected disconnection."""
        if self._client is not client:
            return
        self._client = None
        self._read_char = None
        self._write_char = None
        if self._disconnect_timer is not None:
            self._disconnect_timer.cancel()
            self._disconnect_timer = None

    async def _ensure_connected(self) -> None:
        """Connect on demand and subscribe to notifications once per connection."""
        if self._client is not None and self._client.is_connected:
            return

        async with self._connect_lock:
            if self._client is not None and self._client.is_connected:
                return

            async with self._connection_lock:
                client = await establish_connection(
                    BleakClientWithServiceCache,
                    self.device,
                    name=self.device.name or "Lexman CCT bulb",
                    disconnected_callback=self._disconnected,
                    ble_device_callback=lambda: self.device,
                    use_services_cache=True,
                    timeout=15.0,
                )

            try:
                services = client.services
                read_char = services.get_characteristic(READ_CHAR_UUID)
                write_char = services.get_characteristic(WRITE_CHAR_UUID)
                if read_char is None:
                    raise RuntimeError("Lexman notification characteristic not found")
                if write_char is None:
                    raise RuntimeError("Lexman write characteristic not found")
                await client.start_notify(read_char, self._notification_handler)
            except Exception:
                try:
                    await client.disconnect()
                except (BleakError, OSError):
                    _LOGGER.debug("Could not clean up failed Lexman connection", exc_info=True)
                raise

            self._client = client
            self._read_char = read_char
            self._write_char = write_char

    def _reset_disconnect_timer(self) -> None:
        """Disconnect after a period with no commands, as the original integration did."""
        loop = asyncio.get_running_loop()
        self._last_activity = loop.time()
        if self._disconnect_timer is not None:
            self._disconnect_timer.cancel()
        self._disconnect_timer = loop.call_later(
            DISCONNECT_DELAY, self._schedule_idle_disconnect
        )

    def _schedule_idle_disconnect(self) -> None:
        """Schedule the idle disconnect without blocking the event loop."""
        self._disconnect_timer = None
        asyncio.create_task(self._disconnect_if_idle())

    async def _disconnect_if_idle(self) -> None:
        """Close the connection only if it stayed idle while waiting for a command."""
        async with self._operation_lock:
            if asyncio.get_running_loop().time() - self._last_activity < DISCONNECT_DELAY:
                self._reset_disconnect_timer()
                return
            await self._disconnect_client()

    async def _disconnect_client(self) -> None:
        """Stop notifications and close the current BLE connection."""
        if self._disconnect_timer is not None:
            self._disconnect_timer.cancel()
            self._disconnect_timer = None
        client = self._client
        read_char = self._read_char
        self._client = None
        self._read_char = None
        self._write_char = None
        self._pending_response = None
        self._pending_kind = None
        if client is None or not client.is_connected:
            return
        if read_char is not None:
            try:
                await client.stop_notify(read_char)
            except (BleakError, OSError):
                _LOGGER.debug("Could not stop Lexman notifications", exc_info=True)
        try:
            await client.disconnect()
        except (BleakError, OSError):
            _LOGGER.debug("Could not disconnect Lexman bulb cleanly", exc_info=True)

    async def stop(self) -> None:
        """Close this bulb's connection when its config entry unloads."""
        async with self._operation_lock:
            await self._disconnect_client()

    def _update_state(self, kind: int, value: int) -> None:
        """Store a decoded response in Home Assistant units."""
        if kind == 0x10:
            self.state["power"] = value == 1
        elif kind == 0x11:
            self.state["brightness"] = round(value / 254 * 255)
        elif kind == 0x12:
            self.state["temperature"] = round(
                TEMP_MIN
                + (TEMP_MAX - TEMP_MIN)
                * (value - DEVICE_TEMP_MIN)
                / (DEVICE_TEMP_MAX - DEVICE_TEMP_MIN)
            )

    async def _command_locked(self, kind: int, value: int | None = None) -> int:
        """Send a command, retry once after a dropped connection, and await its reply."""
        for attempt in range(COMMAND_ATTEMPTS):
            try:
                await self._ensure_connected()
                client = self._client
                write_char = self._write_char
                if client is None or write_char is None or not client.is_connected:
                    raise BleakError("Lexman BLE connection was lost")

                response = asyncio.get_running_loop().create_future()
                self._pending_response = response
                self._pending_kind = kind
                try:
                    await client.write_gatt_char(
                        write_char, _request(kind, value), response=True
                    )
                    data = await asyncio.wait_for(response, timeout=RESPONSE_TIMEOUT)
                finally:
                    if self._pending_response is response:
                        self._pending_response = None
                        self._pending_kind = None

                result = _decode_response(data, kind)
                if result is None:
                    raise RuntimeError(f"Invalid Lexman response for command {kind:#x}")
                self._update_state(kind, result)
                self._reset_disconnect_timer()
                return result
            except (BleakError, OSError, TimeoutError):
                await self._disconnect_client()
                if attempt + 1 >= COMMAND_ATTEMPTS:
                    raise
                await asyncio.sleep(0.25)
        raise RuntimeError("Lexman command retry loop ended unexpectedly")

    async def refresh(self) -> dict[str, int | bool | None]:
        """Read power, brightness, and color temperature over one warm connection."""
        async with self._operation_lock:
            for kind in (0x10, 0x11, 0x12):
                await self._command_locked(kind)
            return self.state

    async def set_power(self, on: bool) -> None:
        """Set the on/off state."""
        async with self._operation_lock:
            await self._command_locked(0x10, int(on))

    async def set_brightness(self, brightness: int) -> None:
        """Set brightness on Home Assistant's 0–255 scale."""
        raw = round(max(0, min(255, brightness)) / 255 * 254)
        async with self._operation_lock:
            await self._command_locked(0x11, raw)

    async def set_temperature(self, kelvin: int) -> None:
        """Set color temperature in kelvin."""
        kelvin = max(TEMP_MIN, min(TEMP_MAX, kelvin))
        raw = round(
            DEVICE_TEMP_MIN
            + (kelvin - TEMP_MIN)
            * (DEVICE_TEMP_MAX - DEVICE_TEMP_MIN)
            / (TEMP_MAX - TEMP_MIN)
        )
        async with self._operation_lock:
            await self._command_locked(0x12, raw)
