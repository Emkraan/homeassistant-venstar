"""Alerts of the thermostat."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ALERTS, VenstarConfigEntry
from .entity import VenstarEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VenstarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add an entity for each alert, once the alerts have been read."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def add_new() -> None:
        names = [alert["name"] for alert in coordinator.thermostat.alerts or [] if "name" in alert]
        new = [name for name in dict.fromkeys(names) if name not in known]
        known.update(new)
        if new:
            async_add_entities(VenstarAlert(entry, name) for name in new)

    entry.async_on_unload(coordinator.async_add_listener(add_new))
    add_new()


class VenstarAlert(VenstarEntity, BinarySensorEntity):
    """One alert."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _source = ALERTS

    def __init__(self, entry: VenstarConfigEntry, name: str) -> None:
        """Create the alert."""
        super().__init__(entry)
        self._alert = name
        self._attr_name = name
        self._attr_unique_id = f"{entry.entry_id}_{name.replace(' ', '_')}"

    @property
    def is_on(self) -> bool | None:
        """Return whether the alert is active."""
        for alert in self.thermostat.alerts or []:
            if alert.get("name") == self._alert:
                return alert.get("active")
        return None
