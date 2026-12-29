"""Temperatures, humidity, stages and run times."""

from __future__ import annotations

from collections.abc import Iterator

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfRatio, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import RUNTIMES, SENSORS, VenstarConfigEntry
from .entity import VenstarEntity

# The names below are part of the entity names of existing installations.
READINGS = {
    "hum": (
        "Humidity",
        SensorEntityDescription(
            key="hum",
            device_class=SensorDeviceClass.HUMIDITY,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        ),
    ),
    "temp": (
        "Temperature",
        SensorEntityDescription(
            key="temp",
            device_class=SensorDeviceClass.TEMPERATURE,
            state_class=SensorStateClass.MEASUREMENT,
        ),
    ),
    "co2": (
        "CO2",
        SensorEntityDescription(
            key="co2",
            device_class=SensorDeviceClass.CO2,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfRatio.PARTS_PER_MILLION,
        ),
    ),
    "iaq": (
        "IAQ",
        SensorEntityDescription(
            key="iaq",
            device_class=SensorDeviceClass.AQI,
            state_class=SensorStateClass.MEASUREMENT,
        ),
    ),
    "battery": (
        "Battery",
        SensorEntityDescription(
            key="battery",
            device_class=SensorDeviceClass.BATTERY,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        ),
    ),
}

RUNTIME_NAMES = {
    "heat1": "Heating Stage 1",
    "heat2": "Heating Stage 2",
    "cool1": "Cooling Stage 1",
    "cool2": "Cooling Stage 2",
    "aux1": "Aux Stage 1",
    "aux2": "Aux Stage 2",
    "fc": "Free Cooling",
    "ov": "Override",
}
RUNTIME = SensorEntityDescription(
    key="runtime",
    state_class=SensorStateClass.MEASUREMENT,
    native_unit_of_measurement=UnitOfTime.MINUTES,
)

FILTER_HOURS = "filterHours"
FILTER_DAYS = "filterDays"
FILTERS = {
    FILTER_HOURS: SensorEntityDescription(
        key=FILTER_HOURS,
        translation_key="filter_install_time",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTime.HOURS,
    ),
    FILTER_DAYS: SensorEntityDescription(
        key=FILTER_DAYS,
        translation_key="filter_usage",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTime.DAYS,
    ),
}

SCHEDULE_PARTS = {0: "morning", 1: "day", 2: "evening", 3: "night", 255: "inactive"}
STAGES = {0: "idle", 1: "first_stage", 2: "second_stage"}
STATES = {
    "schedulepart": (
        SCHEDULE_PARTS,
        SensorEntityDescription(
            key="schedulepart",
            translation_key="schedule_part",
            device_class=SensorDeviceClass.ENUM,
            options=list(SCHEDULE_PARTS.values()),
        ),
    ),
    "activestage": (
        STAGES,
        SensorEntityDescription(
            key="activestage",
            translation_key="active_stage",
            device_class=SensorDeviceClass.ENUM,
            options=list(STAGES.values()),
        ),
    ),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VenstarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors as soon as the read they come from has answered."""
    coordinator = entry.runtime_data
    known: set[str | None] = set()

    @callback
    def add_new() -> None:
        new = []
        for entity in _entities(entry):
            if entity.unique_id not in known:
                known.add(entity.unique_id)
                new.append(entity)
        if new:
            async_add_entities(new)

    entry.async_on_unload(coordinator.async_add_listener(add_new))
    add_new()


def _entities(entry: VenstarConfigEntry) -> Iterator[VenstarSensor]:
    thermostat = entry.runtime_data.thermostat
    for sensor in thermostat.sensors or []:
        if name := sensor.get("name"):
            for key in READINGS:
                if sensor.get(key) is not None:
                    yield VenstarReading(entry, name, key)
    if thermostat.runtimes:
        for key in thermostat.runtimes[-1]:
            if key in RUNTIME_NAMES:
                yield VenstarRuntime(entry, key)
            elif key in FILTERS:
                yield VenstarFilter(entry, key)
    for key in STATES:
        if key in thermostat.info:
            yield VenstarState(entry, key)


class VenstarSensor(VenstarEntity, SensorEntity):
    """Base of every sensor."""

    def __init__(
        self, entry: VenstarConfigEntry, source_name: str, description: SensorEntityDescription
    ) -> None:
        """Set the unique ID from the source and the kind of value."""
        super().__init__(entry)
        self.entity_description = description
        self._name = source_name
        self._attr_unique_id = f"{entry.entry_id}_{source_name.replace(' ', '_')}_{description.key}"


class VenstarReading(VenstarSensor):
    """A value of a sensor inside or connected to the thermostat."""

    _source = SENSORS

    def __init__(self, entry: VenstarConfigEntry, name: str, key: str) -> None:
        """Create the reading."""
        label, description = READINGS[key]
        super().__init__(entry, name, description)
        prefix = name.replace(" Temp", "") if key == "temp" else name
        self._attr_name = f"{prefix} {label}"
        if key == "temp" and self.thermostat.is_space_temperature(name):
            # Fresh with every poll, so it does not depend on the slow read.
            self._source = None

    @property
    def native_value(self) -> float | None:
        """Return the reading."""
        value = self.thermostat.sensor_value(self._name, self.entity_description.key)
        if value is not None and self.entity_description.key == "temp":
            return round(float(value), 1)
        return value

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit, which for temperatures is the one of the API."""
        if self.entity_description.key == "temp":
            return (
                UnitOfTemperature.FAHRENHEIT
                if self.thermostat.is_fahrenheit
                else UnitOfTemperature.CELSIUS
            )
        return self.entity_description.native_unit_of_measurement


class VenstarRuntime(VenstarSensor):
    """Minutes a stage ran today."""

    _source = RUNTIMES

    def __init__(self, entry: VenstarConfigEntry, key: str) -> None:
        """Create the run time of one stage."""
        super().__init__(entry, key, RUNTIME)
        self._attr_name = f"{RUNTIME_NAMES[key]} Runtime"

    @property
    def native_value(self) -> int | None:
        """Return the newest record."""
        runtimes = self.thermostat.runtimes
        return runtimes[-1].get(self._name) if runtimes else None


class VenstarFilter(VenstarSensor):
    """Age or use of the air filter."""

    _source = RUNTIMES

    def __init__(self, entry: VenstarConfigEntry, key: str) -> None:
        """Create the filter value."""
        super().__init__(entry, key, FILTERS[key])

    @property
    def native_value(self) -> float | None:
        """Return the newest record. The hours are reported in hundredths."""
        runtimes = self.thermostat.runtimes
        value = runtimes[-1].get(self._name) if runtimes else None
        if value is not None and self._name == FILTER_HOURS:
            return value / 100
        return value


class VenstarState(VenstarSensor):
    """A named state from the routine poll."""

    def __init__(self, entry: VenstarConfigEntry, key: str) -> None:
        """Create the state."""
        self._values, description = STATES[key]
        super().__init__(entry, key, description)

    @property
    def native_value(self) -> str | None:
        """Return the name of the state."""
        return self._values.get(self.thermostat.info.get(self._name))
