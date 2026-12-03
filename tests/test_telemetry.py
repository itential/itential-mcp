# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the OpenTelemetry bootstrap in itential_mcp.telemetry."""

import builtins
import os
import sys
from unittest.mock import MagicMock, patch

import fastmcp
import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.sdk.trace.sampling import ParentBased

from itential_mcp import telemetry
from itential_mcp.config import TelemetryConfig
from itential_mcp.core.exceptions import ConfigurationException

pytestmark = pytest.mark.usefixtures("otel_isolation")


@pytest.fixture(autouse=True)
def _clean_otel_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith(("OTEL_", "ITENTIAL_MCP_TELEMETRY_")):
            monkeypatch.delenv(key, raising=False)


def _enabled(**kwargs) -> TelemetryConfig:
    return TelemetryConfig(enabled=True, **kwargs)


def _block_imports(monkeypatch, *prefixes: str) -> None:
    """Make imports of modules starting with the prefixes raise ImportError."""
    real_import = builtins.__import__

    def fake(name, *args, **kwargs):
        if name.startswith(prefixes):
            raise ImportError(f"blocked {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake)


class TestDisabled:
    def test_noop_does_not_import_sdk_or_touch_fastmcp(self, monkeypatch):
        fastmcp.settings.telemetry_mode = "propagation_only"
        monkeypatch.delitem(sys.modules, "opentelemetry.sdk.trace", raising=False)
        _block_imports(monkeypatch, "opentelemetry.sdk")

        telemetry.configure_tracing(TelemetryConfig(mode="off"))

        assert telemetry._provider is None
        assert fastmcp.settings.telemetry_mode == "propagation_only"

    def test_shutdown_without_configure_is_noop(self):
        telemetry.shutdown_tracing()


class TestExtraMissing:
    def test_sdk_missing(self, monkeypatch):
        _block_imports(monkeypatch, "opentelemetry.sdk")

        with pytest.raises(ConfigurationException, match=r"itential-mcp\[otel\]"):
            telemetry.configure_tracing(_enabled())

        assert telemetry._provider is None

    def test_http_exporter_missing(self, monkeypatch):
        _block_imports(monkeypatch, "opentelemetry.exporter")

        with pytest.raises(ConfigurationException, match=r"itential-mcp\[otel\]"):
            telemetry.configure_tracing(_enabled())

    def test_grpc_exporter_missing(self, monkeypatch):
        _block_imports(monkeypatch, "opentelemetry.exporter", "grpc")

        with pytest.raises(ConfigurationException, match=r"otel-grpc"):
            telemetry.configure_tracing(_enabled(protocol="grpc"))


class TestProvider:
    def test_builds_provider_processor_and_sampler(self):
        exporter = InMemorySpanExporter()
        with patch.object(telemetry, "_build_exporter", return_value=exporter):
            telemetry.configure_tracing(
                _enabled(
                    sampling_ratio=0.5,
                    service_name="svc",
                    resource_attributes="env=prod,team=net",
                )
            )

        provider = trace.get_tracer_provider()
        assert isinstance(provider, TracerProvider)
        assert provider is telemetry._provider
        assert isinstance(provider.sampler, ParentBased)
        assert provider.sampler._root.rate == 0.5
        attrs = provider.resource.attributes
        assert attrs["service.name"] == "svc"
        assert attrs["env"] == "prod"
        assert attrs["team"] == "net"
        processors = provider._active_span_processor._span_processors
        assert len(processors) == 1
        assert isinstance(processors[0], BatchSpanProcessor)
        assert fastmcp.settings.telemetry_mode == "native"

    def test_mode_passthrough(self):
        with patch.object(telemetry, "_build_exporter", return_value=MagicMock()):
            telemetry.configure_tracing(_enabled(mode="propagation_only"))
        assert fastmcp.settings.telemetry_mode == "propagation_only"

    def test_mode_off_skips_provider(self):
        telemetry.configure_tracing(_enabled(mode="off"))
        assert fastmcp.settings.telemetry_mode == "off"
        assert telemetry._provider is None

    def test_idempotent(self):
        with patch.object(
            telemetry, "_build_exporter", return_value=InMemorySpanExporter()
        ) as build:
            telemetry.configure_tracing(_enabled())
            first = telemetry._provider
            telemetry.configure_tracing(_enabled())

        assert telemetry._provider is first
        assert build.call_count == 1

    def test_shutdown_stops_exporter_and_clears_state(self):
        exporter = InMemorySpanExporter()
        with patch.object(telemetry, "_build_exporter", return_value=exporter):
            telemetry.configure_tracing(_enabled())
            with trace.get_tracer("t").start_as_current_span("s"):
                pass
            telemetry.shutdown_tracing()

        assert telemetry._provider is None
        assert exporter._stopped is True

    def test_shutdown_calls_provider_shutdown(self):
        provider = MagicMock()
        telemetry._provider = provider
        telemetry.shutdown_tracing()
        provider.force_flush.assert_called_once_with(timeout_millis=5000)
        provider.shutdown.assert_called_once_with()

    def test_shutdown_timeout_from_config(self):
        with patch.object(telemetry, "_build_exporter", return_value=MagicMock()):
            telemetry.configure_tracing(_enabled(shutdown_timeout=2.5))
        provider = MagicMock()
        telemetry._provider = provider
        telemetry.shutdown_tracing()
        provider.force_flush.assert_called_once_with(timeout_millis=2500)
        assert telemetry._provider is None

    def test_shutdown_swallows_errors(self):
        provider = MagicMock()
        provider.shutdown.side_effect = RuntimeError("collector down secret-key")
        telemetry._provider = provider
        with patch.object(telemetry.logging, "debug") as debug:
            telemetry.shutdown_tracing()
        assert telemetry._provider is None
        assert "secret-key" not in debug.call_args.args[0]


class TestPrecedence:
    def test_service_name_default(self):
        assert telemetry._build_resource_attributes(TelemetryConfig()) == {
            "service.name": "itential-mcp"
        }

    def test_service_name_from_otel_env(self, monkeypatch):
        monkeypatch.setenv("OTEL_SERVICE_NAME", "from-env")
        assert "service.name" not in telemetry._build_resource_attributes(
            TelemetryConfig()
        )

    def test_service_name_from_otel_resource_attributes(self, monkeypatch):
        monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "a=b,service.name=x")
        assert "service.name" not in telemetry._build_resource_attributes(
            TelemetryConfig()
        )

    def test_config_service_name_beats_env(self, monkeypatch):
        monkeypatch.setenv("OTEL_SERVICE_NAME", "from-env")
        attrs = telemetry._build_resource_attributes(
            TelemetryConfig(service_name="mine")
        )
        assert attrs["service.name"] == "mine"

    def test_resource_attributes_service_name(self):
        attrs = telemetry._build_resource_attributes(
            TelemetryConfig(resource_attributes="service.name=ra")
        )
        assert attrs["service.name"] == "ra"

    def test_resource_merges_otel_env(self, monkeypatch):
        monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "from_env=1")
        with patch.object(telemetry, "_build_exporter", return_value=MagicMock()):
            telemetry.configure_tracing(_enabled(resource_attributes="mine=2"))
        attrs = telemetry._provider.resource.attributes
        assert attrs["from_env"] == "1"
        assert attrs["mine"] == "2"
        assert attrs["service.name"] == "itential-mcp"

    def test_protocol_resolution(self, monkeypatch):
        assert telemetry._resolve_protocol(TelemetryConfig()) == "http/protobuf"
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_PROTOCOL", "grpc")
        assert telemetry._resolve_protocol(TelemetryConfig()) == "grpc"
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_PROTOCOL", "http/protobuf")
        assert telemetry._resolve_protocol(TelemetryConfig()) == "http/protobuf"
        assert telemetry._resolve_protocol(TelemetryConfig(protocol="grpc")) == "grpc"

    def test_protocol_unsupported(self, monkeypatch):
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_PROTOCOL", "http/json")
        with pytest.raises(ConfigurationException, match="http/json"):
            telemetry._resolve_protocol(TelemetryConfig())

    def test_ratio_resolution(self, monkeypatch):
        assert telemetry._resolve_ratio(TelemetryConfig()) == 1.0
        monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", "0.1")
        assert telemetry._resolve_ratio(TelemetryConfig()) == 0.1
        assert telemetry._resolve_ratio(TelemetryConfig(sampling_ratio=0.0)) == 0.0

    @pytest.mark.parametrize("bad", ["abc", "2", "-1"])
    def test_ratio_invalid_env(self, monkeypatch, bad):
        monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", bad)
        with pytest.raises(ConfigurationException):
            telemetry._resolve_ratio(TelemetryConfig())


class TestExporterTimeout:
    @staticmethod
    def _timeout_for(cfg):
        with patch(
            "opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter"
        ) as cls:
            telemetry._build_exporter(cfg, "http/protobuf")
        return cls.call_args.kwargs["timeout"]

    def test_uses_shutdown_timeout(self):
        assert self._timeout_for(TelemetryConfig(shutdown_timeout=3)) == 3

    @pytest.mark.parametrize(
        "var", ["OTEL_EXPORTER_OTLP_TRACES_TIMEOUT", "OTEL_EXPORTER_OTLP_TIMEOUT"]
    )
    def test_otel_env_timeout_wins(self, monkeypatch, var):
        monkeypatch.setenv(var, "20")
        assert self._timeout_for(TelemetryConfig(shutdown_timeout=3)) is None


class TestHelpers:
    def test_parse_pairs(self):
        assert telemetry._parse_pairs("a=1, b = x%20y ,,c=d=e", name="n") == {
            "a": "1",
            "b": "x y",
            "c": "d=e",
        }
        assert telemetry._parse_pairs(None, name="n") == {}

    @pytest.mark.parametrize("bad", ["novalue", "=x", "a=1,secretvalue"])
    def test_parse_pairs_invalid_does_not_echo(self, bad):
        with pytest.raises(ConfigurationException) as exc:
            telemetry._parse_pairs(bad, name="headers")
        assert "secretvalue" not in str(exc.value)
        assert "novalue" not in str(exc.value)

    @pytest.mark.parametrize(
        "given,expected",
        [
            ("http://h:4318", "http://h:4318/v1/traces"),
            ("http://h:4318/", "http://h:4318/v1/traces"),
            ("http://h:4318/v1/traces", "http://h:4318/v1/traces"),
            ("http://h/otlp", "http://h/otlp/v1/traces"),
        ],
    )
    def test_http_endpoint(self, given, expected):
        assert telemetry._http_endpoint(given) == expected


class TestBuildExporter:
    def test_http_exporter_args(self, tmp_path):
        ca = tmp_path / "ca.pem"
        ca.write_text("x")
        with patch(
            "opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter"
        ) as cls:
            telemetry._build_exporter(
                TelemetryConfig(
                    endpoint="http://h:4318",
                    headers="authorization=Bearer t",
                    certificate_file=str(ca),
                ),
                "http/protobuf",
            )
        cls.assert_called_once_with(
            endpoint="http://h:4318/v1/traces",
            certificate_file=str(ca),
            headers={"authorization": "Bearer t"},
            timeout=5.0,
        )

    def test_http_exporter_defers_to_env_when_unset(self):
        with patch(
            "opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter"
        ) as cls:
            telemetry._build_exporter(TelemetryConfig(), "http/protobuf")
        cls.assert_called_once_with(
            endpoint=None, certificate_file=None, headers=None, timeout=5.0
        )

    def test_http_exporter_honors_otel_env(self, monkeypatch):
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://envhost:4318")
        exporter = telemetry._build_exporter(TelemetryConfig(), "http/protobuf")
        assert exporter._endpoint == "http://envhost:4318/v1/traces"

    def test_grpc_exporter(self, tmp_path):
        ca = tmp_path / "ca.pem"
        ca.write_bytes(b"pem")
        fake_grpc = MagicMock()
        fake_mod = MagicMock()
        modules = {
            "grpc": fake_grpc,
            "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": fake_mod,
        }
        with patch.dict(sys.modules, modules):
            telemetry._build_exporter(
                TelemetryConfig(
                    endpoint="collector:4317",
                    insecure=True,
                    headers="k=v",
                    certificate_file=str(ca),
                ),
                "grpc",
            )
        fake_grpc.ssl_channel_credentials.assert_called_once_with(
            root_certificates=b"pem"
        )
        fake_mod.OTLPSpanExporter.assert_called_once_with(
            endpoint="collector:4317",
            insecure=True,
            credentials=fake_grpc.ssl_channel_credentials.return_value,
            headers={"k": "v"},
            timeout=5.0,
        )

    def test_grpc_defaults(self):
        fake_mod = MagicMock()
        modules = {
            "grpc": MagicMock(),
            "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": fake_mod,
        }
        with patch.dict(sys.modules, modules):
            telemetry._build_exporter(TelemetryConfig(), "grpc")
        fake_mod.OTLPSpanExporter.assert_called_once_with(
            endpoint=None,
            insecure=None,
            credentials=None,
            headers=None,
            timeout=5.0,
        )

    def test_grpc_unreadable_certificate(self, tmp_path):
        modules = {
            "grpc": MagicMock(),
            "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": MagicMock(),
        }
        with patch.dict(sys.modules, modules):
            with pytest.raises(ConfigurationException, match="certificate_file"):
                telemetry._build_exporter(
                    TelemetryConfig(certificate_file=str(tmp_path / "missing.pem")),
                    "grpc",
                )

    def test_endpoint_userinfo_never_logged(self):
        """Credentials embedded in the endpoint URL must not reach any log."""
        import logging as stdlib_logging

        from itential_mcp.core import metadata

        records: list[stdlib_logging.LogRecord] = []

        class Capture(stdlib_logging.Handler):
            def emit(self, record):
                records.append(record)

        logger = stdlib_logging.getLogger(metadata.name)
        handler = Capture(level=stdlib_logging.DEBUG)
        old_level = logger.level
        logger.addHandler(handler)
        logger.setLevel(stdlib_logging.DEBUG)

        url = "https://user:s3cretpw@collector.example.com:4318"
        try:
            with patch.object(telemetry, "_build_exporter", return_value=MagicMock()):
                telemetry.configure_tracing(_enabled(endpoint=url))
            telemetry._provider.shutdown = MagicMock(side_effect=RuntimeError(url))
            telemetry.shutdown_tracing()
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)

        assert records, "expected at least one log record"
        text = " ".join(r.getMessage() for r in records)
        assert "s3cretpw" not in text
        assert "collector.example.com" not in text

    def test_headers_never_logged(self):
        with patch.object(telemetry, "_build_exporter", return_value=MagicMock()):
            with patch.object(telemetry.logging, "info") as info:
                telemetry.configure_tracing(
                    _enabled(
                        headers="authorization=Bearer topsecret",
                        endpoint="http://h:4318",
                    )
                )
        logged = " ".join(str(c) for c in info.call_args_list)
        assert "topsecret" not in logged
        assert "h:4318" not in logged
