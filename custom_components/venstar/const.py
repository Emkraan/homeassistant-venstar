"""Constants of the Venstar integration."""

from datetime import timedelta

DOMAIN = "venstar"

ATTR_FAN_STATE = "fan_state"
ATTR_HVAC_STATE = "hvac_mode"

HOLD_MODE_TEMPERATURE = "temperature"

# Longest time for one request, handshake included.
REQUEST_TIMEOUT = 20.0

# The routine poll is one request. Everything the thermostat keeps outside /query/info is read on
# its own schedule, and at most one of these reads goes with a poll.
POLL_INTERVAL = timedelta(seconds=60)
SENSORS_INTERVAL = timedelta(minutes=5)
ALERTS_INTERVAL = timedelta(minutes=15)
RUNTIMES_INTERVAL = timedelta(minutes=15)
# Only on models that leave them out of /query/info.
PRESET_SETTINGS_INTERVAL = timedelta(minutes=5)
HUMIDITY_SETTINGS_INTERVAL = timedelta(hours=1)
UNITS_INTERVAL = timedelta(hours=1)
# When one of these reads fails, it waits this long, so it cannot take the place of the others.
SLOW_RETRY_INTERVAL = timedelta(minutes=2)

# Pause before a read that is not urgent: older models cannot take connections back to back.
SLOW_READ_PAUSE = 1.0

# Polls in a row that may fail while the last good values stay.
MAX_FAILED_POLLS = 3
# One refused poll can be a hiccup. Two in a row ask the user for new credentials.
MAX_REFUSED_POLLS = 2

# A thermostat that accepted a setpoint may round it to its own step.
SETPOINT_ROUNDING = 0.5
SETPOINT_EXACT = 0.01
