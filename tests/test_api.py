"""Exercise API detection and the requests used by discovery and polling."""

import unittest
from contextlib import asynccontextmanager

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

from custom_components.homeassistant_checkmk.api import (
    CheckmkApiError,
    CheckmkClient,
    CheckmkResponseError,
)

HOST_CONFIG_PATH = "domain-types/host_config/collections/all"
HOST_PATH = "domain-types/host/collections/all"


class CheckmkClientTest(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def server(
        self,
        software_version,
        v1_probe_status=200,
        service_status=200,
        *,
        configured_payload=None,
        configured_status=200,
        monitoring_hosts=(),
        monitoring_status=200,
        host_state_records=None,
        host_state_status=200,
    ):
        calls = []

        async def route(request):
            version, resource = (
                request.match_info["version"],
                request.match_info["resource"],
            )
            calls.append((version, request.method, resource))
            self.assertEqual(
                request.headers["Authorization"], "Bearer test-user test-secret"
            )
            if resource == "version":
                status = v1_probe_status if version == "v1" else 200
                return web.json_response(
                    {"versions": {"checkmk": software_version}}, status=status
                )
            if resource == HOST_CONFIG_PATH:
                payload = (
                    {"value": [{"id": "my-server", "title": "Server display name"}]}
                    if configured_payload is None
                    else configured_payload
                )
                return web.json_response(payload, status=configured_status)
            if resource == HOST_PATH:
                if request.method == "GET":
                    return web.json_response(
                        {"value": monitoring_hosts}, status=monitoring_status
                    )
                self.assertEqual(await request.json(), {"columns": ["name", "state"]})
                records = (
                    [
                        {"extensions": {"name": "my-server", "state": 0}},
                        {"name": "another-server", "state": 2},
                    ]
                    if host_state_records is None
                    else host_state_records
                )
                return web.json_response({"value": records}, status=host_state_status)
            self.assertIn("perf_data", (await request.json())["columns"])
            return web.json_response(
                {
                    "value": [
                        {
                            "description": "Platform Power",
                            "perf_data": "power_w=25.56;;;;",
                        }
                    ]
                },
                status=service_status,
            )

        app = web.Application()
        app.router.add_route("*", "/cmk/check_mk/api/{version}/{resource:.*}", route)
        async with TestServer(app) as server, ClientSession() as session:
            config = {
                "host": server.host,
                "port": server.port,
                "protocol": "http",
                "site": "cmk",
                "username": "test-user",
                "password": "test-secret",
            }
            yield CheckmkClient(session, config), calls

    async def test_discovers_once_and_uses_same_api_for_hosts_and_services(self):
        for software, probe_status, expected in (
            ("2.5.0p21.community", 200, "v1"),
            ("2.5.0p21.community", 404, "1.0"),
            ("2.4.0p35.cre", 200, "1.0"),
            ("2.4.0p35.cre", 404, "1.0"),
        ):
            with self.subTest(software=software, v1_probe_status=probe_status):
                async with self.server(software, probe_status) as (client, calls):
                    hosts = await client.async_get_host_names()
                    host_states = await client.async_get_host_states()
                    services = await client.async_get_services()
                    self.assertEqual(hosts, ["my-server"])
                    self.assertEqual(host_states, {"my-server": 0, "another-server": 2})
                    self.assertEqual(services[0]["perf_data"], "power_w=25.56;;;;")
                    await client.async_get_services()

                    probes = [("v1", "GET", "version")]
                    if expected == "1.0":
                        probes.append(("1.0", "GET", "version"))
                    self.assertEqual(
                        calls,
                        probes
                        + [
                            (expected, "GET", HOST_CONFIG_PATH),
                            (expected, "POST", HOST_PATH),
                            (expected, "POST", "domain-types/service/collections/all"),
                            (expected, "POST", "domain-types/service/collections/all"),
                        ],
                    )

    async def test_empty_or_forbidden_configured_hosts_use_monitoring_hosts(self):
        for software, api in (("2.4.0p35.cre", "1.0"), ("2.5.0p21.community", "v1")):
            for status in (200, 403):
                with self.subTest(api=api, configured_status=status):
                    async with self.server(
                        software,
                        configured_payload={"value": []},
                        configured_status=status,
                        monitoring_hosts=[
                            {"id": "my-server", "title": "Server display name"},
                            {"extensions": {"name": "another-server"}},
                            {"name": "my-server"},
                        ],
                    ) as (client, calls):
                        self.assertEqual(
                            await client.async_get_host_names(),
                            ["another-server", "my-server"],
                        )
                        self.assertEqual(
                            calls[-2:],
                            [(api, "GET", HOST_CONFIG_PATH), (api, "GET", HOST_PATH)],
                        )

    async def test_no_visible_hosts_is_an_empty_list(self):
        async with self.server(
            "2.5.0p21.community", configured_payload={"value": []}
        ) as (client, calls):
            self.assertEqual(await client.async_get_host_names(), [])
            self.assertEqual(calls[-1], ("v1", "GET", HOST_PATH))

    async def test_host_discovery_does_not_hide_auth_or_server_errors(self):
        for status in (401, 404, 500):
            with self.subTest(status=status):
                async with self.server(
                    "2.5.0p21.community", configured_status=status
                ) as (client, calls):
                    with self.assertRaises(CheckmkApiError) as err:
                        await client.async_get_host_names()
                    self.assertEqual(err.exception.status, status)
                    self.assertEqual(
                        calls,
                        [("v1", "GET", "version"), ("v1", "GET", HOST_CONFIG_PATH)],
                    )

    async def test_host_discovery_does_not_retry_a_forbidden_version_probe(self):
        async with self.server("2.5.0p21.community", 403) as (client, calls):
            with self.assertRaises(CheckmkApiError) as err:
                await client.async_get_host_names()
            self.assertEqual(err.exception.status, 403)
            self.assertEqual(calls, [("v1", "GET", "version")])

    async def test_malformed_hosts_are_not_treated_as_an_empty_list(self):
        for payload in ({}, {"value": [None]}, {"value": [{"id": " "}]}):
            with self.subTest(payload=payload):
                async with self.server(
                    "2.5.0p21.community", configured_payload=payload
                ) as (client, calls):
                    with self.assertRaises(CheckmkResponseError):
                        await client.async_get_host_names()
                    self.assertEqual(
                        calls,
                        [("v1", "GET", "version"), ("v1", "GET", HOST_CONFIG_PATH)],
                    )

    async def test_monitoring_host_access_error_is_not_an_empty_list(self):
        async with self.server(
            "2.5.0p21.community",
            configured_status=403,
            monitoring_status=403,
        ) as (client, calls):
            with self.assertRaises(CheckmkApiError) as err:
                await client.async_get_host_names()
            self.assertEqual(err.exception.status, 403)
            self.assertEqual(calls[-1], ("v1", "GET", HOST_PATH))

    async def test_does_not_fall_back_on_auth_or_server_errors(self):
        for status in (401, 403, 500):
            with self.subTest(status=status):
                async with self.server("2.5.0p21.community", status) as (client, calls):
                    with self.assertRaises(CheckmkApiError) as err:
                        await client.async_get_services()
                    self.assertEqual(err.exception.status, status)
                    self.assertEqual(calls, [("v1", "GET", "version")])

    async def test_service_endpoint_error_does_not_change_api_version(self):
        async with self.server("2.5.0p21.community", service_status=404) as (
            client,
            calls,
        ):
            with self.assertRaises(CheckmkApiError) as err:
                await client.async_get_services()
            self.assertEqual(err.exception.status, 404)
            self.assertEqual(await client.async_detect_api_version(), "v1")
            self.assertEqual(
                calls,
                [
                    ("v1", "GET", "version"),
                    ("v1", "POST", "domain-types/service/collections/all"),
                ],
            )

    async def test_host_states_skip_unusable_names_and_keep_missing_states(self):
        async with self.server(
            "2.5.0p21.community",
            host_state_records=[
                {"extensions": {"name": "my-server"}},
                {"extensions": {"state": 1}},
                {"name": "   ", "state": 2},
                {"name": 42, "state": 2},
            ],
        ) as (client, calls):
            self.assertEqual(await client.async_get_host_states(), {"my-server": None})
            self.assertEqual(
                calls, [("v1", "GET", "version"), ("v1", "POST", HOST_PATH)]
            )

    async def test_host_state_error_does_not_prevent_collecting_services(self):
        for status in (403, 404, 500):
            with self.subTest(status=status):
                async with self.server(
                    "2.5.0p21.community", host_state_status=status
                ) as (client, calls):
                    with self.assertRaises(CheckmkApiError) as err:
                        await client.async_get_host_states()
                    self.assertEqual(err.exception.status, status)
                    self.assertEqual(len(await client.async_get_services()), 1)
                    self.assertEqual(
                        calls,
                        [
                            ("v1", "GET", "version"),
                            ("v1", "POST", HOST_PATH),
                            ("v1", "POST", "domain-types/service/collections/all"),
                        ],
                    )

    async def test_rejects_an_invalid_version_response(self):
        async with self.server("unknown release") as (client, calls):
            with self.assertRaisesRegex(
                CheckmkResponseError, "Invalid Checkmk version"
            ):
                await client.async_detect_api_version()
            self.assertEqual(calls, [("v1", "GET", "version")])
