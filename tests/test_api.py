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


class CheckmkClientTest(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def server(self, software_version, v1_probe_status=200, service_status=200):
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
            if resource == "domain-types/host_config/collections/all":
                return web.json_response({"value": [{"id": "my-server"}]})
            if resource == "domain-types/host/collections/all":
                self.assertEqual((await request.json())["query"]["right"], "my-server")
                return web.json_response({"value": [{"extensions": {"state": 0}}]})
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
                    hosts = await client.async_get_configured_hosts()
                    host = await client.async_get_host("my-server")
                    services = await client.async_get_services()
                    self.assertEqual(hosts, [{"id": "my-server"}])
                    self.assertEqual(host, {"extensions": {"state": 0}})
                    self.assertEqual(services[0]["perf_data"], "power_w=25.56;;;;")
                    await client.async_get_services()

                    probes = [("v1", "GET", "version")]
                    if expected == "1.0":
                        probes.append(("1.0", "GET", "version"))
                    self.assertEqual(
                        calls,
                        probes
                        + [
                            (
                                expected,
                                "GET",
                                "domain-types/host_config/collections/all",
                            ),
                            (expected, "POST", "domain-types/host/collections/all"),
                            (expected, "POST", "domain-types/service/collections/all"),
                            (expected, "POST", "domain-types/service/collections/all"),
                        ],
                    )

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

    async def test_rejects_an_invalid_version_response(self):
        async with self.server("unknown release") as (client, calls):
            with self.assertRaisesRegex(
                CheckmkResponseError, "Invalid Checkmk version"
            ):
                await client.async_detect_api_version()
            self.assertEqual(calls, [("v1", "GET", "version")])
