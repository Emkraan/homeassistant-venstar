"""An entry, its device and its entities have to survive the change from the built-in integration.

The expected values are written out on purpose. They are the formats of homeassistant/components/
venstar in Home Assistant 2026.12.4 and must never follow a change in this code.
"""

from __future__ import annotations

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.venstar.config_flow import VenstarConfigFlow

from .conftest import CLIMATE, ENTRY_ID, make_entry

UNIQUE_IDS = {
    ("climate", "0123456789abcdef"),
    ("sensor", "0123456789abcdef_Thermostat_temp"),
    ("sensor", "0123456789abcdef_Thermostat_hum"),
    ("sensor", "0123456789abcdef_Space_Temp_temp"),
    ("sensor", "0123456789abcdef_Remote_1_temp"),
    ("sensor", "0123456789abcdef_Remote_1_co2"),
    ("sensor", "0123456789abcdef_Remote_1_iaq"),
    ("sensor", "0123456789abcdef_Remote_1_battery"),
    ("sensor", "0123456789abcdef_heat1_runtime"),
    ("sensor", "0123456789abcdef_heat2_runtime"),
    ("sensor", "0123456789abcdef_cool1_runtime"),
    ("sensor", "0123456789abcdef_cool2_runtime"),
    ("sensor", "0123456789abcdef_aux1_runtime"),
    ("sensor", "0123456789abcdef_aux2_runtime"),
    ("sensor", "0123456789abcdef_fc_runtime"),
    ("sensor", "0123456789abcdef_ov_runtime"),
    ("sensor", "0123456789abcdef_filterHours_filterHours"),
    ("sensor", "0123456789abcdef_filterDays_filterDays"),
    ("sensor", "0123456789abcdef_schedulepart_schedulepart"),
    ("sensor", "0123456789abcdef_activestage_activestage"),
    ("binary_sensor", "0123456789abcdef_Air_Filter"),
    ("binary_sensor", "0123456789abcdef_UV_Lamp"),
    ("binary_sensor", "0123456789abcdef_Service"),
}


@pytest.fixture
def full_device(thermostat):
    """A device that reports every kind of value."""
    thermostat.sensors.append(
        {"name": "Remote 1", "type": "Remote", "temp": 68.0, "co2": 600, "iaq": 40, "battery": 90}
    )
    thermostat.runtimes[-1] |= {"ov": 3, "filterHours": 12345, "filterDays": 21}
    return thermostat


async def test_unique_ids(hass, full_device, setup):
    await setup()
    entries = er.async_entries_for_config_entry(er.async_get(hass), ENTRY_ID)
    assert {(entry.domain, entry.unique_id) for entry in entries} == UNIQUE_IDS
    assert {entry.platform for entry in entries} == {"venstar"}


async def test_device(hass, full_device, setup):
    await setup()
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), ENTRY_ID)
    assert len(devices) == 1
    device = devices[0]
    assert device.identifiers == {("venstar", "0123456789abcdef")}
    assert device.name == "Demo"
    assert device.manufacturer == "Venstar"
    assert device.model == "COLORTOUCH-residential"
    assert device.sw_version == "5.01"


async def test_default_entity_ids_and_values(hass, full_device, setup):
    await setup()
    expected = {
        "sensor.demo_thermostat_humidity": "41",
        "sensor.demo_remote_1_co2": "600",
        "sensor.demo_remote_1_iaq": "40",
        "sensor.demo_remote_1_battery": "90",
        "sensor.demo_heating_stage_1_runtime": "33",
        "sensor.demo_override_runtime": "3",
        "sensor.demo_filter_installation_time": "123.45",
        "sensor.demo_filter_usage": "21",
        "sensor.demo_schedule_part": "inactive",
        "sensor.demo_active_stage": "idle",
        "binary_sensor.demo_air_filter": "on",
        "binary_sensor.demo_uv_lamp": "off",
        "binary_sensor.demo_service": "off",
    }
    assert {key: hass.states.get(key).state for key in expected} == expected


async def test_climate_attributes(hass, thermostat, setup):
    thermostat.info |= {"hum_setpoint": 30, "dehum_setpoint": 99}
    await setup()
    state = hass.states.get(CLIMATE)
    assert state.state == "heat"
    expected = {
        "hvac_modes": ["heat", "cool", "off", "auto"],
        "fan_modes": ["on", "auto"],
        "preset_modes": ["none", "away", "temperature"],
        "min_humidity": 0,
        "max_humidity": 60,
        "temperature": 20.5,
        "current_humidity": 41,
        "humidity": 30,
        "fan_mode": "auto",
        "hvac_action": "idle",
        "preset_mode": "temperature",
        "fan_state": 0,
        "hvac_mode": 0,
        "friendly_name": "Demo",
    }
    assert {key: state.attributes[key] for key in expected} == expected


@pytest.mark.parametrize(
    "extra",
    [
        # User flow without credentials, and with everything.
        {},
        {"username": "user", "password": "secret", "pin": "1234"},
        # YAML import, which stores the missing values as None.
        {"username": None, "password": None, "pin": None},
    ],
)
async def test_entry_data_of_the_built_in_integration(hass, thermostat, setup, extra):
    thermostat.username, thermostat.password = extra.get("username"), extra.get("password")
    entry = await setup(make_entry(thermostat, **extra))
    assert entry.state is ConfigEntryState.LOADED
    assert VenstarConfigFlow.VERSION == 1
    assert VenstarConfigFlow.MINOR_VERSION == 1
    assert (entry.version, entry.minor_version) == (1, 1)
