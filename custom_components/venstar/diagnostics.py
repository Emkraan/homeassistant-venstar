"""Diagnostics download."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PIN, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .coordinator import VenstarConfigEntry

TO_REDACT = {CONF_HOST, CONF_USERNAME, CONF_PASSWORD, CONF_PIN}
# The name set on the thermostat often says where it hangs.
TO_REDACT_INFO = {"name"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: VenstarConfigEntry
) -> dict[str, Any]:
    """Return the last answers of the thermostat and how reading them went."""
    coordinator = entry.runtime_data
    thermostat = coordinator.thermostat
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "identity": asdict(thermostat.identity),
        "info": async_redact_data(thermostat.info, TO_REDACT_INFO),
        "settings": dict(thermostat.settings),
        "sensors": thermostat.sensors,
        "alerts": thermostat.alerts,
        "latest_runtimes": thermostat.runtimes[-1] if thermostat.runtimes else None,
        "polling": {
            "last_poll_ok": coordinator.last_update_success and not coordinator.failed_polls,
            "failed_polls_in_a_row": coordinator.failed_polls,
            "connections_since_setup": coordinator.client.connections,
            "failed_slow_reads_in_a_row": {
                key: read.failures for key, read in coordinator.slow_reads.items()
            },
        },
    }
