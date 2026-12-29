<div align="center">

<img src="https://raw.githubusercontent.com/Emkraan/homeassistant-venstar/main/.github/homeassistant-venstar.png" width="160" alt="Venstar">

# Venstar for Home Assistant

One request per poll, and every command confirmed.

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![Release](https://img.shields.io/github/v/release/Emkraan/homeassistant-venstar?include_prereleases)](https://github.com/Emkraan/homeassistant-venstar/releases)
[![Validate](https://img.shields.io/github/actions/workflow/status/Emkraan/homeassistant-venstar/validate.yml?branch=main&label=validate)](https://github.com/Emkraan/homeassistant-venstar/actions/workflows/validate.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

⚠️ 🚨 **This is an unofficial integration and is not affiliated with or endorsed by Venstar.** 🚨 ⚠️

</div>

## Contents

- [Why](#why)
- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Entities](#entities)
- [Actions](#actions)
- [Differences from the built-in integration](#differences-from-the-built-in-integration)
- [Troubleshooting](#troubleshooting)
- [How it works](#how-it-works)
- [Going back to the built-in integration](#going-back-to-the-built-in-integration)
- [License](#license)

## Why

A Venstar ColorTouch closes the connection after every answer. With HTTPS that makes each request a complete TLS handshake, which takes the thermostat 1.4 to 3.3 seconds (measured on a ColorTouch). This integration is built around that: it asks as little as it can, never two things at once, and checks that a command really arrived.

## Features

- **One request per poll** - the state comes in a single request every 60 seconds. Everything else is read less often, at most one extra request with a poll.
- **Mode and setpoint together** - a new mode never runs with the previous setpoint, because both go out in one command.
- **Confirmed commands** - after a command the state is read back. A command that got lost is sent once more; one that never arrives raises an error your automation can see.
- **Steady entities** - a missed answer is tried again at once, and up to three failed polls in a row keep the last good values.
- **Commands first** - a command does not wait behind reads that are still in line.
- **Fresh temperature** - the thermostat entity and the space temperature sensor are updated with every poll.
- **Drop-in** - same domain, config entry, device and unique IDs as the integration built into Home Assistant, so entity IDs, history and automations carry over.
- **No packages** - the client is part of the integration.

## Requirements

| Requirement | Value |
|---|---|
| Home Assistant | 2026.12.0 or newer |
| Device | Venstar ColorTouch or Explorer thermostat with Local API, API version 3 or newer |
| Network | Home Assistant can reach the thermostat on port 80, or on port 443 when it uses SSL |

## Installation

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Emkraan&repository=homeassistant-venstar&category=integration)

1. Add this repository to HACS as a custom repository (category Integration) and download it.
2. Restart Home Assistant.

Because this integration uses the same domain as the one built into Home Assistant, the custom copy replaces it after the restart. An existing Venstar entry keeps working with no changes.

The first releases are betas. To see them in HACS, turn on pre-release versions for this repository.

## Configuration

Turn on Local API on the thermostat, then add the integration from Settings, Devices and services.

| Field | Fill in |
|---|---|
| Host | Hostname or IP address of the thermostat |
| Username, Password | Only when set for the Local API on the thermostat |
| PIN code | Only when the thermostat asks for one |
| Uses an SSL certificate | On when the thermostat has a username and password. The certificate is self-signed and is not checked. |

Use Reconfigure on the entry to change the address or the credentials later.

## Entities

| Platform | Entity | Updated |
|---|---|---|
| climate | Mode, setpoints, fan, presets (none, away, temperature), and the humidity setpoint on models that have one | Every 60 seconds, and after every command |
| sensor | Space temperature, active stage, schedule part | Every 60 seconds |
| sensor | Temperature, humidity, CO2, air quality and battery of the other sensors | Every 5 minutes |
| sensor | Run time today of each heating, cooling and auxiliary stage, free cooling and override; filter use on models that report it | Every 15 minutes |
| binary_sensor | Alerts, such as air filter, UV lamp and service | Every 15 minutes |

The preset `temperature` holds the setpoint, and `none` follows the schedule on the thermostat. The attributes `fan_state` and `hvac_mode` of the climate entity hold the raw state numbers of the API.

## Actions

Give the mode and the temperature in one action. They reach the thermostat in one command:

```yaml
actions:
  - action: climate.set_temperature
    target:
      entity_id: climate.thermostat
    data:
      hvac_mode: heat
      temperature: 70
```

An action raises an error when:

- a temperature is set without a mode while the thermostat is off
- the two setpoints of auto mode are closer together than the thermostat allows
- the thermostat refuses the command, cannot be read afterwards, or still shows another state after a second try

An action can take several seconds, because it waits for the confirmation. When the thermostat does not answer at all it can take more than a minute.

## Differences from the built-in integration

- `climate.set_temperature` with `hvac_mode: off` turns the thermostat off and ignores the temperature.
- `climate.set_temperature` with a mode the thermostat does not have raises an error.
- The current temperature is the space temperature from the state of the thermostat, not the value in its sensor list.
- Setting up a thermostat from `configuration.yaml` is not supported. Entries that were already imported work.
- On commercial models the presets `none` and `temperature` work. There is still no away mode.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Entities are unavailable | Four polls in a row had no answer | Check the address and that Local API is on. The entities return with the next answer. |
| Home Assistant asks to sign in again | The thermostat refused the stored credentials | Enter the username and password set for the Local API |
| "The thermostat could not be read afterwards" | The command was sent, but its result is unknown | Look at the entity after the next poll before you repeat the action |
| Sensors are missing right after a restart | They are read one at a time after the thermostat itself | Wait a minute |

Download the diagnostics from the entry to see failed polls and the last answers. Host, username, password, PIN and thermostat name are removed from it.

Debug logging:

```yaml
logger:
  logs:
    custom_components.venstar: debug
```

## How it works

Every request to a thermostat goes through one lock, shared by polls, commands and the config flow. A request may take 20 seconds, handshake included, and a read that fails is tried once more straight away.

The routine poll reads `/query/info`. Sensors are due every 5 minutes, alerts and run times every 15 minutes. Settings that a model leaves out of `/query/info` are read once after the start and then on their own schedule, the humidity setpoints every hour. A setting the thermostat says it does not have is not asked for again. A failure in any of these reads never affects the climate entity.

The Digest header is sent up front with the last nonce and a rising count. When the thermostat answers 401, the request is repeated once with the new nonce. Two refused polls in a row start the reauthentication flow.

A command holds the lock until the state has been read back. It is put together only once it holds the lock, so a command that waited behind another one or behind a poll uses the state those left. A command without an answer may still have been carried out, so the state is read first, and the command is sent again only when the state is not what was asked for.

## Going back to the built-in integration

Remove the integration in HACS and restart Home Assistant. Do not delete the entry under Devices and services: the built-in integration takes it over, with the same entities.

## License

Apache License 2.0. The rules for differences between thermostat models follow [venstarcolortouch](https://github.com/hpeyerl/venstar_colortouch) by Herb Peyerl, under the MIT License. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
