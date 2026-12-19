import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from time import monotonic
from typing import Optional

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.backends.service import BleakGATTServiceCollection
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from bleak_retry_connector import BLEAK_RETRY_EXCEPTIONS as BLEAK_EXCEPTIONS
from bleak_retry_connector import (
    BleakClientWithServiceCache,
    BleakNotFoundError,
    establish_connection,
)

from .const import (
    CCT_TEMPERATURE_MAX,
    CCT_TEMPERATURE_MIN,
    CCT_TEMPERATURE_REAL_MAX,
    CCT_TEMPERATURE_REAL_MIN,
    READ_CHAR_UUID,
    WRITE_CHAR_UUID,
    CctSmartBulbCommand,
    CctSmartBulbCommandInstance,
)
from .exceptions import CharacteristicMissingError
from .models import LexmanCCTSmartBulbState

BLEAK_BACKOFF_TIME = 0.25
DISCONNECT_DELAY = 120
CONNECTION_TIMEOUT = 10
GATT_OPERATION_TIMEOUT = 10
RESPONSE_TIMEOUT = 2

_LOGGER = logging.getLogger(__name__)

DEFAULT_ATTEMPTS = 3
RETRYABLE_EXCEPTIONS = (*BLEAK_EXCEPTIONS, BleakNotFoundError, TimeoutError)

# The lexman smart bulb responds to all commands
WRITE_WITH_RESPONSE = True


class LexmanCCTSmartBulb:
    def __init__(
        self, ble_device: BLEDevice, advertisement_data: AdvertisementData | None = None
    ) -> None:
        """Init the LEDBLE."""
        self._ble_device: BLEDevice = ble_device
        self._advertisement_data: AdvertisementData | None = advertisement_data
        self._operation_lock: asyncio.Lock = asyncio.Lock()
        self._state: LexmanCCTSmartBulbState = LexmanCCTSmartBulbState()
        self._connect_lock: asyncio.Lock = asyncio.Lock()
        self._read_char: BleakGATTCharacteristic | None = None
        self._write_char: BleakGATTCharacteristic | None = None
        self._disconnect_timer: asyncio.TimerHandle | None = None
        self._disconnect_task: asyncio.Task[None] | None = None
        self._disconnect_tasks: set[asyncio.Task[None]] = set()
        self._client: BleakClientWithServiceCache | None = None
        self._expected_disconnect: bool = False
        self.loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
        self._callbacks: list[Callable[[LexmanCCTSmartBulbState], None]] = []
        self._last_command: CctSmartBulbCommandInstance | None = None
        self._response_event = asyncio.Event()

    def set_ble_device_and_advertisement_data(
        self, ble_device: BLEDevice, advertisement_data: AdvertisementData
    ) -> None:
        """Set the ble device."""
        self._ble_device = ble_device
        self._advertisement_data = advertisement_data

    @property
    def address(self) -> str:
        """Return the address."""
        return self._ble_device.address

    @property
    def _address(self) -> str:
        """Return the address."""
        return self._ble_device.address

    @property
    def name(self) -> str:
        """Get the name of the device."""
        return self._ble_device.name or self._ble_device.address

    @property
    def rssi(self) -> int | None:
        """Get the rssi of the device."""
        if self._advertisement_data:
            return self._advertisement_data.rssi
        return None

    @property
    def state(self) -> LexmanCCTSmartBulbState:
        """Return the state."""
        return self._state

    @property
    def on(self) -> Optional[bool]:
        return self._state.power

    @property
    def brightness(self) -> Optional[int]:
        """Return current brightness 0-255."""
        if self._state.brightness is None:
            return None
        return round(self._state.brightness / 254 * 255)

    @property
    def temperature(self) -> Optional[int]:
        f"""Return current temperature {CCT_TEMPERATURE_MIN}-{CCT_TEMPERATURE_MAX}."""
        return self._state.temperature

    @property
    def temperature_kelvin(self) -> Optional[int]:
        f"""Return current temperature {CCT_TEMPERATURE_REAL_MIN}-{CCT_TEMPERATURE_REAL_MAX}."""
        return self._state.temperature_kelvin

    @property
    def temperature_range_kelvin(self) -> tuple[int, int]:
        return (CCT_TEMPERATURE_REAL_MAX, CCT_TEMPERATURE_REAL_MIN)

    async def command(self, command: str):
        await self._send_command(command)

    async def ping(self) -> None:
        await self._send_command(CctSmartBulbCommand.PING.query)

    async def update(self) -> None:
        await self._send_command(CctSmartBulbCommand.SWITCH.query)
        await self._send_command(CctSmartBulbCommand.BRIGHTNESS.query)
        await self._send_command(CctSmartBulbCommand.TEMPERATURE.query)

    async def turn_on(self) -> None:
        """Turn on."""
        _LOGGER.debug("%s: Turn on", self.name)
        await self._send_command(
            CctSmartBulbCommand.SWITCH.set(1),
            lambda state: replace(state, power=True),
        )

    async def turn_off(self) -> None:
        """Turn off."""
        _LOGGER.debug("%s: Turn off", self.name)
        await self._send_command(
            CctSmartBulbCommand.SWITCH.set(0),
            lambda state: replace(state, power=False),
        )

    async def set_brightness(self, value: int) -> None:
        """Set the brightness. Value from 0 to 100 (%)"""
        _LOGGER.debug("%s: Set brightness: %s", self.name, value)
        if not 0 <= value <= 100:
            raise ValueError(f"Value `{value}` is outside the valid range of 0 - 100")
        brightness = round(max(min(100, value), 0) / 100 * 254)
        await self._send_command(
            CctSmartBulbCommand.BRIGHTNESS.set(brightness),
            lambda state: replace(state, brightness=brightness),
        )

    async def set_temperature(self, value: int) -> None:
        """Set the temperature. Value from 2700 to 6500, where 2700 is warmer and 6500 is cooler"""
        _LOGGER.debug("%s: Set temperature: %s", self.name, value)
        value = max(min(CCT_TEMPERATURE_REAL_MIN, value), CCT_TEMPERATURE_REAL_MAX)
        temperature = round(
            (value - CCT_TEMPERATURE_REAL_MIN)
            * (CCT_TEMPERATURE_MAX - CCT_TEMPERATURE_MIN)
            / (CCT_TEMPERATURE_REAL_MAX - CCT_TEMPERATURE_REAL_MIN)
            + CCT_TEMPERATURE_MIN
        )
        temperature = max(min(CCT_TEMPERATURE_MAX, temperature), CCT_TEMPERATURE_MIN)
        await self._send_command(
            CctSmartBulbCommand.TEMPERATURE.set(temperature),
            lambda state: replace(state, temperature=temperature),
        )

    async def stop(self) -> None:
        """Stop the LEDBLE."""
        _LOGGER.debug("%s: Stop", self.name)
        self._cancel_disconnect_timer()
        disconnect_tasks = [
            task
            for task in self._disconnect_tasks
            if task is not asyncio.current_task()
        ]
        if disconnect_tasks:
            await asyncio.gather(*disconnect_tasks, return_exceptions=True)
        async with self._operation_lock:
            await self._execute_disconnect()

    def _fire_callbacks(self) -> None:
        """Fire the callbacks."""
        for callback in self._callbacks:
            callback(self._state)

    def register_callback(
        self, callback: Callable[[LexmanCCTSmartBulbState], None]
    ) -> Callable[[], None]:
        """Register a callback to be called when the state changes."""

        def unregister_callback() -> None:
            self._callbacks.remove(callback)

        self._callbacks.append(callback)
        return unregister_callback

    async def _ensure_connected(self, attempt: int) -> None:
        """Ensure connection to device is established."""
        if self._client and self._client.is_connected:
            self._reset_disconnect_timer()
            return
        async with self._connect_lock:
            if self._client and self._client.is_connected:
                self._reset_disconnect_timer()
                return
            self._client = None
            self._read_char = None
            self._write_char = None
            started = monotonic()
            _LOGGER.debug(
                "%s: Connecting (attempt %s/%s); RSSI: %s",
                self.name,
                attempt,
                DEFAULT_ATTEMPTS,
                self.rssi,
            )
            try:
                async with asyncio.timeout(CONNECTION_TIMEOUT):
                    client = await establish_connection(
                        BleakClientWithServiceCache,
                        self._ble_device,
                        self.name,
                        self._disconnected,
                        use_services_cache=True,
                        ble_device_callback=lambda: self._ble_device,
                    )
                    self._client = client
                    self._resolve_characteristics(client.services)
                    if self._read_char is None:
                        raise CharacteristicMissingError(
                            "Read characteristic missing"
                        )
                    await client.start_notify(
                        self._read_char, self._notification_handler
                    )
            except RETRYABLE_EXCEPTIONS as ex:
                _LOGGER.debug(
                    "%s: Connection attempt %s/%s failed after %.2fs (%s: %s)",
                    self.name,
                    attempt,
                    DEFAULT_ATTEMPTS,
                    monotonic() - started,
                    type(ex).__name__,
                    str(ex) or "no additional detail",
                )
                raise
            self._reset_disconnect_timer()
            _LOGGER.debug(
                "%s: Connected and subscribed on attempt %s in %.2fs; RSSI: %s",
                self.name,
                attempt,
                monotonic() - started,
                self.rssi,
            )

    def _notification_handler(
        self, _sender: BleakGATTCharacteristic, data: bytearray
    ) -> None:
        """Handle notification responses."""
        if self._last_command is None:
            _LOGGER.debug(
                "%s: Notification received: Unknown: %s", self.name, data.hex(sep=":")
            )
            return

        responses_to_expect = [self._last_command] + [
            c.instance() for c in CctSmartBulbCommand if c != self._last_command.type
        ]

        reference_command = None
        for expected in responses_to_expect:
            is_match, new_value = expected.match_response(data.hex(sep=":"))

            if is_match:
                reference_command = expected
                break
        else:
            _LOGGER.debug(
                "%s: Notification received: Expected %s's response but got %s",
                self.name,
                self._last_command.name,
                data.hex(sep=":"),
            )
            return

        _LOGGER.debug(
            "%s: Notification received: %s response: %s",
            self.name,
            reference_command.name,
            data.hex(sep=":"),
        )
        if reference_command.type == self._last_command.type:
            self._response_event.set()

        if reference_command.type == CctSmartBulbCommand.SWITCH:
            self._state = replace(self._state, power=new_value == 1)
        elif reference_command.type == CctSmartBulbCommand.BRIGHTNESS:
            self._state = replace(self._state, brightness=new_value)
        elif reference_command.type == CctSmartBulbCommand.TEMPERATURE:
            self._state = replace(self._state, temperature=new_value)
        else:
            return

        self._fire_callbacks()

    def _reset_disconnect_timer(self) -> None:
        """Reset disconnect timer."""
        self._cancel_pending_disconnect_tasks()
        self._cancel_disconnect_timer()
        self._expected_disconnect = False
        self._disconnect_timer = self.loop.call_later(
            DISCONNECT_DELAY, self._disconnect
        )

    def _cancel_pending_disconnect_tasks(self) -> None:
        """Cancel idle disconnect tasks waiting behind an active operation."""
        current_task = asyncio.current_task()
        for task in tuple(self._disconnect_tasks):
            if task is not current_task and not task.done():
                task.cancel()

    def _cancel_disconnect_timer(self) -> None:
        """Cancel the idle disconnect timer."""
        if self._disconnect_timer:
            self._disconnect_timer.cancel()
            self._disconnect_timer = None

    def _disconnected(self, _client: BleakClientWithServiceCache) -> None:
        """Disconnected callback."""
        if self._expected_disconnect:
            _LOGGER.debug(
                "%s: Disconnected from device; RSSI: %s", self.name, self.rssi
            )
            return
        _LOGGER.warning(
            "%s: Device unexpectedly disconnected; RSSI: %s",
            self.name,
            self.rssi,
        )
        if self._client is _client:
            self._client = None
            self._read_char = None
            self._write_char = None
        self._cancel_disconnect_timer()

    def _disconnect(self) -> None:
        """Disconnect from device."""
        self._disconnect_timer = None
        self._disconnect_task = asyncio.create_task(
            self._execute_timed_disconnect(),
            name=f"{self.name} idle BLE disconnect",
        )
        self._disconnect_tasks.add(self._disconnect_task)
        self._disconnect_task.add_done_callback(self._disconnect_task_done)

    def _disconnect_task_done(self, task: asyncio.Task[None]) -> None:
        """Clear and report the idle disconnect task."""
        self._disconnect_tasks.discard(task)
        if self._disconnect_task is task:
            self._disconnect_task = None
        if not task.cancelled() and (error := task.exception()):
            _LOGGER.warning("%s: Idle disconnect failed: %s", self.name, error)

    async def _execute_timed_disconnect(self) -> None:
        """Execute timed disconnection."""
        _LOGGER.debug(
            "%s: Disconnecting after timeout of %s",
            self.name,
            DISCONNECT_DELAY,
        )
        async with self._operation_lock:
            await self._execute_disconnect()

    async def _execute_disconnect(self) -> None:
        """Execute disconnection."""
        self._cancel_disconnect_timer()
        self._cancel_pending_disconnect_tasks()
        async with self._connect_lock:
            read_char = self._read_char
            client = self._client
            self._expected_disconnect = True
            self._client = None
            self._read_char = None
            self._write_char = None
            if client is None:
                return
            if client.is_connected:
                if read_char:
                    try:
                        await client.stop_notify(read_char)
                    except BleakError as ex:
                        _LOGGER.debug("%s: GATT stop_notify failed: %s", self.name, ex)
                try:
                    await client.disconnect()
                except BleakError as ex:
                    _LOGGER.warning("%s: BLE disconnect failed: %s", self.name, ex)

    async def _send_command_locked(self, command: bytes) -> None:
        """Send command to device and read response."""
        for attempt in range(1, DEFAULT_ATTEMPTS + 1):
            try:
                await self._ensure_connected(attempt)
                await self._execute_command_locked(command)
                if self._last_command is not None:
                    try:
                        await asyncio.wait_for(
                            self._response_event.wait(), timeout=RESPONSE_TIMEOUT
                        )
                    except TimeoutError:
                        _LOGGER.debug(
                            "%s: GATT response timed out after %.1fs",
                            self.name,
                            RESPONSE_TIMEOUT,
                        )
                return
            except asyncio.CancelledError:
                await self._execute_disconnect()
                raise
            except RETRYABLE_EXCEPTIONS as ex:
                log = _LOGGER.error if attempt == DEFAULT_ATTEMPTS else _LOGGER.debug
                log(
                    "%s: GATT attempt %s/%s failed (%s: %s); disconnecting%s",
                    self.name,
                    attempt,
                    DEFAULT_ATTEMPTS,
                    type(ex).__name__,
                    str(ex) or "no additional detail",
                    " before retry" if attempt < DEFAULT_ATTEMPTS else "",
                )
                await self._execute_disconnect()
                if attempt == DEFAULT_ATTEMPTS:
                    raise
                await asyncio.sleep(BLEAK_BACKOFF_TIME * attempt)

    async def _send_command(
        self,
        command: CctSmartBulbCommandInstance | str | bytes,
        state_update: Callable[
            [LexmanCCTSmartBulbState], LexmanCCTSmartBulbState
        ] | None = None,
    ) -> None:
        """Send command to device and read response."""
        if isinstance(command, CctSmartBulbCommandInstance):
            _command_bytes = command.request_bytes
            if _command_bytes is None:
                raise ValueError("Cannot send command without request bytes")
            command_instance = command
        elif isinstance(command, str):
            _command_bytes = bytes.fromhex(command.replace(":", ""))
            command_instance = None
        else:
            _command_bytes = command
            command_instance = None
        async with self._operation_lock:
            self._last_command = command_instance
            self._response_event.clear()
            try:
                await self._send_command_locked(_command_bytes)
                if state_update:
                    self._state = state_update(self._state)
            except BleakNotFoundError:
                _LOGGER.error(
                    "%s: device not found, no longer in range, or poor RSSI: %s",
                    self.name,
                    self.rssi,
                    exc_info=True,
                )
                raise
            except CharacteristicMissingError as ex:
                await self._execute_disconnect()
                _LOGGER.error(
                    "%s: GATT characteristic unavailable: %s; RSSI: %s",
                    self.name,
                    ex,
                    self.rssi,
                )
                raise

    async def _execute_command_locked(self, command: bytes) -> None:
        """Execute command and read response."""
        client = self._client
        read_char = self._read_char
        write_char = self._write_char
        if client is None or not client.is_connected:
            raise BleakError("BLE client is not connected")
        if not read_char:
            raise CharacteristicMissingError("Read characteristic missing")
        if not write_char:
            raise CharacteristicMissingError("Write characteristic missing")
        _LOGGER.debug("%s: GATT write started", self.name)
        async with asyncio.timeout(GATT_OPERATION_TIMEOUT):
            await client.write_gatt_char(
                write_char, command, response=WRITE_WITH_RESPONSE
            )
        _LOGGER.debug("%s: GATT write completed", self.name)

    def _resolve_characteristics(self, services: BleakGATTServiceCollection) -> None:
        """Resolve characteristics."""
        read_char = services.get_characteristic(READ_CHAR_UUID)
        if read_char is None:
            raise CharacteristicMissingError("Read characteristic missing")

        write_char = services.get_characteristic(WRITE_CHAR_UUID)
        if write_char is None:
            raise CharacteristicMissingError("Write characteristic missing")
        self._read_char = read_char
        self._write_char = write_char
