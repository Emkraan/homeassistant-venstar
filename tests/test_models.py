"""Differences between thermostat models."""

from __future__ import annotations

import pytest

from custom_components.venstar.colortouch import Identity, Thermostat, VenstarResponseError

from .conftest import CLIMATE


def identity(model: str | None = "COLORTOUCH", firmware: str = "5.1", api: int = 7) -> Identity:
    answer = {"api_ver": api, "type": "residential", "firmware": firmware}
    if model:
        answer["model"] = model
    return Identity.from_answer(answer)


@pytest.mark.parametrize(
    ("model", "firmware", "info", "fahrenheit"),
    [
        ("COLORTOUCH", "5.1", {"tempunits": 0, "heattempmax": 99}, True),
        ("COLORTOUCH", "5.1", {"tempunits": 1, "heattempmax": 37}, False),
        ("VYG-3900", "5.1", {"tempunits": 0, "heattempmax": 99}, True),
        # Explorer models report Celsius whatever they show, until firmware 5.28.
        ("T2000", "4.38", {"tempunits": 0, "heattempmax": 37}, False),
        ("T3700", "5.27", {"tempunits": 0, "heattempmax": 37}, False),
        ("T3700", "5.28", {"tempunits": 0, "heattempmax": 99}, True),
        # Unknown models: the limit gives the unit away.
        ("SOMETHING", "1.0", {"tempunits": 1, "heattempmax": 99}, True),
        ("SOMETHING", "1.0", {"tempunits": 0, "heattempmax": 37}, False),
    ],
)
def test_temperature_unit(model, firmware, info, fahrenheit):
    assert Thermostat(identity(model, firmware), info=info).is_fahrenheit is fahrenheit


def test_api_version_5_reports_humidity_setpoints_under_other_names():
    device = Thermostat(
        identity(None, api=5), info={"hum_active": 60, "dehum_setpoint": 30, "hum_setpoint": 1}
    )
    assert device.identity.model == "COLORTOUCH (LEGACY)"
    assert device.identity.firmware_text == "4.08"
    assert device.hum_setpoint == 30
    assert device.dehum_setpoint == 60


async def test_api_version_5_settings_are_asked_under_the_reported_name(hass, thermostat, setup):
    thermostat.root = {"api_ver": 5, "type": "residential"}
    thermostat.settings = {"dehum_setpoint": 30, "hum_active": 60}
    entry = await setup()
    assert entry.runtime_data.thermostat.hum_setpoint == 30
    assert entry.runtime_data.thermostat.dehum_setpoint == 60


@pytest.mark.parametrize("answer", [{}, {"api_ver": 2, "type": "residential"}, {"api_ver": "x"}])
def test_other_devices_are_refused(answer):
    with pytest.raises(VenstarResponseError):
        Identity.from_answer(answer)


async def test_settings_missing_from_the_state_are_read_one_by_one(hass, thermostat, setup):
    for name in ("tempunits", "schedule", "away"):
        thermostat.settings[name] = thermostat.info.pop(name)
    thermostat.settings["away"] = 1
    entry = await setup()
    assert hass.states.get(CLIMATE).attributes["preset_mode"] == "away"
    assert entry.runtime_data.thermostat.is_fahrenheit
    # The unit is needed before the entities exist, and only once.
    asked = [request.query.get("q") for request in thermostat.requests]
    assert asked.index("tempunits") == 2
    assert asked.count("tempunits") == 1
    await hass.services.async_call(
        "climate",
        "set_preset_mode",
        {"entity_id": CLIMATE, "preset_mode": "temperature"},
        blocking=True,
    )
    assert thermostat.settings["away"] == 0
    assert hass.states.get(CLIMATE).attributes["preset_mode"] == "temperature"


async def test_without_a_space_temperature_the_sensor_is_used(hass, thermostat, setup):
    del thermostat.info["spacetemp"]
    await setup()
    assert hass.states.get(CLIMATE).attributes["current_temperature"] == 21.0
