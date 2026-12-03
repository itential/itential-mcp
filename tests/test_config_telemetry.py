# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the [telemetry] configuration section."""

import os

import pytest
from pydantic import ValidationError

from itential_mcp import config as config_module
from itential_mcp import defaults
from itential_mcp.config import TelemetryConfig
from itential_mcp.config import loaders
from itential_mcp.core import env
from itential_mcp.core.exceptions import ConfigurationException
from itential_mcp.utilities import string as stringutils


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Remove ITENTIAL_MCP_* and OTEL_* variables for every test."""
    for key in list(os.environ):
        if key.startswith(("ITENTIAL_MCP_", "OTEL_")):
            monkeypatch.delenv(key, raising=False)
    config_module.get.cache_clear()
    yield
    config_module.get.cache_clear()


def _write(tmp_path, body: str) -> str:
    path = tmp_path / "mcp.conf"
    path.write_text(body)
    return str(path)


class TestDefaults:
    def test_default_values(self):
        cfg = TelemetryConfig()
        assert cfg.enabled is False
        assert cfg.mode == "native"
        assert cfg.endpoint is None
        assert cfg.protocol is None
        assert cfg.headers is None
        assert cfg.service_name is None
        assert cfg.sampling_ratio is None
        assert cfg.resource_attributes is None
        assert cfg.insecure is False
        assert cfg.certificate_file is None
        assert cfg.shutdown_timeout == 5.0
        assert cfg.redact_exceptions is False

    def test_defaults_module(self):
        assert defaults.ITENTIAL_MCP_TELEMETRY_ENABLED is False
        assert defaults.ITENTIAL_MCP_TELEMETRY_MODE == "native"
        assert defaults.ITENTIAL_MCP_TELEMETRY_INSECURE is False
        assert defaults.ITENTIAL_MCP_TELEMETRY_REDACT_EXCEPTIONS is False

    def test_root_config_includes_telemetry(self):
        assert config_module.Config().telemetry.enabled is False

    def test_frozen(self):
        with pytest.raises(Exception):
            TelemetryConfig().enabled = True


class TestEnvOverride:
    def test_env_vars(self, monkeypatch):
        values = {
            "ENABLED": "true",
            "MODE": "propagation_only",
            "ENDPOINT": "http://collector:4318",
            "PROTOCOL": "grpc",
            "HEADERS": "authorization=Bearer abc",
            "SERVICE_NAME": "svc",
            "SAMPLING_RATIO": "0.25",
            "RESOURCE_ATTRIBUTES": "env=prod",
            "INSECURE": "true",
            "CERTIFICATE_FILE": "/etc/ca.pem",
            "SHUTDOWN_TIMEOUT": "2.5",
            "REDACT_EXCEPTIONS": "true",
        }
        for key, value in values.items():
            monkeypatch.setenv(f"ITENTIAL_MCP_TELEMETRY_{key}", value)

        cfg = TelemetryConfig()

        assert cfg.enabled is True
        assert cfg.mode == "propagation_only"
        assert cfg.endpoint == "http://collector:4318"
        assert cfg.protocol == "grpc"
        assert cfg.headers == "authorization=Bearer abc"
        assert cfg.service_name == "svc"
        assert cfg.sampling_ratio == 0.25
        assert cfg.resource_attributes == "env=prod"
        assert cfg.insecure is True
        assert cfg.certificate_file == "/etc/ca.pem"
        assert cfg.shutdown_timeout == 2.5
        assert cfg.redact_exceptions is True

    def test_standard_otel_env_does_not_populate_fields(self, monkeypatch):
        """OTEL_* variables are applied by the bootstrap, not copied here."""
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://x:4318")
        monkeypatch.setenv("OTEL_SERVICE_NAME", "other")
        cfg = TelemetryConfig()
        assert cfg.endpoint is None
        assert cfg.service_name is None


class TestSecretMasking:
    def test_headers_not_in_repr(self):
        cfg = TelemetryConfig(headers="authorization=Bearer topsecret")
        assert "topsecret" not in repr(cfg)
        assert "topsecret" not in str(cfg)
        assert "headers" not in repr(cfg)


class TestValidation:
    def test_invalid_protocol(self):
        with pytest.raises(ValidationError):
            TelemetryConfig(protocol="http/json")

    def test_invalid_mode(self):
        with pytest.raises(ValidationError):
            TelemetryConfig(mode="loud")

    @pytest.mark.parametrize("ratio", [-0.1, 1.1, 5])
    def test_invalid_ratio(self, ratio):
        with pytest.raises(ValidationError):
            TelemetryConfig(sampling_ratio=ratio)

    @pytest.mark.parametrize("timeout", [0, -1, -0.5])
    def test_invalid_shutdown_timeout(self, timeout):
        with pytest.raises(ValidationError):
            TelemetryConfig(shutdown_timeout=timeout)

    def test_invalid_shutdown_timeout_from_env(self, monkeypatch):
        monkeypatch.setenv("ITENTIAL_MCP_TELEMETRY_SHUTDOWN_TIMEOUT", "0")
        with pytest.raises(ValidationError):
            TelemetryConfig()

    @pytest.mark.parametrize("ratio", [0, 0.0, 0.5, 1, 1.0])
    def test_valid_ratio(self, ratio):
        assert TelemetryConfig(sampling_ratio=ratio).sampling_ratio == ratio

    def test_invalid_ratio_from_env(self, monkeypatch):
        monkeypatch.setenv("ITENTIAL_MCP_TELEMETRY_SAMPLING_RATIO", "2")
        with pytest.raises(ValidationError):
            TelemetryConfig()


class TestLoader:
    def test_section_recognized(self):
        assert "telemetry" in loaders._RECOGNIZED_SECTIONS

    def test_file_values_parse(self, tmp_path, monkeypatch):
        path = _write(
            tmp_path,
            "[telemetry]\nenabled = true\nendpoint = http://c:4318\n"
            "sampling_ratio = 0.5\nmode = native\nprotocol = grpc\n",
        )
        monkeypatch.setenv("ITENTIAL_MCP_CONFIG", path)

        cfg = config_module.get().telemetry

        assert cfg.enabled is True
        assert cfg.endpoint == "http://c:4318"
        assert cfg.sampling_ratio == 0.5
        assert cfg.protocol == "grpc"

    def test_env_beats_file(self, tmp_path, monkeypatch):
        path = _write(tmp_path, "[telemetry]\nendpoint = http://file:4318\n")
        monkeypatch.setenv("ITENTIAL_MCP_CONFIG", path)
        monkeypatch.setenv("ITENTIAL_MCP_TELEMETRY_ENDPOINT", "http://env:4318")

        assert config_module.get().telemetry.endpoint == "http://env:4318"

    def test_unknown_key_ignored_like_other_sections(self, tmp_path, monkeypatch):
        """Unknown keys in a recognized section are dropped for every section
        ([server], [platform], [auth]); [telemetry] behaves the same."""
        path = _write(tmp_path, "[telemetry]\nbogus = 1\nenabled = true\n")
        monkeypatch.setenv("ITENTIAL_MCP_CONFIG", path)

        assert config_module.get().telemetry.enabled is True

    def test_unknown_section_message_lists_telemetry(self, tmp_path, monkeypatch):
        path = _write(tmp_path, "[bogus]\nx = 1\n")
        monkeypatch.setenv("ITENTIAL_MCP_CONFIG", path)

        with pytest.raises(ConfigurationException, match="telemetry"):
            config_module.get()


class TestFloatHelpers:
    @pytest.mark.parametrize(
        "value,expected",
        [(None, None), ("", None), ("  ", None), ("0.5", 0.5), (1, 1.0)],
    )
    def test_tofloat(self, value, expected):
        assert stringutils.tofloat(value) == expected

    def test_tofloat_invalid(self):
        with pytest.raises(ValueError):
            stringutils.tofloat("abc")

    def test_getfloat(self, monkeypatch):
        assert env.getfloat("X_TEST_FLOAT", None) is None
        monkeypatch.setenv("X_TEST_FLOAT", "0.75")
        assert env.getfloat("X_TEST_FLOAT", None) == 0.75


class TestRedactExceptionsFile:
    def test_file_value(self, tmp_path, monkeypatch):
        path = _write(tmp_path, "[telemetry]\nredact_exceptions = true\n")
        monkeypatch.setenv("ITENTIAL_MCP_CONFIG", path)
        assert config_module.get().telemetry.redact_exceptions is True
