"""How often the thermostat is asked, and what happens when it does not answer."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed

from .conftest import CLIMATE, make_entry, poll, settle
from .fake_thermostat import DROPPED, LOST, FakeThermostat

INFO = "/query/info"
SPACE = "sensor.demo_space_temperature"
BODY = "sensor.demo_thermostat_temperature"
FILTER = "binary_sensor.demo_air_filter"


def paths(device: FakeThermostat) -> list[str]:
    return [request.query.get("q") or request.path for request in device.requests]


async def test_setup_reads_everything_once_and_one_at_a_time(hass, thermostat, setup):
    entry = await setup()
    assert entry.state is ConfigEntryState.LOADED
    assert paths(thermostat) == [
        "/",
        INFO,
        "/query/sensors",
        "/query/alerts",
        "/query/runtimes",
        "hum_setpoint",
        "dehum_setpoint",
    ]
    assert thermostat.most_open == 1


async def test_routine_poll_is_one_connection(hass, thermostat, setup):
    entry = await setup()
    for _ in range(4):
        thermostat.reset_counts()
        await poll(hass, entry)
        assert thermostat.connections == 1
        assert paths(thermostat) == [INFO]


async def test_routine_poll_is_one_connection_with_digest(hass, thermostat, setup):
    thermostat.username, thermostat.password = "user", "secret"
    entry = await setup(make_entry(thermostat, username="user", password="secret"))
    # Only the very first request had to learn the nonce.
    assert thermostat.unauthorized == 1
    thermostat.reset_counts()
    await poll(hass, entry, 4)
    assert thermostat.connections == 4
    counts = [int(count, 16) for _, count in thermostat.auth_counts]
    assert counts == list(range(1, len(counts) + 1))


async def test_the_clock_starts_the_poll(hass, thermostat, setup, freezer):
    await setup()
    thermostat.reset_counts()
    thermostat.info["spacetemp"] = 80.0
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass, dt_util.utcnow())
    await settle(hass)
    assert thermostat.connections == 1
    assert hass.states.get(CLIMATE).attributes["current_temperature"] == 26.5


async def test_at_most_one_slow_read_goes_with_a_poll(hass, thermostat, setup):
    entry = await setup()
    seen: dict[str, list[int]] = {}
    for number in range(1, 62):
        thermostat.reset_counts()
        await poll(hass, entry)
        extra = paths(thermostat)[1:]
        assert len(extra) <= 1
        for path in extra:
            seen.setdefault(path, []).append(number)
    assert seen["/query/sensors"][:4] == [5, 10, 15, 20]
    assert seen["/query/alerts"][:2] == [16, 31]
    assert seen["/query/runtimes"][:2] == [17, 32]
    # The thermostat answered that it has no humidity setpoints, so it is not asked again.
    assert not {"hum_setpoint", "dehum_setpoint"} & set(seen)


async def test_humidity_settings_are_read_hourly_when_the_model_has_them(hass, thermostat, setup):
    thermostat.settings = {"hum_setpoint": 30, "dehum_setpoint": 55}
    entry = await setup()
    assert hass.states.get(CLIMATE).attributes["humidity"] == 30
    thermostat.settings["hum_setpoint"] = 35
    thermostat.reset_counts()
    await poll(hass, entry, 59)
    assert "hum_setpoint" not in paths(thermostat)
    await poll(hass, entry, 4)
    assert paths(thermostat).count("hum_setpoint") == 1
    assert hass.states.get(CLIMATE).attributes["humidity"] == 35


async def test_space_temperature_is_as_fresh_as_the_poll(hass, thermostat, setup):
    entry = await setup()
    thermostat.info["spacetemp"] = 77.0
    thermostat.reset_counts()
    await poll(hass, entry)
    assert thermostat.connections == 1
    assert float(hass.states.get(SPACE).state) == pytest.approx(25)
    assert hass.states.get(CLIMATE).attributes["current_temperature"] == 25


async def test_one_timed_out_answer_is_retried_at_once(hass, thermostat, setup):
    entry = await setup()
    thermostat.info["spacetemp"] = 77.0
    thermostat.fail_next(INFO, LOST)
    await poll(hass, entry)
    assert entry.runtime_data.failed_polls == 0
    assert hass.states.get(CLIMATE).attributes["current_temperature"] == 25


@pytest.mark.parametrize("fault", [LOST, DROPPED])
async def test_three_failed_polls_keep_the_values_and_the_fourth_does_not(
    hass, thermostat, setup, fault
):
    entry = await setup()
    before = hass.states.get(CLIMATE)
    thermostat.fail_always(INFO, fault)
    for _ in range(3):
        thermostat.reset_counts()
        await poll(hass, entry)
        assert thermostat.connections == 2, "one retry, and no slow read after a failed poll"
        assert hass.states.get(CLIMATE).state == "heat"
        assert hass.states.get(CLIMATE).attributes == before.attributes
        assert hass.states.get(FILTER).state == "on"
    await poll(hass, entry)
    for entity_id in (CLIMATE, SPACE, BODY, FILTER):
        assert hass.states.get(entity_id).state == "unavailable"

    thermostat.fail_always(INFO, None)
    await poll(hass, entry)
    for entity_id in (CLIMATE, SPACE, BODY, FILTER):
        assert hass.states.get(entity_id).state != "unavailable"
    assert entry.runtime_data.failed_polls == 0


async def test_failed_slow_reads_never_touch_the_thermostat_entity(hass, thermostat, setup):
    entry = await setup()
    thermostat.fail_always("/query/sensors", LOST)
    await poll(hass, entry, 5)
    assert entry.runtime_data.slow_reads["sensors"].failures == 1
    assert hass.states.get(BODY).state != "unavailable"
    await poll(hass, entry, 6)
    assert entry.runtime_data.slow_reads["sensors"].failures == 4
    assert hass.states.get(BODY).state == "unavailable"
    # These come with every poll.
    assert hass.states.get(CLIMATE).state == "heat"
    assert hass.states.get(SPACE).state != "unavailable"

    thermostat.fail_always("/query/sensors", None)
    await poll(hass, entry, 2)
    assert hass.states.get(BODY).state != "unavailable"


async def test_entities_appear_when_their_first_read_failed_at_setup(hass, thermostat, setup):
    thermostat.fail_always("/query/alerts", DROPPED)
    entry = await setup()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(FILTER) is None
    thermostat.fail_always("/query/alerts", None)
    await poll(hass, entry, 2)
    assert hass.states.get(FILTER).state == "on"


async def test_setup_retries_when_the_thermostat_is_away(hass, thermostat, setup):
    thermostat.fail_always(INFO, DROPPED)
    entry = await setup()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_wrong_credentials_at_setup_ask_for_new_ones(hass, thermostat, setup):
    thermostat.username, thermostat.password = "user", "secret"
    entry = await setup(make_entry(thermostat, username="user", password="wrong"))
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert [flow["context"]["source"] for flow in hass.config_entries.flow.async_progress()] == [
        SOURCE_REAUTH
    ]


async def test_credentials_changed_later_ask_for_new_ones(hass, thermostat, setup):
    thermostat.username, thermostat.password = "user", "secret"
    entry = await setup(make_entry(thermostat, username="user", password="secret"))
    thermostat.password = "changed"
    thermostat.expire_nonce()
    await poll(hass, entry)
    assert hass.states.get(CLIMATE).state == "heat"
    assert not hass.config_entries.flow.async_progress()
    await poll(hass, entry)
    assert hass.states.get(CLIMATE).state == "unavailable"
    assert len(hass.config_entries.flow.async_progress()) == 1


async def test_unload_and_reload(hass, thermostat, setup):
    entry = await setup()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(CLIMATE).state == "heat"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    assert thermostat.most_open == 1


async def test_unload_during_a_slow_read_is_quiet(hass, thermostat, setup, caplog):
    thermostat.fail_always("/query/sensors", LOST)
    entry = make_entry(thermostat)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    assert "Traceback" not in caplog.text
