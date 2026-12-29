"""Polling, slow reads and confirmed commands for one thermostat."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PIN, CONF_SSL, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.hass_dict import HassKey
from homeassistant.util.ssl import get_default_no_verify_context

from . import const
from .colortouch import (
    CommandLink,
    RequestGate,
    Thermostat,
    ThermostatClient,
    VenstarAuthError,
    VenstarError,
    VenstarRefusedError,
)
from .colortouch.model import AWAY, DEHUM_SETPOINT, HUM_SETPOINT, SCHEDULE, TEMPUNITS
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

type VenstarConfigEntry = ConfigEntry[VenstarCoordinator]

SENSORS = "sensors"
ALERTS = "alerts"
RUNTIMES = "runtimes"

_GATES: HassKey[dict[str, RequestGate]] = HassKey(f"{DOMAIN}_gates")

_SETTING_INTERVALS = {
    AWAY: const.PRESET_SETTINGS_INTERVAL,
    SCHEDULE: const.PRESET_SETTINGS_INTERVAL,
    HUM_SETPOINT: const.HUMIDITY_SETTINGS_INTERVAL,
    DEHUM_SETPOINT: const.HUMIDITY_SETTINGS_INTERVAL,
    TEMPUNITS: const.UNITS_INTERVAL,
}


def create_client(hass: HomeAssistant, data: Mapping[str, Any]) -> ThermostatClient:
    """Create a client from config entry data.

    The gate belongs to the address, not to the client, so a config flow and a reload also wait
    for a request that is still running.
    """
    host = data[CONF_HOST]
    gate = hass.data.setdefault(_GATES, {}).setdefault(host.lower(), RequestGate())
    return ThermostatClient(
        host,
        gate=gate,
        timeout=const.REQUEST_TIMEOUT,
        # Self-signed certificate. Home Assistant builds this context when it starts, so nothing
        # is read from disk here.
        ssl_context=get_default_no_verify_context() if data.get(CONF_SSL) else None,
        username=data.get(CONF_USERNAME),
        password=data.get(CONF_PASSWORD),
        pin=data.get(CONF_PIN),
    )


def _polls(interval: timedelta) -> int:
    return max(1, round(interval / const.POLL_INTERVAL))


@dataclass
class SlowRead:
    """One read outside the routine poll."""

    key: str
    interval: timedelta
    is_setting: bool = False
    # Number of the poll it next goes with.
    due: int = 0
    failures: int = 0


@dataclass(frozen=True)
class Step:
    """One command and the test that shows it arrived.

    ``applied`` gets the state read back and whether the thermostat had accepted the command.
    """

    path: str
    form: dict[str, str]
    applied: Callable[[Thermostat, bool], bool]
    setting: str | None = None


class VenstarCoordinator(DataUpdateCoordinator[Thermostat]):
    """Keeps the state of one thermostat."""

    config_entry: VenstarConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: VenstarConfigEntry, client: ThermostatClient
    ) -> None:
        """Create the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=const.POLL_INTERVAL,
        )
        self.client = client
        self.thermostat: Thermostat
        self.slow_reads: dict[str, SlowRead] = {}
        self.failed_polls = 0
        self._refused_polls = 0
        self._polls = 0
        self._slow_task: asyncio.Task[None] | None = None

    async def _async_setup(self) -> None:
        """Read what never changes, and what every entity needs."""
        try:
            self.thermostat = Thermostat(await self.client.identity())
            info = await self.client.info()
            self.thermostat.info = info
            if TEMPUNITS in self.thermostat.settings_to_read():
                self.thermostat.settings[TEMPUNITS] = await self.client.setting(TEMPUNITS)
        except VenstarAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except VenstarError as err:
            raise UpdateFailed(str(err)) from err

        for key, interval in (
            (SENSORS, const.SENSORS_INTERVAL),
            (ALERTS, const.ALERTS_INTERVAL),
            (RUNTIMES, const.RUNTIMES_INTERVAL),
        ):
            self.slow_reads[key] = SlowRead(key, interval)
        for name in self.thermostat.settings_to_read():
            read = SlowRead(name, _SETTING_INTERVALS[name], is_setting=True)
            if name in self.thermostat.settings:
                read.due = _polls(read.interval)
            self.slow_reads[name] = read

    async def _async_update_data(self) -> Thermostat:
        """Read /query/info. The last good values survive a few failed polls."""
        if self.data is None:
            # First refresh: _async_setup has just read it.
            return self.thermostat
        self._polls += 1
        try:
            info = await self.client.info()
        except VenstarError as err:
            self.failed_polls += 1
            if isinstance(err, VenstarAuthError):
                self._refused_polls += 1
                if self._refused_polls >= const.MAX_REFUSED_POLLS:
                    raise ConfigEntryAuthFailed(str(err)) from err
            else:
                self._refused_polls = 0
            if self.failed_polls > const.MAX_FAILED_POLLS:
                raise UpdateFailed(str(err)) from err
            _LOGGER.debug("Poll failed, %s in a row, values kept: %s", self.failed_polls, err)
            return self.thermostat
        self._accept_info(info)
        self._start_slow_reads(only_one=True)
        return self.thermostat

    @callback
    def _accept_info(self, info: dict[str, Any]) -> None:
        self.thermostat.info = info
        self.failed_polls = 0
        self._refused_polls = 0

    def source_available(self, key: str) -> bool:
        """Return whether the values of a slow read are still recent enough to show."""
        return self.slow_reads[key].failures <= const.MAX_FAILED_POLLS

    @callback
    def async_start_warm_up(self) -> None:
        """Read everything once in the background, so the thermostat itself is ready at once."""
        self._start_slow_reads(only_one=False)

    @callback
    def _start_slow_reads(self, *, only_one: bool) -> None:
        if self._slow_task and not self._slow_task.done():
            return
        due = sorted(
            (read for read in self.slow_reads.values() if read.due <= self._polls),
            key=lambda read: read.due,
        )
        if not due:
            return
        self._slow_task = self.config_entry.async_create_background_task(
            self.hass,
            self._async_slow_reads(due[:1] if only_one else due),
            f"{DOMAIN} slow reads",
        )

    async def _async_slow_reads(self, reads: list[SlowRead]) -> None:
        for read in reads:
            await asyncio.sleep(const.SLOW_READ_PAUSE)
            try:
                if read.is_setting:
                    value = await self.client.setting(self.thermostat.field_name(read.key))
                else:
                    value = await self.client.collection(read.key)
            except VenstarError as err:
                read.failures += 1
                read.due = self._polls + _polls(const.SLOW_RETRY_INTERVAL)
                _LOGGER.debug("Reading %s failed, %s in a row: %s", read.key, read.failures, err)
            else:
                read.failures = 0
                read.due = self._polls + _polls(read.interval)
                if read.is_setting:
                    self.thermostat.settings[read.key] = value
                    if value is None:
                        _LOGGER.debug("The thermostat has no %s, not asking again", read.key)
                        del self.slow_reads[read.key]
                else:
                    setattr(self.thermostat, read.key, value)
            self.async_update_listeners()

    async def async_command(self, plan: Callable[[], Iterable[Step]]) -> None:
        """Send commands, each confirmed from the state the thermostat reports afterwards.

        ``plan`` runs once the thermostat is reserved. A command that waited behind a poll or
        another command would otherwise be built from, and bring back, the state before it.
        """
        async with self.client.command() as link:
            for step in list(plan()):
                await self._async_step(link, step)

    async def _async_step(self, link: CommandLink, step: Step) -> None:
        """Send one command, and once more only when the state shows it did not arrive."""
        for _ in range(2):
            accepted = True
            try:
                await link.post(step.path, step.form)
            except VenstarAuthError as err:
                raise _error("command_auth") from err
            except VenstarRefusedError as err:
                raise _error("command_refused", reason=str(err)) from err
            except VenstarError as err:
                # It may have been applied all the same: the state decides, not the lost answer.
                accepted = False
                _LOGGER.debug("Command got no answer, reading the state back: %s", err)
            try:
                info = await link.info()
                if step.setting and self.thermostat.field_name(step.setting) not in info:
                    self.thermostat.settings[step.setting] = await link.setting(
                        self.thermostat.field_name(step.setting)
                    )
            except VenstarError as err:
                raise _error("command_unconfirmed", reason=str(err)) from err
            self._accept_info(info)
            self.async_set_updated_data(self.thermostat)
            if step.applied(self.thermostat, accepted):
                return
            _LOGGER.debug("The thermostat does not show the requested state")
        raise _error("command_not_applied")


def _error(key: str, **placeholders: str) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )
