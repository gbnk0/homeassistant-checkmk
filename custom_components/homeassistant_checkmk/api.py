"""Read hosts and services from a Checkmk site's REST API."""

from __future__ import annotations

import logging
import re
from http import HTTPStatus
from typing import Any

from aiohttp import ClientSession
from yarl import URL

from .const import CONF_PORT, CONF_PROTOCOL, CONF_SITE, CONF_VERIFY_SSL

_LOGGER = logging.getLogger(__name__)
_REQUEST_TIMEOUT = 15
_RELEASE_VERSION = re.compile(r"^([0-9]+)\.([0-9]+)(?:\.|$)")


class CheckmkApiError(Exception):
    """The server rejected a Checkmk API request."""

    def __init__(self, status: int, method: str, path: str) -> None:
        self.status = status
        super().__init__(f"Checkmk returned HTTP {status} for {method} {path}")


class CheckmkResponseError(ValueError):
    """The server returned a response that does not match the REST API."""


def field_value(record: dict[str, Any], key: str) -> Any:
    """Read a field exposed either directly or in the REST resource extensions."""
    value = record.get(key)
    extensions = record.get("extensions")
    if value is None and isinstance(extensions, dict):
        return extensions.get(key)
    return value


class CheckmkClient:
    """Use one detected API version for a connection's lifetime."""

    def __init__(self, session: ClientSession, config: dict[str, Any]) -> None:
        protocol = config.get(CONF_PROTOCOL, "https")
        host = config["host"].removeprefix("[").removesuffix("]")
        port = config.get(CONF_PORT, 443 if protocol == "https" else 80)
        self._site = config[CONF_SITE]
        self._api_root = URL.build(scheme=protocol, host=host, port=port).joinpath(
            self._site, "check_mk", "api"
        )
        self._session = session
        self._verify_ssl = protocol == "https" and config.get(CONF_VERIFY_SSL, False)
        self._headers = {
            "Authorization": f"Bearer {config['username']} {config['password']}",
            "Accept": "application/json",
        }
        self._api_version: str | None = None

    async def async_detect_api_version(self) -> str:
        """Use the current route when available and support older servers."""
        if self._api_version is not None:
            return self._api_version

        try:
            server_version = await self._async_version_info("v1")
        except CheckmkApiError as err:
            # A missing route is a reason to try 1.0. Auth and network errors are not.
            if err.status != HTTPStatus.NOT_FOUND:
                raise
        else:
            # Some 2.4 servers answer /version under arbitrary paths. Use their
            # documented 1.0 route even if they also answered the v1 probe.
            if server_version >= (2, 5):
                self._api_version = "v1"

        if self._api_version is None:
            await self._async_version_info("1.0")
            self._api_version = "1.0"
        _LOGGER.debug("Using Checkmk REST API %s", self._api_version)
        return self._api_version

    async def async_get_host_names(self) -> list[str]:
        """List configured hosts, or visible monitoring hosts for read-only users."""
        # A refusal during version detection is not a host-list permission error.
        await self.async_detect_api_version()
        try:
            records = await self._async_collection("GET", "host_config")
        except CheckmkApiError as err:
            if err.status != HTTPStatus.FORBIDDEN:
                raise
            records = []

        if not records:
            _LOGGER.debug(
                "No configured hosts visible; trying Checkmk monitoring hosts"
            )
            records = await self._async_collection("GET", "host")

        names = set()
        for record in records:
            name = (
                record.get("id") or field_value(record, "name") or record.get("title")
            )
            if not isinstance(name, str) or not name.strip():
                raise CheckmkResponseError("Invalid Checkmk host identifier")
            names.add(name)
        return sorted(names, key=str.casefold)

    async def async_get_host_states(self) -> dict[str, int | str | None]:
        """Get all monitored host states in one request."""
        hosts = await self._async_collection(
            "POST", "host", {"columns": ["name", "state"]}
        )
        states = {}
        for host in hosts:
            name = field_value(host, "name") or host.get("id")
            if isinstance(name, str) and name.strip():
                states.setdefault(name, field_value(host, "state"))
        return states

    async def async_get_services(self) -> list[dict[str, Any]]:
        """List monitored services with their current states and performance data."""
        return await self._async_collection(
            "POST",
            "service",
            {
                "sites": [self._site],
                "columns": ["host_name", "description", "state", "perf_data"],
            },
        )

    async def _async_version_info(self, version: str) -> tuple[int, int]:
        payload = await self._async_request(version, "GET", "version")
        versions = payload.get("versions")
        release = versions.get("checkmk") if isinstance(versions, dict) else None
        if isinstance(release, str) and (match := _RELEASE_VERSION.match(release)):
            return int(match[1]), int(match[2])
        raise CheckmkResponseError("Invalid Checkmk version response")

    async def _async_collection(
        self, method: str, resource: str, body: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        version = await self.async_detect_api_version()
        path = f"domain-types/{resource}/collections/all"
        payload = await self._async_request(version, method, path, body)
        records = payload.get("value")
        if not isinstance(records, list) or any(
            not isinstance(record, dict) for record in records
        ):
            raise CheckmkResponseError(f"Invalid Checkmk {resource} collection")
        return records

    async def _async_request(
        self,
        version: str,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self._session.request(
            method,
            self._api_root.joinpath(version, path),
            headers=self._headers,
            json=body,
            ssl=self._verify_ssl,
            timeout=_REQUEST_TIMEOUT,
        ) as response:
            if response.status != HTTPStatus.OK:
                raise CheckmkApiError(response.status, method, path)
            payload = await response.json()
        if not isinstance(payload, dict):
            raise CheckmkResponseError(f"Invalid Checkmk response for {method} {path}")
        return payload
