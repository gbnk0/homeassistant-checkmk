# Checkmk

A Home Assistant custom integration that brings Checkmk host status, service
status, and performance metrics into your dashboards and automations.

[![HACS Default](https://img.shields.io/badge/HACS-Default-orange.svg?style=flat-square)](https://www.hacs.xyz/)
[![Latest release](https://img.shields.io/github/v/release/gbnk0/homeassistant-checkmk?style=flat-square)](https://github.com/gbnk0/homeassistant-checkmk/releases/latest)
[![Validate](https://github.com/gbnk0/homeassistant-checkmk/actions/workflows/validate.yml/badge.svg?branch=main)](https://github.com/gbnk0/homeassistant-checkmk/actions/workflows/validate.yml?query=branch%3Amain)
[![MIT License](https://img.shields.io/github/license/gbnk0/homeassistant-checkmk?style=flat-square)](LICENSE)

<!-- ha-marketplace:exclude-start -->

[![Open Checkmk in the Home Assistant Marketplace or HACS](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=gbnk0&repository=homeassistant-checkmk&category=integration)

<!-- ha-marketplace:exclude-end -->

## Features

- Host and service status sensors (OK/WARN/CRIT/UNKNOWN, UP/DOWN/UNREACH).
- Numeric metric sensors for graphing CPU, RAM, disks, temperatures, network
  traffic and any other performance data exposed by Checkmk.
- Guided setup for selecting hosts, services, and numeric metrics.
- Host, service, and metric filters with case-insensitive wildcards or regular expressions.
- HTTPS or HTTP, custom ports, and optional TLS certificate verification.

## Compatibility

- Home Assistant 2025.1 or later.
- The integration uses [REST API `1.0` on Checkmk 2.4 and `v1` on Checkmk 2.5](https://docs.checkmk.com/latest/en/rest_api.html#versioning).
  It tries `1.0` if the `v1` version endpoint is missing. Discovery and polling
  both use the same route, so there is no API version setting to change.
- Switching API versions keeps your saved filters and entity IDs. Dashboards,
  automations, and history stay attached to the same entities.

## Installation

### Home Assistant Marketplace or HACS

- **Home Assistant 2026.11 or later:** open **Settings → Marketplace**, search
  for **Checkmk**, and select **Install** to open setup.
- **Earlier Home Assistant versions:** find **Checkmk** in the default HACS
  catalogue, select **Download**, and restart Home Assistant.

### Manual

1. Copy `custom_components/homeassistant_checkmk` into your Home Assistant `config/custom_components`.
2. Restart Home Assistant.

## Configuration (UI)

Open **Settings → Devices & services → Add integration → Checkmk**.

For `https://monitoring.example.com/cmk/`, enter `monitoring.example.com` as the
host, `cmk` as the site, and HTTPS with port `443`. Use a Checkmk automation
user and its automation secret. The account needs permission to read live host
and service data. If it cannot access Setup or sees no configured hosts, the
integration discovers the hosts the account can see in monitoring instead.

The setup then connects to Checkmk and walks through four short pages:

1. Connection settings
2. Discovered hosts
3. Services found on the selected hosts
4. Numeric metrics found on the selected services

Select items directly or add case-insensitive include patterns. Separate
patterns with spaces, commas, or new lines:

- Wildcard: `my-server*`, `CPU*`, or `Filesystem*`
- Regular expression: `re:^my-server-[0-9]+$` or `re:^(CPU|Memory)$`

You can match a metric by name or by `service::metric`. Exclusions take
priority over both explicit selections and include patterns. To edit an existing
installation, open **Settings → Devices & services → Checkmk → Configure**.
The wizard refreshes the available hosts, services, and metrics after you submit
the connection settings. Saving reloads the integration automatically.

Set **Refresh interval (seconds)** on the connection page to choose how often
Home Assistant reads from Checkmk. The default is 60 seconds; accepted values
range from 15 to 3600. The integration uses one request for host states and a
separate request for service states and metrics, rather than polling each
host individually. A shorter interval does not change how often Checkmk runs
its own checks.

## Entities

The integration creates:

- One sensor per host
- One status sensor per service
- One numeric sensor per Checkmk performance metric

Numeric sensors use Home Assistant's `measurement` state class, so you can
graph them on a dashboard. Recognized units such as bytes, seconds, watts, and
degrees Celsius are mapped to the corresponding Home Assistant device class.
Checkmk warning, critical, minimum and maximum values appear as attributes
when available.

Metrics named `power_w` are recognized as power measurements in watts even when
Checkmk omits the unit from its performance data. Select their services and
metrics in the configuration assistant to import them.

## Troubleshooting

- **HTTP 401 or 403:** verify the automation username, secret, and permissions.
- **No hosts are visible:** check the site name and whether the automation user
  can see at least one monitored host.
- **Connection errors:** check the host, site, protocol, and port from your Home
  Assistant host.
- **Certificate errors:** with **Verify SSL** enabled, Home Assistant must
  trust the certificate's issuing CA. Prefer a trusted certificate. Only turn
  verification off for a known server on a trusted network.
- **Missing metrics:** confirm that the service exposes performance data in
  Checkmk and that your host, service, and metric filters include it.
- **API version:** enable debug logging to see the selected route.

```yaml
logger:
  default: warning
  logs:
    custom_components.homeassistant_checkmk: debug
```

## Releases and versions

Stable versions are published as GitHub Releases from semantic Git tags named
`vMAJOR.MINOR.PATCH` (for example, `v0.2.0`). The integration manifest uses the
same version without the leading `v`. Install and update from a published
release through the Marketplace or HACS.

## Running the tests

From the repository root, run `python -m pip install aiohttp`, then
`python -m unittest discover -s tests -v`. The tests use a local HTTP server;
no Checkmk credentials are needed.

## Special thanks

- [mattmeiser](https://github.com/mattmeiser) for fixing host sensors that stayed at `unknown` ([#3](https://github.com/gbnk0/homeassistant-checkmk/pull/3)).
- [craigusus](https://github.com/craigusus) for improving host discovery for read-only accounts and testing it with a Guest account ([#4](https://github.com/gbnk0/homeassistant-checkmk/pull/4)).
