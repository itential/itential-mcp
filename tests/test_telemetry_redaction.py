# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for exception redaction in exported OpenTelemetry spans."""

from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("opentelemetry.sdk")

from fastmcp import Client, FastMCP  # noqa: E402
from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: E402
    InMemorySpanExporter,
)
from opentelemetry.trace import Status, StatusCode  # noqa: E402

from itential_mcp import telemetry  # noqa: E402
from itential_mcp.config import TelemetryConfig  # noqa: E402
from itential_mcp.telemetry._redaction import RedactingSpanExporter  # noqa: E402

SECRET = "https://platform.internal/jobs/JOB-123 body=oops"


def _provider(inner):
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(RedactingSpanExporter(inner)))
    return provider


class TestRedactingSpanExporter:
    def test_strips_message_stacktrace_and_status_description(self):
        inner = InMemorySpanExporter()
        tracer = _provider(inner).get_tracer("t")
        with tracer.start_as_current_span(
            "s", record_exception=False, set_status_on_exception=False
        ) as span:
            span.set_attribute("error.type", "tool_error")
            span.record_exception(RuntimeError(SECRET))
            span.add_event("other", {"exception.message": "kept"})
            span.set_status(Status(StatusCode.ERROR, SECRET))

        (out,) = inner.get_finished_spans()
        exc = [e for e in out.events if e.name == "exception"][0]
        assert exc.attributes["exception.type"] == "RuntimeError"
        assert "exception.message" not in exc.attributes
        assert "exception.stacktrace" not in exc.attributes
        assert "exception.escaped" in exc.attributes
        assert out.status.status_code is StatusCode.ERROR
        assert out.status.description is None
        assert out.attributes["error.type"] == "tool_error"
        other = [e for e in out.events if e.name == "other"][0]
        assert other.attributes["exception.message"] == "kept"
        assert SECRET not in repr(out.events) + repr(out.status)

    def test_ok_span_unchanged(self):
        inner = InMemorySpanExporter()
        tracer = _provider(inner).get_tracer("t")
        with tracer.start_as_current_span("ok") as span:
            span.set_attribute("a", "b")
        (out,) = inner.get_finished_spans()
        assert out.name == "ok"
        assert out.attributes["a"] == "b"
        assert out.status.status_code is StatusCode.UNSET

    def test_delegates_shutdown_and_flush(self):
        inner = MagicMock()
        inner.force_flush.return_value = True
        wrapper = RedactingSpanExporter(inner)
        assert wrapper.force_flush(10) is True
        inner.force_flush.assert_called_once_with(10)
        wrapper.shutdown()
        inner.shutdown.assert_called_once_with()


@pytest.mark.usefixtures("otel_isolation")
class TestWiring:
    def test_configure_tracing_wraps_exporter_when_enabled(self):
        inner = InMemorySpanExporter()
        with (
            patch.object(telemetry, "_build_exporter", return_value=inner),
            patch("opentelemetry.sdk.trace.export.BatchSpanProcessor") as processor,
        ):
            telemetry.configure_tracing(
                TelemetryConfig(enabled=True, redact_exceptions=True)
            )
        wrapped = processor.call_args.args[0]
        assert isinstance(wrapped, RedactingSpanExporter)
        assert wrapped._exporter is inner

    def test_configure_tracing_does_not_wrap_by_default(self):
        inner = InMemorySpanExporter()
        with (
            patch.object(telemetry, "_build_exporter", return_value=inner),
            patch("opentelemetry.sdk.trace.export.BatchSpanProcessor") as processor,
        ):
            telemetry.configure_tracing(TelemetryConfig(enabled=True))
        assert processor.call_args.args[0] is inner

    @pytest.mark.asyncio
    @pytest.mark.parametrize("redact", [True, False])
    async def test_failing_tool_end_to_end(self, redact):
        exporter = InMemorySpanExporter()
        with patch.object(telemetry, "_build_exporter", return_value=exporter):
            telemetry.configure_tracing(
                TelemetryConfig(enabled=True, redact_exceptions=redact)
            )

        mcp = FastMCP("otel-redact")

        @mcp.tool
        def boom() -> str:
            """Fail."""
            raise RuntimeError(SECRET)

        async with Client(mcp) as client:
            await client.call_tool("boom", {}, raise_on_error=False)
        telemetry.shutdown_tracing()

        spans = [
            s
            for s in exporter.get_finished_spans()
            if s.attributes.get("gen_ai.tool.name") == "boom"
        ]
        assert spans
        events = [e for s in spans for e in s.events if e.name == "exception"]
        assert events
        for span in spans:
            assert span.status.status_code is StatusCode.ERROR
        blob = repr([dict(e.attributes) for e in events]) + repr(
            [s.status.description for s in spans]
        )
        if redact:
            assert "JOB-123" not in blob
            for e in events:
                assert e.attributes["exception.type"]
                assert "exception.message" not in e.attributes
                assert "exception.stacktrace" not in e.attributes
            assert all(not s.status.description for s in spans)
        else:
            assert "JOB-123" in blob
