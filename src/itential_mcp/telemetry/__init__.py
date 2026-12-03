# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""OpenTelemetry tracing bootstrap for the Itential MCP server.

FastMCP 4 emits native OpenTelemetry spans using only the OpenTelemetry API,
which is a no-op until an SDK TracerProvider is installed. This module is
the only place that installs one. It adds no spans, attributes, metrics or
logs of its own: it translates the ``[telemetry]`` configuration section into
an SDK ``TracerProvider`` with an OTLP exporter so FastMCP's spans leave the
process.

Tracing is opt-in. When ``TelemetryConfig.enabled`` is false,
``configure_tracing`` returns immediately without importing the SDK and
without touching FastMCP's settings.

When ``TelemetryConfig.redact_exceptions`` is true the exporter is wrapped so
exception messages, stack traces and span status text never leave the process.

Precedence: a value set in ``TelemetryConfig`` wins; an unset value defers to
the standard ``OTEL_*`` environment variable (endpoint, headers, protocol,
service name, sampler argument, resource attributes), then to a built-in
default.

Public API:
    configure_tracing: Install the tracer provider and OTLP exporter.
    shutdown_tracing: Flush pending spans and shut the provider down.
"""

from __future__ import annotations

import os

from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

import fastmcp

from ..config.models import TelemetryConfig
from ..core import logging
from ..core.exceptions import ConfigurationException

__all__ = ("configure_tracing", "shutdown_tracing")

_DEFAULT_SERVICE_NAME = "itential-mcp"
_DEFAULT_PROTOCOL = "http/protobuf"
_TRACES_PATH = "/v1/traces"

# The provider installed by configure_tracing(), kept so repeated calls are
# no-ops and shutdown_tracing() can flush it.
_provider: Any | None = None

# Seconds allowed for the final flush; set by configure_tracing().
_shutdown_timeout: float = 5.0


def _parse_pairs(value: str | None, *, name: str) -> dict[str, str]:
    """Parse a comma separated ``key=value`` list into a dictionary.

    Values are percent-decoded, matching the OpenTelemetry specification for
    ``OTEL_EXPORTER_OTLP_HEADERS`` and ``OTEL_RESOURCE_ATTRIBUTES``. Offending
    entries are never echoed because ``name`` may carry secrets.

    Args:
        value: The raw string, or None.
        name: Human readable setting name used in error messages.

    Returns:
        Dictionary of parsed pairs; empty if ``value`` is None or blank.

    Raises:
        ConfigurationException: If an entry is not in ``key=value`` form.
    """
    result: dict[str, str] = {}
    if not value:
        return result

    for index, item in enumerate(value.split(","), start=1):
        if not item.strip():
            continue
        key, sep, val = item.partition("=")
        if not sep or not key.strip():
            raise ConfigurationException(
                f"Invalid telemetry {name}: entry {index} must be in key=value form"
            )
        result[key.strip()] = unquote(val.strip())
    return result


def _resolve_protocol(cfg: TelemetryConfig) -> str:
    """Resolve the OTLP protocol: config, then OTEL_* env, then default.

    Args:
        cfg: The telemetry configuration.

    Returns:
        Either ``http/protobuf`` or ``grpc``.

    Raises:
        ConfigurationException: If the resolved protocol is unsupported.
    """
    protocol = (
        cfg.protocol
        or os.getenv("OTEL_EXPORTER_OTLP_TRACES_PROTOCOL")
        or os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL")
        or _DEFAULT_PROTOCOL
    )
    if protocol not in ("http/protobuf", "grpc"):
        raise ConfigurationException(
            f"Unsupported OTLP protocol '{protocol}'. Use 'http/protobuf' or 'grpc'."
        )
    return protocol


def _resolve_ratio(cfg: TelemetryConfig) -> float:
    """Resolve the sampling ratio: config, then OTEL_TRACES_SAMPLER_ARG, then 1.0.

    Args:
        cfg: The telemetry configuration.

    Returns:
        A ratio between 0.0 and 1.0.

    Raises:
        ConfigurationException: If the environment value is not a number
            between 0 and 1.
    """
    if cfg.sampling_ratio is not None:
        return cfg.sampling_ratio

    raw = os.getenv("OTEL_TRACES_SAMPLER_ARG")
    if not raw:
        return 1.0

    try:
        ratio = float(raw)
    except ValueError as exc:
        raise ConfigurationException(
            "OTEL_TRACES_SAMPLER_ARG must be a number between 0 and 1"
        ) from exc

    if not 0.0 <= ratio <= 1.0:
        raise ConfigurationException(
            "OTEL_TRACES_SAMPLER_ARG must be a number between 0 and 1"
        )
    return ratio


def _build_resource_attributes(cfg: TelemetryConfig) -> dict[str, str]:
    """Build the explicit resource attributes passed to the SDK.

    ``Resource.create`` already merges ``OTEL_RESOURCE_ATTRIBUTES`` and
    ``OTEL_SERVICE_NAME``; explicit values override them. A default
    ``service.name`` is added only when nothing else supplies one.

    Args:
        cfg: The telemetry configuration.

    Returns:
        Attributes to pass to ``Resource.create``.

    Raises:
        ConfigurationException: If ``resource_attributes`` is malformed.
    """
    attrs = _parse_pairs(cfg.resource_attributes, name="resource_attributes")

    if "service.name" not in attrs:
        env_attrs = os.getenv("OTEL_RESOURCE_ATTRIBUTES") or ""
        env_has_name = any(
            part.partition("=")[0].strip() == "service.name"
            for part in env_attrs.split(",")
        )
        if not os.getenv("OTEL_SERVICE_NAME") and not env_has_name:
            attrs["service.name"] = _DEFAULT_SERVICE_NAME

    if cfg.service_name:
        attrs["service.name"] = cfg.service_name
    return attrs


def _http_endpoint(endpoint: str) -> str:
    """Return the OTLP/HTTP traces URL for a collector endpoint.

    Mirrors ``OTEL_EXPORTER_OTLP_ENDPOINT`` semantics: a base endpoint gets
    ``/v1/traces`` appended; a URL already ending in it is used as is.

    Args:
        endpoint: Base collector URL, e.g. ``http://localhost:4318``.

    Returns:
        The full traces URL.
    """
    parts = urlsplit(endpoint)
    path = parts.path.rstrip("/")
    if path.endswith(_TRACES_PATH):
        return endpoint
    return urlunsplit(parts._replace(path=path + _TRACES_PATH))


def _build_exporter(cfg: TelemetryConfig, protocol: str) -> Any:
    """Construct the OTLP span exporter for the resolved protocol.

    Fields unset in ``cfg`` are passed as None so the exporter applies its own
    handling of the standard ``OTEL_EXPORTER_OTLP_*`` variables.

    Args:
        cfg: The telemetry configuration.
        protocol: ``http/protobuf`` or ``grpc``.

    Returns:
        A configured ``OTLPSpanExporter`` instance.

    Raises:
        ConfigurationException: If the exporter package for the protocol is
            not installed, the certificate cannot be read, or headers are
            malformed.
    """
    headers = _parse_pairs(cfg.headers, name="headers") or None

    # Bound each export request by shutdown_timeout so the final flush cannot
    # run for the SDK's 10 second default; an explicit OTEL timeout variable
    # still wins.
    timeout = (
        None
        if os.getenv("OTEL_EXPORTER_OTLP_TRACES_TIMEOUT")
        or os.getenv("OTEL_EXPORTER_OTLP_TIMEOUT")
        else cfg.shutdown_timeout
    )

    if protocol == "grpc":
        try:
            import grpc
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
                OTLPSpanExporter,
            )
        except ImportError as exc:
            raise ConfigurationException(
                "Telemetry protocol 'grpc' requires the gRPC exporter. "
                "Install it with: pip install 'itential-mcp[otel-grpc]'"
            ) from exc

        credentials = None
        if cfg.certificate_file:
            try:
                credentials = grpc.ssl_channel_credentials(
                    root_certificates=Path(cfg.certificate_file).read_bytes()
                )
            except OSError as exc:
                raise ConfigurationException(
                    f"Unable to read telemetry certificate_file: {exc.strerror}"
                ) from exc

        return OTLPSpanExporter(
            endpoint=cfg.endpoint or None,
            insecure=True if cfg.insecure else None,
            credentials=credentials,
            headers=headers,
            timeout=timeout,
        )

    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
    except ImportError as exc:
        raise ConfigurationException(
            "Telemetry is enabled but the OTLP exporter is not installed. "
            "Install it with: pip install 'itential-mcp[otel]'"
        ) from exc

    return OTLPSpanExporter(
        endpoint=_http_endpoint(cfg.endpoint) if cfg.endpoint else None,
        certificate_file=cfg.certificate_file or None,
        headers=headers,
        timeout=timeout,
    )


def configure_tracing(cfg: TelemetryConfig) -> None:
    """Install an OpenTelemetry tracer provider so FastMCP spans are exported.

    A no-op when ``cfg.enabled`` is false (the SDK is not imported and FastMCP
    settings are untouched) and when tracing is already configured. Must run
    before the ``FastMCP`` instance is constructed. Export happens on the
    ``BatchSpanProcessor`` background thread, so an unreachable collector
    cannot block or fail a tool call.

    Args:
        cfg: The telemetry configuration section.

    Returns:
        None.

    Raises:
        ConfigurationException: If telemetry is enabled but the SDK or
            exporter extra is missing, or a setting is invalid.
    """
    global _provider, _shutdown_timeout

    if not cfg.enabled:
        return

    if _provider is not None:
        return

    fastmcp.settings.telemetry_mode = cfg.mode

    if cfg.mode == "off":
        logging.info("Telemetry enabled with mode 'off'; no spans will be created")
        return

    try:
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
    except ImportError as exc:
        raise ConfigurationException(
            "Telemetry is enabled but the OpenTelemetry SDK is not installed. "
            "Install it with: pip install 'itential-mcp[otel]'"
        ) from exc

    protocol = _resolve_protocol(cfg)
    ratio = _resolve_ratio(cfg)
    resource = Resource.create(_build_resource_attributes(cfg))
    exporter = _build_exporter(cfg, protocol)
    if cfg.redact_exceptions:
        from ._redaction import RedactingSpanExporter

        exporter = RedactingSpanExporter(exporter)

    provider = TracerProvider(
        resource=resource,
        sampler=ParentBased(TraceIdRatioBased(ratio)),
    )
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _provider = provider
    _shutdown_timeout = cfg.shutdown_timeout

    # Endpoint and headers are deliberately not logged: headers are secret.
    logging.info(
        f"OpenTelemetry tracing enabled (protocol={protocol}, "
        f"mode={cfg.mode}, sampling_ratio={ratio})"
    )


def shutdown_tracing() -> None:
    """Flush pending spans and shut the tracer provider down.

    Safe to call when tracing was never configured. The flush is bounded by
    ``shutdown_timeout``. Failures are logged at debug level (without headers
    or endpoint) and never raised, so teardown cannot be broken by an
    unreachable collector.

    Returns:
        None.

    Raises:
        None.
    """
    global _provider

    provider, _provider = _provider, None
    if provider is None:
        return

    try:
        provider.force_flush(timeout_millis=int(_shutdown_timeout * 1000))
        provider.shutdown()
    except Exception as exc:  # exporter errors must not break server teardown
        logging.debug(f"OpenTelemetry shutdown failed: {type(exc).__name__}")
