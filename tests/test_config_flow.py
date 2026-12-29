"""Setting up, reauthenticating and reconfiguring, plus the diagnostics download."""

from __future__ import annotations

import json
import pathlib

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType

from custom_components.venstar.const import DOMAIN
from custom_components.venstar.diagnostics import async_get_config_entry_diagnostics

from .conftest import make_entry, settle
from .fake_thermostat import DROPPED

COMPONENT = pathlib.Path(__file__).parents[1] / "custom_components" / "venstar"


async def start(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})


async def test_user_flow_stores_the_data_of_the_built_in_integration(hass, thermostat):
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": thermostat.host}
    )
    await settle(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Demo"
    assert result["data"] == {"host": thermostat.host, "ssl": False}


async def test_user_flow_errors_and_recovery(hass, thermostat):
    thermostat.username, thermostat.password = "user", "secret"
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": thermostat.host}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    data = {"host": thermostat.host, "username": "user", "password": "secret", "ssl": False}
    thermostat.fail_always("/query/info", DROPPED)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    assert result["errors"] == {"base": "cannot_connect"}
    thermostat.fail_always("/query/info", None)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    await settle(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == data


async def test_the_same_host_twice(hass, thermostat, setup):
    await setup()
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": thermostat.host}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(hass, thermostat, setup):
    thermostat.username, thermostat.password = "user", "secret"
    entry = await setup(make_entry(thermostat, username="user", password="old", pin="1234"))
    flow = hass.config_entries.flow.async_progress()[0]
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"username": "user", "password": "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"username": "user", "password": "secret"}
    )
    await settle(hass)
    assert result["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED
    assert dict(entry.data) == {
        "host": thermostat.host,
        "ssl": False,
        "username": "user",
        "password": "secret",
        "pin": "1234",
    }


async def test_reconfigure_keeps_an_empty_password_and_drops_an_empty_user(hass, thermostat, setup):
    thermostat.username, thermostat.password = "user", "secret"
    entry = await setup(make_entry(thermostat, username="user", password="secret"))
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": thermostat.host, "username": "user", "ssl": False}
    )
    await settle(hass)
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["password"] == "secret"

    thermostat.username = thermostat.password = None
    result = await entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": thermostat.host, "ssl": False}
    )
    await settle(hass)
    assert dict(entry.data) == {"host": thermostat.host, "ssl": False}
    assert entry.state is ConfigEntryState.LOADED


async def test_diagnostics_hold_no_secrets(hass, thermostat, setup):
    thermostat.username, thermostat.password = "someuser", "secret"
    entry = await setup(make_entry(thermostat, username="someuser", password="secret", pin="9876"))
    result = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(result)
    for secret in ("someuser", "secret", "9876", thermostat.host, "Demo"):
        assert secret not in text
    assert result["info"]["mode"] == 1
    assert result["polling"]["last_poll_ok"] is True


def test_strings_and_translation_are_identical():
    strings = (COMPONENT / "strings.json").read_bytes()
    assert strings == (COMPONENT / "translations" / "en.json").read_bytes()
