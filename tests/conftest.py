"""Shared fixtures."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.venstar.const import DOMAIN

from .fake_thermostat import FakeThermostat

ENTRY_ID = "0123456789abcdef"
CLIMATE = "climate.demo"


@pytest.fixture(autouse=True)
def _fast(socket_enabled: None):
    """Real sockets on the loopback address, short timeout, no pause between slow reads."""
    with (
        patch("custom_components.venstar.const.REQUEST_TIMEOUT", 0.25),
        patch("custom_components.venstar.const.SLOW_READ_PAUSE", 0),
    ):
        yield


@pytest.fixture
async def thermostat(hass: HomeAssistant) -> AsyncIterator[FakeThermostat]:
    """A running fake thermostat without authentication."""
    device = FakeThermostat()
    await device.start()
    yield device
    await device.stop()


def make_entry(device: FakeThermostat, **data: object) -> MockConfigEntry:
    """Create an entry with the data the built-in integration stores."""
    return MockConfigEntry(
        domain=DOMAIN,
        entry_id=ENTRY_ID,
        version=1,
        title="Demo",
        data={"host": device.host, "ssl": False, **data},
    )


async def settle(hass: HomeAssistant) -> None:
    """Wait for everything, the slow reads in the background included."""
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
def setup(hass: HomeAssistant, thermostat: FakeThermostat) -> Callable[..., Awaitable]:
    """Set up an entry for the fake thermostat and finish the warm-up."""

    async def run(entry: MockConfigEntry | None = None) -> MockConfigEntry:
        entry = entry or make_entry(thermostat)
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await settle(hass)
        return entry

    return run


async def poll(hass: HomeAssistant, entry: MockConfigEntry, times: int = 1) -> None:
    """Run routine polls."""
    for _ in range(times):
        await entry.runtime_data.async_refresh()
        await settle(hass)
