# Changelog

## 2026.12.0-beta

First release.

- The routine poll is one request every 60 seconds. Sensors, alerts, run times and the settings a model leaves out of its state are read on their own slower schedule, at most one with a poll.
- Mode and setpoints go out in one command, so the thermostat never runs with the new mode and the previous setpoint.
- Every command is confirmed from the state the thermostat reports afterwards. It is sent once more only when that state shows it did not arrive, and raises an error when it never does.
- The last good values stay for up to three failed polls in a row, and a request that times out is tried again at once.
- A command that had to wait is built from the state at the moment it is sent, not from the state before the wait.
- One request at a time, always. A command goes before reads that are waiting.
- HTTP Digest reuses the nonce, so signing in costs no extra connection until the thermostat changes it.
- The climate entity and the space temperature sensor both use the temperature that comes with every poll.
- Config flow with reauthentication and reconfiguration, and a diagnostics download without credentials.
- Same domain (`venstar`), config entry format, device identifier and unique IDs as the integration built into Home Assistant, so an existing entry, its entity IDs, history and automations carry over.
- Not carried over: setting up a thermostat from `configuration.yaml`, which Home Assistant is removing. Entries that were already imported from YAML work.
