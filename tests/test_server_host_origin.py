# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import pytest
from fastmcp import FastMCP
from pydantic import ValidationError
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from itential_mcp.config import converters
from itential_mcp.config.models import ServerConfig
from itential_mcp.server.server import _is_loopback, _parse_csv, _protection_mode


def _client(
    *,
    mode: bool | str = "auto",
    hosts: list[str] | None = None,
    origins: list[str] | None = None,
    bind: str = "127.0.0.1",
) -> TestClient:
    """Build an app via the same http_app call path used by Server.run()."""
    mcp = FastMCP("test")

    @mcp.custom_route("/status/healthz", methods=["GET"])
    async def healthz(request):
        return PlainTextResponse("ok")

    app = mcp.http_app(
        path="/mcp",
        host_origin_protection=mode,
        allowed_hosts=hosts,
        allowed_origins=origins,
    )
    # TestClient reports the ASGI server tuple from base_url's host.
    return TestClient(app, base_url=f"http://{bind}:8000")


def _get(client: TestClient, path: str = "/status/healthz", **headers: str):
    return client.get(path, headers=headers)


class TestLoopbackDefault:
    def test_allowed_host_passes(self):
        assert _get(_client(), Host="localhost:8000").status_code == 200

    def test_bad_host_421(self):
        assert _get(_client(), Host="evil.example.com").status_code == 421

    def test_bad_origin_403(self):
        r = _get(_client(), Origin="https://evil.example.com")
        assert r.status_code == 403

    def test_loopback_origin_passes(self):
        r = _get(_client(), Origin="http://localhost:3000", Host="localhost:8000")
        assert r.status_code == 200

    def test_no_origin_passes(self):
        assert _get(_client()).status_code == 200


class TestExplicitAllowlists:
    def test_allowed_host_and_origin(self):
        c = _client(
            hosts=["mcp.example.com"],
            origins=["https://app.example.com"],
            bind="0.0.0.0",
        )
        r = _get(c, Host="mcp.example.com", Origin="https://app.example.com")
        assert r.status_code == 200

    def test_unlisted_origin_403(self):
        c = _client(hosts=["mcp.example.com"], origins=["https://app.example.com"])
        r = _get(c, Host="mcp.example.com", Origin="https://other.example.com")
        assert r.status_code == 403

    def test_probe_with_unlisted_host_421(self):
        """Documented caveat: probes using a pod IP Host header are rejected."""
        c = _client(hosts=["mcp.example.com"], bind="0.0.0.0")
        assert _get(c, Host="10.1.2.3:8000").status_code == 421

    def test_wildcard_hosts_and_origins(self):
        c = _client(hosts=["*"], origins=["*"], bind="0.0.0.0")
        r = _get(c, Host="10.1.2.3:8000", Origin="https://anything.example.com")
        assert r.status_code == 200


class TestDisabledAndAuto:
    def test_false_disables(self):
        c = _client(mode=False)
        r = _get(c, Host="evil.example.com", Origin="https://evil.example.com")
        assert r.status_code == 200

    def test_auto_wildcard_bind_without_allowlist_validates_nothing(self):
        c = _client(bind="0.0.0.0")
        r = _get(c, Host="evil.example.com", Origin="https://evil.example.com")
        assert r.status_code == 200

    def test_true_validates_everywhere(self):
        c = _client(mode=True, bind="0.0.0.0")
        assert _get(c, Host="evil.example.com").status_code == 421


class TestConfig:
    def test_defaults(self, monkeypatch):
        for k in (
            "ITENTIAL_MCP_SERVER_HOST_ORIGIN_PROTECTION",
            "ITENTIAL_MCP_SERVER_ALLOWED_HOSTS",
            "ITENTIAL_MCP_SERVER_ALLOWED_ORIGINS",
        ):
            monkeypatch.delenv(k, raising=False)
        cfg = ServerConfig()
        assert cfg.host_origin_protection == "auto"
        assert cfg.allowed_hosts is None
        assert cfg.allowed_origins is None

    @pytest.mark.parametrize("raw,expected", [("TRUE", "true"), (" False ", "false")])
    def test_normalized(self, raw, expected):
        assert ServerConfig(host_origin_protection=raw).host_origin_protection == (
            expected
        )

    def test_invalid_rejected(self):
        with pytest.raises(ValidationError, match="auto, true, false"):
            ServerConfig(host_origin_protection="maybe")

    def test_env_invalid_rejected(self, monkeypatch):
        monkeypatch.setenv("ITENTIAL_MCP_SERVER_HOST_ORIGIN_PROTECTION", "maybe")
        with pytest.raises(ValidationError, match="auto, true, false"):
            ServerConfig()

    @pytest.mark.parametrize(
        "raw,expected",
        [("auto", "auto"), ("TRUE", "true"), ("False", "false"), ("Auto", "auto")],
    )
    def test_env_valid_mixed_case(self, monkeypatch, raw, expected):
        monkeypatch.setenv("ITENTIAL_MCP_SERVER_HOST_ORIGIN_PROTECTION", raw)
        assert ServerConfig().host_origin_protection == expected

    def test_env(self, monkeypatch):
        monkeypatch.setenv("ITENTIAL_MCP_SERVER_HOST_ORIGIN_PROTECTION", "false")
        monkeypatch.setenv("ITENTIAL_MCP_SERVER_ALLOWED_HOSTS", "a.com, b.com")
        cfg = ServerConfig()
        assert cfg.host_origin_protection == "false"
        assert converters.server_to_dict(cfg)["allowed_hosts"] == {"a.com", "b.com"}

    def test_cli_flags_derived(self):
        import argparse

        from itential_mcp.cli.argument_groups import add_server_group

        cmd = argparse.ArgumentParser()
        add_server_group(cmd)
        ns = cmd.parse_args(
            [
                "--host-origin-protection",
                "true",
                "--allowed-hosts",
                "a.com",
                "--allowed-origins",
                "https://a.com",
            ]
        )
        assert ns.server_host_origin_protection == "true"
        assert ns.server_allowed_hosts == "a.com"
        assert ns.server_allowed_origins == "https://a.com"

        with pytest.raises(SystemExit):
            cmd.parse_args(["--host-origin-protection", "maybe"])


class TestHelpers:
    def test_parse_csv(self):
        assert _parse_csv(None) is None
        assert _parse_csv(" , ") is None
        assert _parse_csv("a, b,") == ["a", "b"]

    def test_protection_mode(self):
        assert _protection_mode("auto") == "auto"
        assert _protection_mode("true") is True
        assert _protection_mode("false") is False

    @pytest.mark.parametrize(
        "host,expected",
        [
            ("127.0.0.1", True),
            ("::1", True),
            ("[::1]", True),
            ("localhost", True),
            ("0.0.0.0", False),
            ("mcp.example.com", False),
        ],
    )
    def test_is_loopback(self, host, expected):
        assert _is_loopback(host) is expected
