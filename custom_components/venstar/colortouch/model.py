"""Thermostat identity and state, and the differences between models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import VenstarResponseError

MODE_OFF = 0
MODE_HEAT = 1
MODE_COOL = 2
MODE_AUTO = 3

STATE_IDLE = 0
STATE_HEATING = 1
STATE_COOLING = 2

FAN_AUTO = 0
FAN_ON = 1

UNITS_FAHRENHEIT = 0
UNITS_CELSIUS = 1

AWAY_HOME = 0
AWAY_AWAY = 1

SCHEDULE_OFF = 0
SCHEDULE_ON = 1

TEMPUNITS = "tempunits"
AWAY = "away"
SCHEDULE = "schedule"
HUM_SETPOINT = "hum_setpoint"
DEHUM_SETPOINT = "dehum_setpoint"

MIN_API_VERSION = 3
LEGACY_API_VERSION = 5
# T2xxx and T3xxx models report Celsius whatever they display, until this firmware.
CELSIUS_ONLY_BEFORE = (5, 28)
# Models that report temperatures in the unit they display.
DISPLAY_UNIT_MODELS = {
    "COLORTOUCH",
    "TOUCHSCREEN",
    "VYG-3800",
    "VYG-3900",
    "VYG-4800-VEN",
    "VYG-4900-VEN",
}
# API version 5 reports each humidity setpoint under the name of another field.
LEGACY_FIELDS = {DEHUM_SETPOINT: "hum_active", HUM_SETPOINT: DEHUM_SETPOINT}

CONTROL_SENSORS = ("Control", "Space Temp")
LOCAL_SENSORS = ("Local", "Thermostat")


@dataclass(frozen=True)
class Identity:
    """What a thermostat says about itself at its root address."""

    api_version: int
    kind: str
    model: str
    firmware: tuple[int, ...]

    @classmethod
    def from_answer(cls, answer: dict[str, Any]) -> Identity:
        """Parse the answer of the root address."""
        try:
            api_version = int(answer["api_ver"])
            kind = str(answer["type"])
            firmware = tuple(int(part) for part in str(answer.get("firmware", "0.0")).split("."))
        except (KeyError, TypeError, ValueError) as err:
            raise VenstarResponseError("This is not the answer of a Venstar thermostat") from err
        if api_version < MIN_API_VERSION:
            raise VenstarResponseError(f"API version {api_version} is not supported")
        model = answer.get("model")
        if model is None:
            model = "COLORTOUCH"
            if api_version == LEGACY_API_VERSION:
                model = "COLORTOUCH (LEGACY)"
                firmware = (4, 8)
        return cls(api_version, kind, str(model), firmware)

    @property
    def firmware_text(self) -> str:
        """Return the firmware as major.minor with a two digit minor."""
        major, minor = (*self.firmware, 0, 0)[:2]
        return f"{major}.{minor:02}"

    @property
    def is_residential(self) -> bool:
        """Only residential models have an away mode."""
        return self.kind.lower() == "residential"


@dataclass
class Thermostat:
    """Last known values of one thermostat."""

    identity: Identity
    info: dict[str, Any] = field(default_factory=dict)
    # Settings the model leaves out of /query/info. None: the thermostat does not have it.
    settings: dict[str, Any] = field(default_factory=dict)
    sensors: list[dict[str, Any]] | None = None
    alerts: list[dict[str, Any]] | None = None
    runtimes: list[dict[str, Any]] | None = None

    def field_name(self, setting: str) -> str:
        """Return the name under which this API version reports a setting."""
        if self.identity.api_version == LEGACY_API_VERSION:
            return LEGACY_FIELDS.get(setting, setting)
        return setting

    def setting(self, name: str) -> Any:
        """Return a setting from /query/info, or from its own read."""
        reported = self.field_name(name)
        if reported in self.info:
            return self.info[reported]
        return self.settings.get(name)

    def settings_to_read(self) -> list[str]:
        """Return the settings that need a read of their own on this model."""
        names = [TEMPUNITS, SCHEDULE, HUM_SETPOINT, DEHUM_SETPOINT]
        if self.identity.is_residential:
            names.append(AWAY)
        return [name for name in names if self.field_name(name) not in self.info]

    @property
    def name(self) -> str:
        """Return the name set on the thermostat."""
        return str(self.info.get("name") or "Venstar")

    @property
    def mode(self) -> int | None:
        return self.info.get("mode")

    @property
    def state(self) -> int | None:
        return self.info.get("state")

    @property
    def fan(self) -> int | None:
        return self.info.get("fan")

    @property
    def fan_state(self) -> int | None:
        return self.info.get("fanstate")

    @property
    def heat_setpoint(self) -> float | None:
        return self.info.get("heattemp")

    @property
    def cool_setpoint(self) -> float | None:
        return self.info.get("cooltemp")

    @property
    def setpoint_delta(self) -> float:
        """Return the least distance between the two setpoints in auto mode."""
        return self.info.get("setpointdelta") or 0

    @property
    def away(self) -> int | None:
        return self.setting(AWAY) if self.identity.is_residential else None

    @property
    def schedule(self) -> int | None:
        return self.setting(SCHEDULE)

    @property
    def hum_setpoint(self) -> int | None:
        return self.setting(HUM_SETPOINT)

    @property
    def dehum_setpoint(self) -> int | None:
        return self.setting(DEHUM_SETPOINT)

    @property
    def is_fahrenheit(self) -> bool:
        """Return the unit of the API, which is not always the unit on the display."""
        model = self.identity.model
        explorer = model.startswith(("T2", "T3"))
        if explorer and self.identity.firmware < CELSIUS_ONLY_BEFORE:
            return False
        limit = self.info.get("heattempmax")
        if explorer or model in DISPLAY_UNIT_MODELS or limit is None:
            return self.setting(TEMPUNITS) == UNITS_FAHRENHEIT
        # Unknown model: a heating limit of 40 or more is only possible in Fahrenheit.
        return limit >= 40

    @property
    def current_temperature(self) -> float | None:
        """Return the temperature the thermostat controls on, as fresh as the last poll."""
        if (value := self.info.get("spacetemp")) is not None:
            return value
        sensor = self._first_sensor(CONTROL_SENSORS) or self._first_sensor(LOCAL_SENSORS)
        return sensor.get("temp") if sensor else None

    @property
    def current_humidity(self) -> float | None:
        sensor = self._first_sensor(LOCAL_SENSORS)
        return sensor.get("hum") if sensor else None

    def is_space_temperature(self, name: str) -> bool:
        """Return whether /query/info carries the temperature of this sensor."""
        control = self._first_sensor(CONTROL_SENSORS)
        return (
            control is not None
            and control.get("name") == name
            and self.info.get("spacetemp") is not None
        )

    def sensor_value(self, name: str, key: str) -> Any:
        """Return one value of a named sensor. The space temperature comes from the last poll."""
        if key == "temp" and self.is_space_temperature(name):
            return self.info["spacetemp"]
        for sensor in self.sensors or []:
            if sensor.get("name") == name and key in sensor:
                return sensor[key]
        return None

    def _first_sensor(self, labels: tuple[str, ...]) -> dict[str, Any] | None:
        """Return the first sensor whose type or name is one of the labels."""
        for sensor in self.sensors or []:
            if sensor.get("type") == labels[0] or sensor.get("name") in labels:
                return sensor
        return None
