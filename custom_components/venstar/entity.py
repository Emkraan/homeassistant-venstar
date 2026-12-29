"""Base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .colortouch import Thermostat
from .const import DOMAIN
from .coordinator import VenstarConfigEntry, VenstarCoordinator


class VenstarEntity(CoordinatorEntity[VenstarCoordinator]):
    """Entity of one thermostat."""

    _attr_has_entity_name = True
    # Slow read the value comes from. None: the routine poll.
    _source: str | None = None

    def __init__(self, entry: VenstarConfigEntry) -> None:
        """Attach the entity to the device of the config entry."""
        super().__init__(entry.runtime_data)
        thermostat = self.thermostat
        identity = thermostat.identity
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=thermostat.name,
            manufacturer="Venstar",
            model=f"{identity.model}-{identity.kind}",
            sw_version=identity.firmware_text,
        )

    @property
    def thermostat(self) -> Thermostat:
        """Return the last known values."""
        return self.coordinator.thermostat

    @property
    def available(self) -> bool:
        """Follow the poll, and the slow read when the value comes from one."""
        return super().available and (
            self._source is None or self.coordinator.source_available(self._source)
        )
