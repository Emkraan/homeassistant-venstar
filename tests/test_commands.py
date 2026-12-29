"""Commands: one request, confirmed, repeated only when they did not arrive."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from .conftest import CLIMATE, make_entry, poll, settle
from .fake_thermostat import LOST, REFUSED, UNANSWERED, FakeThermostat

CONTROL = "/control"
INFO = "/query/info"


@pytest.fixture(autouse=True)
def _fahrenheit(hass):
    hass.config.units = US_CUSTOMARY_SYSTEM


async def call(hass, service: str, **data) -> None:
    await hass.services.async_call(
        "climate", service, {"entity_id": CLIMATE, **data}, blocking=True
    )


def sent(device: FakeThermostat) -> list[dict[str, str]]:
    return [request.form for request in device.posts()]


async def test_mode_and_setpoint_go_out_in_one_command(hass, thermostat, setup):
    thermostat.info["mode"] = 0
    await setup()
    thermostat.reset_counts()
    await call(hass, "set_temperature", hvac_mode="heat", temperature=72)
    assert sent(thermostat) == [{"mode": "1", "heattemp": "72.0", "cooltemp": "76.0"}]
    # The command and the read that confirms it.
    assert thermostat.connections == 2
    state = hass.states.get(CLIMATE)
    assert state.state == "heat"
    assert state.attributes["temperature"] == 72


async def test_mode_and_setpoint_for_cooling(hass, thermostat, setup):
    await setup()
    await call(hass, "set_temperature", hvac_mode="cool", temperature=74)
    assert sent(thermostat) == [{"mode": "2", "heattemp": "69.0", "cooltemp": "74.0"}]


async def test_setpoint_alone_keeps_the_mode(hass, thermostat, setup):
    await setup()
    await call(hass, "set_temperature", temperature=70)
    assert sent(thermostat) == [{"heattemp": "70.0", "cooltemp": "76.0"}]
    assert hass.states.get(CLIMATE).attributes["temperature"] == 70


async def test_range_in_auto_mode_respects_the_delta(hass, thermostat, setup):
    thermostat.info["mode"] = 3
    await setup()
    await call(hass, "set_temperature", target_temp_low=68, target_temp_high=74)
    assert sent(thermostat) == [{"heattemp": "68.0", "cooltemp": "74.0"}]
    thermostat.reset_counts()
    with pytest.raises(ServiceValidationError, match="at least 2 degrees"):
        await call(hass, "set_temperature", target_temp_low=73, target_temp_high=74)
    assert thermostat.connections == 0


async def test_setpoint_without_mode_while_off_is_an_error(hass, thermostat, setup):
    thermostat.info["mode"] = 0
    await setup()
    thermostat.reset_counts()
    with pytest.raises(ServiceValidationError, match="thermostat is off"):
        await call(hass, "set_temperature", temperature=70)
    assert thermostat.connections == 0


async def test_single_temperature_in_auto_mode_is_an_error(hass, thermostat, setup):
    thermostat.info["mode"] = 3
    await setup()
    with pytest.raises(ServiceValidationError, match="low and a high"):
        await call(hass, "set_temperature", temperature=70)


async def test_unanswered_command_that_was_applied_is_not_sent_twice(hass, thermostat, setup):
    thermostat.info["mode"] = 0
    await setup()
    thermostat.reset_counts()
    thermostat.fail_next(CONTROL, UNANSWERED)
    await call(hass, "set_temperature", hvac_mode="heat", temperature=72)
    assert len(thermostat.posts()) == 1
    assert hass.states.get(CLIMATE).attributes["temperature"] == 72


async def test_unanswered_command_that_was_lost_is_sent_once_more(hass, thermostat, setup):
    thermostat.info["mode"] = 0
    await setup()
    thermostat.reset_counts()
    thermostat.fail_next(CONTROL, LOST)
    await call(hass, "set_temperature", hvac_mode="heat", temperature=72)
    assert [request.path for request in thermostat.requests] == [CONTROL, INFO, CONTROL, INFO]
    assert sent(thermostat)[0] == sent(thermostat)[1]
    assert hass.states.get(CLIMATE).attributes["temperature"] == 72


async def test_command_that_never_arrives_raises_and_shows_the_truth(hass, thermostat, setup):
    await setup()
    thermostat.reset_counts()
    thermostat.fail_always(CONTROL, LOST)
    with pytest.raises(HomeAssistantError, match="still does not show"):
        await call(hass, "set_temperature", temperature=72)
    assert len(thermostat.posts()) == 2
    state = hass.states.get(CLIMATE)
    assert state.state == "heat"
    assert state.attributes["temperature"] == 69


async def test_accepted_command_without_effect_raises(hass, thermostat, setup):
    await setup()
    thermostat.ignore_commands = True
    with pytest.raises(HomeAssistantError, match="still does not show"):
        await call(hass, "set_hvac_mode", hvac_mode="cool")
    assert hass.states.get(CLIMATE).state == "heat"


async def test_refused_command_raises_with_the_reason(hass, thermostat, setup):
    await setup()
    thermostat.reset_counts()
    thermostat.fail_next(CONTROL, REFUSED)
    with pytest.raises(HomeAssistantError, match="Not now"):
        await call(hass, "set_temperature", temperature=72)
    assert len(thermostat.posts()) == 1


async def test_command_that_cannot_be_confirmed_raises_and_is_not_repeated(hass, thermostat, setup):
    await setup()
    thermostat.reset_counts()
    thermostat.fail_always(INFO, LOST)
    with pytest.raises(HomeAssistantError, match="could not be read afterwards"):
        await call(hass, "set_temperature", temperature=72)
    assert len(thermostat.posts()) == 1


async def test_rounding_by_the_thermostat_counts_as_applied(hass, thermostat, setup):
    thermostat.step = 1.0
    await setup()
    thermostat.reset_counts()
    await call(hass, "set_temperature", temperature=71.4)
    assert len(thermostat.posts()) == 1
    assert hass.states.get(CLIMATE).attributes["temperature"] == 71


async def test_command_makes_a_silent_thermostat_available_again(hass, thermostat, setup):
    entry = await setup()
    thermostat.fail_always(INFO, LOST)
    await poll(hass, entry, 4)
    assert hass.states.get(CLIMATE).state == "unavailable"
    thermostat.fail_always(INFO, None)
    await hass.data["entity_components"]["climate"].get_entity(CLIMATE).async_set_hvac_mode("cool")
    assert hass.states.get(CLIMATE).state == "cool"


async def test_command_goes_before_waiting_reads_and_nothing_runs_in_parallel(
    hass, thermostat, setup
):
    entry = await setup()
    client = entry.runtime_data.client
    thermostat.reset_counts()
    thermostat.delay = 0.05
    reads = [asyncio.create_task(client.collection("sensors")) for _ in range(4)]
    await asyncio.sleep(0.02)
    await asyncio.gather(
        call(hass, "set_temperature", temperature=70),
        call(hass, "set_fan_mode", fan_mode="on"),
        *reads,
    )
    order = [request.path for request in thermostat.requests]
    assert order == ["/query/sensors", CONTROL, INFO, CONTROL, INFO] + ["/query/sensors"] * 3
    assert thermostat.most_open == 1


async def test_polls_commands_and_config_flow_share_one_line(hass, thermostat, setup):
    entry = await setup()
    thermostat.reset_counts()
    thermostat.delay = 0.02
    result = await hass.config_entries.flow.async_init(
        "venstar", context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    await asyncio.gather(
        entry.runtime_data.async_refresh(),
        call(hass, "set_temperature", temperature=70),
        call(hass, "set_hvac_mode", hvac_mode="off"),
        hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": thermostat.host, "ssl": False}
        ),
    )
    await settle(hass)
    assert thermostat.connections > 7
    assert thermostat.most_open == 1


async def test_fan_mode(hass, thermostat, setup):
    await setup()
    await call(hass, "set_fan_mode", fan_mode="on")
    assert sent(thermostat) == [{"fan": "1"}]
    assert hass.states.get(CLIMATE).attributes["fan_mode"] == "on"


async def test_presets_change_the_schedule_first(hass, thermostat, setup):
    thermostat.info["schedule"] = 1
    await setup()
    assert hass.states.get(CLIMATE).attributes["preset_mode"] == "none"
    await call(hass, "set_preset_mode", preset_mode="away")
    assert sent(thermostat) == [{"schedule": "0"}, {"away": "1"}]
    assert hass.states.get(CLIMATE).attributes["preset_mode"] == "away"
    thermostat.reset_counts()
    await call(hass, "set_preset_mode", preset_mode="none")
    assert sent(thermostat) == [{"away": "0"}, {"schedule": "1"}]
    assert hass.states.get(CLIMATE).attributes["preset_mode"] == "none"
    thermostat.reset_counts()
    await call(hass, "set_preset_mode", preset_mode="temperature")
    assert sent(thermostat) == [{"schedule": "0"}]


async def test_commercial_model_has_no_away_mode(hass, thermostat, setup):
    thermostat.root["type"] = "commercial"
    del thermostat.info["away"]
    await setup()
    assert "away" not in {request.query.get("q") for request in thermostat.requests}
    with pytest.raises(ServiceValidationError, match="commercial"):
        await call(hass, "set_preset_mode", preset_mode="away")
    await call(hass, "set_preset_mode", preset_mode="none")
    assert sent(thermostat) == [{"schedule": "1"}]


async def test_humidity_setpoint_read_from_the_settings(hass, thermostat, setup):
    thermostat.settings = {"hum_setpoint": 30, "dehum_setpoint": 55}
    await setup()
    await call(hass, "set_humidity", humidity=40)
    assert sent(thermostat) == [{"tempunits": "0", "hum_setpoint": "40", "dehum_setpoint": "55"}]
    assert hass.states.get(CLIMATE).attributes["humidity"] == 40


async def test_pin_goes_with_every_request(hass, thermostat, setup):
    thermostat.pin = "0042"
    await setup(make_entry(thermostat, pin="42"))
    await call(hass, "set_temperature", temperature=70)
    assert {request.query.get("pin") for request in thermostat.requests} == {"0042"}


async def test_queued_command_does_not_bring_back_the_old_setpoint(hass, thermostat, setup):
    await setup()
    thermostat.delay = 0.02
    await asyncio.gather(
        call(hass, "set_temperature", hvac_mode="heat", temperature=72),
        call(hass, "set_hvac_mode", hvac_mode="cool"),
    )
    assert [form["heattemp"] for form in sent(thermostat)] == ["72.0", "72.0"]
    assert thermostat.info["mode"] == 2
    assert thermostat.info["heattemp"] == 72


async def test_queued_setpoint_goes_to_the_mode_set_just_before(hass, thermostat, setup):
    await setup()
    thermostat.delay = 0.02
    await asyncio.gather(
        call(hass, "set_hvac_mode", hvac_mode="cool"),
        call(hass, "set_temperature", temperature=74),
    )
    assert thermostat.info["mode"] == 2
    assert (thermostat.info["heattemp"], thermostat.info["cooltemp"]) == (69, 74)


async def test_command_behind_a_poll_uses_what_the_poll_reads(hass, thermostat, setup):
    entry = await setup()
    # Changed on the thermostat itself since the last poll.
    thermostat.info["heattemp"] = 65.0
    thermostat.delay = 0.05
    refresh = asyncio.create_task(entry.runtime_data.async_refresh())
    await asyncio.sleep(0.02)
    await call(hass, "set_hvac_mode", hvac_mode="cool")
    await refresh
    assert sent(thermostat) == [{"mode": "2", "heattemp": "65.0", "cooltemp": "76.0"}]
