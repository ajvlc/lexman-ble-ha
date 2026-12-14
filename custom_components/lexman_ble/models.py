"""The lexman BLE integration models."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .vendor import LexmanCCTSmartBulb


@dataclass
class LexmanCCTSmartBulbData:
    """Data for the lexman ble integration."""

    title: str
    device: LexmanCCTSmartBulb
    coordinator: DataUpdateCoordinator[None]
