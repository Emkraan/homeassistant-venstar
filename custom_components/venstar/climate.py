"""The thermostat."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    FAN_AUTO,
    FAN_ON,
    PRESET_AWAY,
    PRESET_NONE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, PRECISION_HALVES, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .colortouch import Thermostat, model
from .const import (
    ATTR_FAN_STATE,
    ATTR_HVAC_STATE,
    DOMAIN,
    HOLD_MODE_TEMPERATURE,
    SETPOINT_EXACT,
    SETPOINT_ROUNDING,
)
from .coordinator import Step, VenstarConfigEntry
from .entity import VenstarEntity

HVAC_TO_API = {
    HVACMode.OFF: model.MODE_OFF,
    HVACMode.HEAT: model.MODE_HEAT,
    HVACMode.COOL: model.MODE_COOL,
    HVACMode.AUTO: model.MODE_AUTO,
}
API_TO_HVAC = {value: key for key, value in HVAC_TO_API.items()}

API_TO_ACTION = {
    model.STATE_IDLE: HVACAction.IDLE,
    model.STATE_HEATING: HVACAction.HEATING,
    model.STATE_COOLING: HVACAction.COOLING,
}

CONTROL = "/control"
SETTINGS = "/settings"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VenstarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the thermostat."""
    async_add_entities([VenstarClimate(entry)])


class VenstarClimate(VenstarEntity, ClimateEntity):
    """The thermostat."""

    _attr_name = None
    _attr_precision = PRECISION_HALVES
    _attr_hvac_modes = [HVACMode.HEAT, HVACMode.COOL, HVACMode.OFF, HVACMode.AUTO]
    _attr_fan_modes = [FAN_ON, FAN_AUTO]
    _attr_preset_modes = [PRESET_NONE, PRESET_AWAY, HOLD_MODE_TEMPERATURE]
    # Limits of the humidity setpoint in the API.
    _attr_min_humidity = 0
    _attr_max_humidity = 60

    def __init__(self, entry: VenstarConfigEntry) -> None:
        """Create the entity."""
        super().__init__(entry)
        self._attr_unique_id = entry.entry_id

    @property
    def supported_features(self) -> ClimateEntityFeature:
        """Return the features, which depend on the mode and on the model."""
        features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.TURN_ON
        )
        if self.thermostat.mode == model.MODE_AUTO:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
        if self.thermostat.hum_setpoint is not None:
            features |= ClimateEntityFeature.TARGET_HUMIDITY
        return features

    @property
    def native_temperature_unit(self) -> str:
        """Return the unit of the API."""
        if self.thermostat.is_fahrenheit:
            return UnitOfTemperature.FAHRENHEIT
        return UnitOfTemperature.CELSIUS

    @property
    def native_current_temperature(self) -> float | None:
        """Return the space temperature."""
        return self.thermostat.current_temperature

    @property
    def current_humidity(self) -> float | None:
        """Return the humidity, on models that measure it."""
        return self.thermostat.current_humidity

    @property
    def target_humidity(self) -> float | None:
        """Return the humidity setpoint."""
        return self.thermostat.hum_setpoint

    @property
    def hvac_mode(self) -> HVACMode:
        """Return the mode."""
        return API_TO_HVAC.get(self.thermostat.mode, HVACMode.OFF)

    @property
    def hvac_action(self) -> HVACAction:
        """Return what the system does. Lockout and error count as off."""
        return API_TO_ACTION.get(self.thermostat.state, HVACAction.OFF)

    @property
    def fan_mode(self) -> str:
        """Return the fan mode."""
        return FAN_ON if self.thermostat.fan == model.FAN_ON else FAN_AUTO

    @property
    def preset_mode(self) -> str:
        """Return away, a held temperature, or none while the schedule runs."""
        if self.thermostat.away:
            return PRESET_AWAY
        if self.thermostat.schedule == model.SCHEDULE_OFF:
            return HOLD_MODE_TEMPERATURE
        return PRESET_NONE

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the raw fan and system state."""
        return {
            ATTR_FAN_STATE: self.thermostat.fan_state,
            ATTR_HVAC_STATE: self.thermostat.state,
        }

    @property
    def native_target_temperature(self) -> float | None:
        """Return the setpoint of the current mode."""
        if self.thermostat.mode == model.MODE_HEAT:
            return self.thermostat.heat_setpoint
        if self.thermostat.mode == model.MODE_COOL:
            return self.thermostat.cool_setpoint
        return None

    @property
    def native_target_temperature_low(self) -> float | None:
        """Return the heating setpoint in auto mode."""
        if self.thermostat.mode == model.MODE_AUTO:
            return self.thermostat.heat_setpoint
        return None

    @property
    def native_target_temperature_high(self) -> float | None:
        """Return the cooling setpoint in auto mode."""
        if self.thermostat.mode == model.MODE_AUTO:
            return self.thermostat.cool_setpoint
        return None

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the setpoints, together with the mode when one is given."""
        requested: str | None = kwargs.get(ATTR_HVAC_MODE)
        if requested is not None and requested not in HVAC_TO_API:
            raise _invalid("unsupported_mode", mode=str(requested))
        if requested == HVACMode.OFF:
            # There is no setpoint to hold while the thermostat is off.
            await self.async_set_hvac_mode(HVACMode.OFF)
            return
        await self.coordinator.async_command(lambda: [self._temperature_step(requested, kwargs)])

    def _temperature_step(self, requested: str | None, kwargs: dict[str, Any]) -> Step:
        mode = self.thermostat.mode if requested is None else HVAC_TO_API[requested]

        heat, cool = self.thermostat.heat_setpoint, self.thermostat.cool_setpoint
        if mode == model.MODE_HEAT:
            heat = kwargs.get(ATTR_TEMPERATURE)
        elif mode == model.MODE_COOL:
            cool = kwargs.get(ATTR_TEMPERATURE)
        elif mode == model.MODE_AUTO:
            heat, cool = kwargs.get(ATTR_TARGET_TEMP_LOW), kwargs.get(ATTR_TARGET_TEMP_HIGH)
        else:
            raise _invalid("thermostat_off")
        if heat is None or cool is None:
            raise _invalid("range_needed" if mode == model.MODE_AUTO else "temperature_needed")
        delta = self.thermostat.setpoint_delta
        if mode == model.MODE_AUTO and heat + delta > cool:
            raise _invalid("setpoints_too_close", delta=f"{delta:g}")
        return _control_step(None if requested is None else mode, heat, cool, target=mode)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set the mode. The API wants the setpoints with it."""
        mode = HVAC_TO_API[hvac_mode]
        await self.coordinator.async_command(
            lambda: [
                _control_step(
                    mode, self.thermostat.heat_setpoint, self.thermostat.cool_setpoint, target=None
                )
            ]
        )

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set the fan mode."""
        fan = model.FAN_ON if fan_mode == FAN_ON else model.FAN_AUTO
        await self.coordinator.async_command(
            lambda: [Step(CONTROL, {"fan": str(fan)}, lambda state, _: state.fan == fan)]
        )

    async def async_set_humidity(self, humidity: int) -> None:
        """Set the humidity setpoint. The API wants the related settings with it."""
        await self.coordinator.async_command(lambda: [self._humidity_step(humidity)])

    def _humidity_step(self, humidity: int) -> Step:
        values = {
            model.TEMPUNITS: self.thermostat.setting(model.TEMPUNITS),
            model.HUM_SETPOINT: humidity,
            model.DEHUM_SETPOINT: self.thermostat.dehum_setpoint,
        }
        return Step(
            SETTINGS,
            {key: str(value) for key, value in values.items() if value is not None},
            lambda state, _: state.hum_setpoint == humidity,
            setting=model.HUM_SETPOINT,
        )

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set away, hold the temperature, or return to the schedule."""
        if preset_mode == PRESET_AWAY and not self.thermostat.identity.is_residential:
            raise _invalid("no_away_mode")
        await self.coordinator.async_command(lambda: self._preset_steps(preset_mode))

    def _preset_steps(self, preset_mode: str) -> list[Step]:
        thermostat = self.thermostat
        steps: list[Step] = []
        schedule = thermostat.schedule
        wanted_away = model.AWAY_AWAY if preset_mode == PRESET_AWAY else model.AWAY_HOME
        if thermostat.identity.is_residential and thermostat.away != wanted_away:
            if schedule == model.SCHEDULE_ON:
                # Away cannot be changed while the schedule runs.
                steps.append(_setting_step(model.SCHEDULE, model.SCHEDULE_OFF))
                schedule = model.SCHEDULE_OFF
            steps.append(_setting_step(model.AWAY, wanted_away))
        if preset_mode != PRESET_AWAY:
            wanted_schedule = (
                model.SCHEDULE_OFF if preset_mode == HOLD_MODE_TEMPERATURE else model.SCHEDULE_ON
            )
            if schedule != wanted_schedule:
                steps.append(_setting_step(model.SCHEDULE, wanted_schedule))
        return steps


def _control_step(
    mode: int | None, heat: float | None, cool: float | None, *, target: int | None
) -> Step:
    """Put mode and setpoints in one request.

    ``target`` is the mode whose setpoints have to be confirmed. The setpoint of the other
    mode is sent because the API wants both, but the thermostat may move it.
    """
    form: dict[str, str] = {}
    if mode is not None:
        form["mode"] = str(mode)
    # Some models refuse a setpoint with more than two decimals.
    wanted_heat = None if heat is None else round(heat, 2)
    wanted_cool = None if cool is None else round(cool, 2)
    if wanted_heat is not None:
        form["heattemp"] = str(wanted_heat)
    if wanted_cool is not None:
        form["cooltemp"] = str(wanted_cool)

    def applied(state: Thermostat, accepted: bool) -> bool:
        if mode is not None and state.mode != mode:
            return False
        if target in (model.MODE_HEAT, model.MODE_AUTO) and not _same_setpoint(
            state.heat_setpoint, wanted_heat, accepted
        ):
            return False
        return target not in (model.MODE_COOL, model.MODE_AUTO) or _same_setpoint(
            state.cool_setpoint, wanted_cool, accepted
        )

    return Step(CONTROL, form, applied)


def _setting_step(name: str, value: int) -> Step:
    return Step(
        SETTINGS,
        {name: str(value)},
        lambda state, _: state.setting(name) == value,
        setting=name,
    )


def _same_setpoint(reported: float | None, wanted: float | None, accepted: bool) -> bool:
    """Compare setpoints. Rounding is only allowed for once the thermostat accepted the value."""
    if reported is None or wanted is None:
        return False
    return abs(reported - wanted) <= (SETPOINT_ROUNDING if accepted else SETPOINT_EXACT)


def _invalid(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )
