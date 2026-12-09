"""Config flow for Lexman BLE CCT bulbs."""

from __future__ import annotations

import re

from homeassistant import config_entries
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResult
import voluptuous as vol

from .const import DOMAIN


class LexmanConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle setup from Bluetooth discovery or by address."""

    VERSION = 1

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> FlowResult:
        """Start setup after Home Assistant discovers the bulb."""
        await self.async_set_unique_id(discovery_info.address.lower())
        self._abort_if_unique_id_configured()
        self.context["title_placeholders"] = {
            "name": discovery_info.name or "Lexman CCT bulb"
        }
        self._discovery_info = discovery_info
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(self, user_input=None) -> FlowResult:
        """Confirm a discovered device."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._discovery_info.name or "Lexman CCT bulb",
                data={
                    CONF_ADDRESS: self._discovery_info.address,
                    CONF_NAME: self._discovery_info.name or "Lexman CCT bulb",
                },
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={
                "name": self._discovery_info.name or "Lexman CCT bulb"
            },
        )

    async def async_step_user(self, user_input=None) -> FlowResult:
        """Allow setup using the address from a Bluetooth scan."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper()
            if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", address):
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                await self.async_set_unique_id(address.lower())
                self._abort_if_unique_id_configured()
                self._address = address
                self._name = user_input.get(CONF_NAME, "").strip() or "Lexman CCT bulb"
                return await self.async_step_link()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): str,
                    vol.Optional(CONF_NAME, default="Lexman CCT bulb"): str,
                }
            ),
            errors=errors,
        )

    async def async_step_link(self, user_input=None) -> FlowResult:
        """Check that Home Assistant can see the configured Bluetooth device."""
        device = bluetooth.async_ble_device_from_address(
            self.hass, self._address, connectable=True
        )
        if device is None:
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema(
                    {
                        vol.Required(CONF_ADDRESS, default=self._address): str,
                        vol.Optional(CONF_NAME, default=self._name): str,
                    }
                ),
                errors={"base": "device_not_found"},
            )
        return self.async_create_entry(
            title=self._name,
            data={CONF_ADDRESS: self._address, CONF_NAME: self._name},
        )
