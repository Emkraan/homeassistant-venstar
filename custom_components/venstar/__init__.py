"""Venstar ColorTouch and Explorer thermostats over their local API."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import VenstarConfigEntry, VenstarCoordinator, create_client

PLATFORMS = [Platform.BINARY_SENSOR, Platform.CLIMATE, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: VenstarConfigEntry) -> None:
    """Set up a thermostat."""
    client = create_client(hass, entry.data)
    entry.async_on_unload(client.close)
    coordinator = VenstarCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_start_warm_up()


async def async_unload_entry(hass: HomeAssistant, entry: VenstarConfigEntry) -> None:
    """Unload a thermostat."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
