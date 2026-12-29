"""Config flow."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PIN, CONF_SSL, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .colortouch import Thermostat, VenstarAuthError, VenstarError
from .const import DOMAIN
from .coordinator import create_client

_LOGGER = logging.getLogger(__name__)

CREDENTIALS = {
    probatio.Optional(CONF_USERNAME): str,
    probatio.Optional(probatio.Secret(CONF_PASSWORD)): str,
    probatio.Optional(probatio.Secret(CONF_PIN)): str,
}
CREDENTIALS_SCHEMA = probatio.Schema(CREDENTIALS)
DEVICE_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): str,
        **CREDENTIALS,
        probatio.Optional(CONF_SSL, default=False): bool,
    }
)


async def _async_try(hass: HomeAssistant, data: Mapping[str, Any]) -> tuple[str, dict[str, str]]:
    """Connect once. Return the name of the thermostat, or the errors to show."""
    client = create_client(hass, data)
    try:
        thermostat = Thermostat(await client.identity(), await client.info())
    except VenstarAuthError:
        return "", {"base": "invalid_auth"}
    except VenstarError as err:
        _LOGGER.debug("Connection test failed: %s", err)
        return "", {"base": "cannot_connect"}
    except Exception:
        _LOGGER.exception("Unexpected error in the connection test")
        return "", {"base": "unknown"}
    finally:
        await client.close()
    return thermostat.name, {}


def _with_stored_secrets(stored: Mapping[str, Any], user_input: dict[str, Any]) -> dict[str, Any]:
    """Fill in the secrets left empty. Without a user name there is no password to keep."""
    data = dict(user_input)
    if data.get(CONF_USERNAME) and not data.get(CONF_PASSWORD) and stored.get(CONF_PASSWORD):
        data[CONF_PASSWORD] = stored[CONF_PASSWORD]
    if not data.get(CONF_PIN) and stored.get(CONF_PIN):
        data[CONF_PIN] = stored[CONF_PIN]
    return data


def _without_secrets(data: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if key not in (CONF_PASSWORD, CONF_PIN)}


class VenstarConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up, reauthenticate and reconfigure a thermostat.

    The version and the data keys are those of the built-in integration, so an entry works with
    either of them.
    """

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Add a thermostat."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._async_abort_entries_match({CONF_HOST: user_input[CONF_HOST]})
            title, errors = await _async_try(self.hass, user_input)
            if not errors:
                return self.async_create_entry(title=title, data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(DEVICE_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start after the thermostat refused the stored credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for new credentials."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            kept = {key: entry.data[key] for key in (CONF_HOST, CONF_SSL) if key in entry.data}
            data = kept | _with_stored_secrets(entry.data, user_input)
            _, errors = await _async_try(self.hass, data)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA, _without_secrets(user_input or entry.data)
            ),
            description_placeholders={"name": entry.title},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address or the credentials."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            self._async_abort_entries_match({CONF_HOST: user_input[CONF_HOST]})
            data = _with_stored_secrets(entry.data, user_input)
            _, errors = await _async_try(self.hass, data)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                DEVICE_SCHEMA, _without_secrets(user_input or entry.data)
            ),
            errors=errors,
        )
