"""Light entity for Lexman CCT bulbs."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging

from bleak import BleakError
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import ADDRESS, BluetoothCallbackMatcher
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ColorMode,
    LightEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from .ble import LexmanBulb
from .const import DOMAIN, TEMP_MAX, TEMP_MIN

_LOGGER = logging.getLogger(__name__)
SCAN_INTERVAL = timedelta(minutes=2)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities) -> None:
    """Set up the Lexman light entity."""
    address = entry.data[CONF_ADDRESS]
    ble_device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if ble_device is None:
        raise HomeAssistantError(
            f"No connectable Bluetooth device found for {address}; check the adapter or ESPHome proxy"
        )

    domain_data = hass.data.setdefault(DOMAIN, {})
    connection_lock = domain_data.get("_connection_lock")
    if connection_lock is None:
        connection_lock = asyncio.Lock()
        domain_data["_connection_lock"] = connection_lock

    bulb = LexmanBulb(ble_device, connection_lock)

    def _async_update_ble(service_info, _change) -> None:
        """Refresh the BLEDevice path from Home Assistant's advertisement cache."""
        bulb.set_ble_device(service_info.device)

    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            _async_update_ble,
            BluetoothCallbackMatcher({ADDRESS: address}),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )
    )
    entry.async_on_unload(bulb.stop)

    async def async_update_data():
        try:
            return await bulb.refresh()
        except (BleakError, OSError, TimeoutError, RuntimeError) as err:
            raise UpdateFailed(f"Could not communicate with Lexman bulb: {err}") from err

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name=f"Lexman {address}",
        update_method=async_update_data,
        update_interval=SCAN_INTERVAL,
    )
    async_add_entities([LexmanLight(entry, bulb, coordinator)])
    refresh_task = hass.async_create_task(coordinator.async_refresh())
    entry.async_on_unload(refresh_task.cancel)


class LexmanLight(LightEntity):
    """Represent a Bluetooth Lexman CCT bulb."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_color_modes = {ColorMode.COLOR_TEMP}
    _attr_color_mode = ColorMode.COLOR_TEMP

    def __init__(self, entry: ConfigEntry, bulb: LexmanBulb, coordinator) -> None:
        self._entry = entry
        self._bulb = bulb
        self._coordinator = coordinator
        self._attr_unique_id = entry.data[CONF_ADDRESS].lower()
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.data[CONF_ADDRESS].lower())},
            name=entry.data.get(CONF_NAME, entry.title),
            manufacturer="Lexman",
            model="CCT smart bulb",
        )

    @property
    def available(self) -> bool:
        return self._coordinator.last_update_success

    @property
    def is_on(self) -> bool | None:
        return self._coordinator.data.get("power") if self._coordinator.data else None

    @property
    def brightness(self) -> int | None:
        return self._coordinator.data.get("brightness") if self._coordinator.data else None

    @property
    def color_temp_kelvin(self) -> int | None:
        return self._coordinator.data.get("temperature") if self._coordinator.data else None

    @property
    def min_color_temp_kelvin(self) -> int:
        return TEMP_MIN

    @property
    def max_color_temp_kelvin(self) -> int:
        return TEMP_MAX

    async def async_turn_on(self, **kwargs) -> None:
        """Turn on and apply supplied brightness or white temperature."""
        try:
            if ATTR_BRIGHTNESS in kwargs:
                await self._bulb.set_brightness(kwargs[ATTR_BRIGHTNESS])
            if ATTR_COLOR_TEMP_KELVIN in kwargs:
                await self._bulb.set_temperature(kwargs[ATTR_COLOR_TEMP_KELVIN])
            await self._bulb.set_power(True)
            await self._coordinator.async_request_refresh()
        except (BleakError, OSError, TimeoutError, RuntimeError) as err:
            raise HomeAssistantError(f"Could not control Lexman bulb: {err}") from err

    async def async_turn_off(self, **kwargs) -> None:
        """Turn off the bulb."""
        try:
            await self._bulb.set_power(False)
            await self._coordinator.async_request_refresh()
        except (BleakError, OSError, TimeoutError, RuntimeError) as err:
            raise HomeAssistantError(f"Could not control Lexman bulb: {err}") from err
