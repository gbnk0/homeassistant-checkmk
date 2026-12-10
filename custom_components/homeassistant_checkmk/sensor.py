"""Create and update Checkmk sensors for a config entry."""

import logging
from datetime import timedelta

from aiohttp import ClientError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import CheckmkApiError, CheckmkClient, field_value
from .const import (
    CONF_HOST_EXCLUDE,
    CONF_HOST_INCLUDE,
    CONF_METRIC_EXCLUDE,
    CONF_METRIC_INCLUDE,
    CONF_POLL_INTERVAL,
    CONF_SELECTED_HOSTS,
    CONF_SELECTED_METRICS,
    CONF_SELECTED_SERVICES,
    CONF_SERVICE_EXCLUDE,
    CONF_SERVICE_FILTER,
    CONF_SERVICE_INCLUDE,
    DEFAULT_POLL_INTERVAL,
)
from .entities import CheckmkHostSensor, CheckmkMetricSensor, CheckmkServiceSensor
from .utils import (
    match_any,
    metric_selection_allows,
    parse_perf_data,
    selection_allows,
    split_terms,
)

_LOGGER = logging.getLogger(__name__)


class CheckmkHostCoordinator(DataUpdateCoordinator[dict[str, int | str | None]]):
    """Refresh all monitored host states together."""

    def __init__(self, hass, config_entry, client: CheckmkClient, interval: timedelta):
        super().__init__(
            hass,
            _LOGGER,
            name="Checkmk hosts",
            config_entry=config_entry,
            update_interval=interval,
            always_update=False,
        )
        self._client = client

    async def _async_update_data(self) -> dict[str, int | str | None]:
        try:
            return await self._client.async_get_host_states()
        except (CheckmkApiError, ClientError, TimeoutError, ValueError) as err:
            raise UpdateFailed(f"Unable to update Checkmk hosts: {err}") from err


class CheckmkServiceCoordinator(DataUpdateCoordinator):
    """Fetch all Checkmk service states and metrics in one API request."""

    def __init__(self, hass, config_entry, client: CheckmkClient, interval: timedelta):
        super().__init__(
            hass,
            _LOGGER,
            name="Checkmk services",
            config_entry=config_entry,
            update_interval=interval,
            always_update=False,
        )
        self._client = client

    async def _async_update_data(self):
        try:
            services = await self._client.async_get_services()
        except (CheckmkApiError, ClientError, TimeoutError, ValueError) as err:
            raise UpdateFailed(f"Unable to update Checkmk services: {err}") from err

        result = {}
        for service in services:
            host_name = field_value(service, "host_name")
            description = field_value(service, "description")
            if host_name and description:
                metrics = parse_perf_data(
                    field_value(service, "perf_data") or "", description
                )
                result[(host_name, description)] = {
                    "state": field_value(service, "state"),
                    "metrics": {metric["name"]: metric for metric in metrics},
                }
        return result


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up sensors using the existing host, service and metric selections."""
    config = entry.options or entry.data
    client = CheckmkClient(async_get_clientsession(hass), config)
    interval = timedelta(seconds=config.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL))
    filter_terms = split_terms(config.get(CONF_SERVICE_FILTER, ""))
    selected_hosts = set(config.get(CONF_SELECTED_HOSTS, []))
    selected_services = set(config.get(CONF_SELECTED_SERVICES, []))
    selected_metrics = set(config.get(CONF_SELECTED_METRICS, []))
    service_include_terms = split_terms(config.get(CONF_SERVICE_INCLUDE, ""))
    service_exclude_terms = split_terms(config.get(CONF_SERVICE_EXCLUDE, ""))
    host_include_terms = split_terms(config.get(CONF_HOST_INCLUDE, ""))
    host_exclude_terms = split_terms(config.get(CONF_HOST_EXCLUDE, ""))
    metric_include_terms = split_terms(config.get(CONF_METRIC_INCLUDE, ""))
    metric_exclude_terms = split_terms(config.get(CONF_METRIC_EXCLUDE, ""))
    entities = []
    host_names = {}

    def _host_allowed(host_name):
        return selection_allows(
            host_name, selected_hosts, host_include_terms, host_exclude_terms
        )

    def _service_allowed(service_name):
        if not service_name:
            return False
        if filter_terms and not match_any(service_name, filter_terms):
            return False
        return selection_allows(
            service_name,
            selected_services,
            service_include_terms,
            service_exclude_terms,
        )

    def _metric_allowed(service_name, metric_name):
        return metric_selection_allows(
            service_name,
            metric_name,
            selected_metrics,
            metric_include_terms,
            metric_exclude_terms,
        )

    def _include_host(host_name):
        if not _host_allowed(host_name) or host_name in host_names:
            return
        host_names[host_name] = None

    coordinator = CheckmkServiceCoordinator(hass, entry, client, interval)
    await coordinator.async_config_entry_first_refresh()

    # Include hosts with no matching services when service patterns are unset.
    if not (filter_terms or service_include_terms or service_exclude_terms):
        try:
            for host_name in await client.async_get_host_names():
                _include_host(host_name)
        except (CheckmkApiError, ClientError, TimeoutError, ValueError) as err:
            _LOGGER.warning("Unable to list Checkmk hosts: %s", err)

    for (service_host, service_name), service in coordinator.data.items():
        if not _service_allowed(service_name) or not _host_allowed(service_host):
            continue
        _include_host(service_host)
        entities.append(CheckmkServiceSensor(coordinator, service_host, service_name))
        entities.extend(
            CheckmkMetricSensor(coordinator, service_host, service_name, metric)
            for metric in service["metrics"].values()
            if _metric_allowed(service_name, metric["name"])
        )
    if host_names:
        host_coordinator = CheckmkHostCoordinator(hass, entry, client, interval)
        # A host endpoint failure should not prevent service and metric setup.
        await host_coordinator.async_refresh()
        entities.extend(
            CheckmkHostSensor(host_coordinator, name) for name in host_names
        )

    if entities:
        async_add_entities(entities)
    else:
        _LOGGER.error("No hosts found for Checkmk integration.")
