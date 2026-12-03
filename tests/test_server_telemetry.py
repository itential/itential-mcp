# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Server wiring and end-to-end tests for OpenTelemetry tracing."""

from unittest.mock import MagicMock, patch

import fastmcp
import pytest
from fastmcp import Client, FastMCP
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from itential_mcp import telemetry
from itential_mcp.config import Config, TelemetryConfig
from itential_mcp.server import server as server_module

pytestmark = pytest.mark.usefixtures("otel_isolation")


def _server(telemetry_cfg: TelemetryConfig) -> server_module.Server:
    return server_module.Server(Config(telemetry=telemetry_cfg))


class TestServerWiring:
    @pytest.mark.asyncio
    async def test_configure_tracing_runs_before_fastmcp_construction(self):
        calls = MagicMock()
        cfg = TelemetryConfig(enabled=True)
        srv = _server(cfg)

        with (
            patch.object(server_module, "configure_tracing", calls.configure_tracing),
            patch.object(server_module, "FastMCP", calls.FastMCP),
        ):
            await srv.__init_server__()

        names = [
            c[0] for c in calls.mock_calls if c[0] in ("configure_tracing", "FastMCP")
        ]
        assert names == ["configure_tracing", "FastMCP"]
        calls.configure_tracing.assert_called_once_with(srv.config.telemetry)

    @pytest.mark.asyncio
    async def test_telemetry_mode_set_before_fastmcp_when_enabled(self):
        seen = {}

        def fake_fastmcp(*args, **kwargs):
            seen["mode"] = fastmcp.settings.telemetry_mode
            return MagicMock()

        srv = _server(TelemetryConfig(enabled=True, mode="propagation_only"))
        with (
            patch.object(
                telemetry, "_build_exporter", return_value=InMemorySpanExporter()
            ),
            patch.object(server_module, "FastMCP", fake_fastmcp),
        ):
            await srv.__init_server__()

        assert seen["mode"] == "propagation_only"

    @pytest.mark.asyncio
    async def test_disabled_leaves_fastmcp_untouched(self):
        fastmcp.settings.telemetry_mode = "native"
        srv = _server(TelemetryConfig(enabled=False, mode="off"))
        with patch.object(server_module, "FastMCP", MagicMock()):
            await srv.__init_server__()

        assert fastmcp.settings.telemetry_mode == "native"
        assert telemetry._provider is None

    @pytest.mark.asyncio
    async def test_flush_on_teardown(self):
        srv = _server(TelemetryConfig())
        with patch.object(server_module, "shutdown_tracing") as shutdown:
            await srv.__aexit__(None, None, None)
        shutdown.assert_called_once_with()

    @pytest.mark.asyncio
    async def test_teardown_bounded_when_flush_hangs(self):
        import threading
        import time

        release = threading.Event()
        srv = _server(TelemetryConfig(shutdown_timeout=0.2))
        try:
            with patch.object(
                server_module, "shutdown_tracing", lambda: release.wait(10)
            ):
                start = time.monotonic()
                await srv.__aexit__(None, None, None)
                elapsed = time.monotonic() - start
        finally:
            release.set()

        assert elapsed < 2.0

    @pytest.mark.asyncio
    async def test_teardown_shuts_down_provider(self):
        provider = MagicMock()
        telemetry._provider = provider
        await _server(TelemetryConfig()).__aexit__(None, None, None)
        provider.shutdown.assert_called_once_with()


class TestEndToEnd:
    @pytest.mark.asyncio
    async def test_tool_call_emits_span_without_argument_values(self):
        """FastMCP's native span is exported; we add no attributes of our own.

        The assertion on argument values is the privacy contract documented in
        docs/observability.md: tool arguments and results never reach spans.
        """
        exporter = InMemorySpanExporter()
        secret_arg = "ARG-VALUE-7f3a9c"
        secret_result = "RESULT-VALUE-2b81d4"

        with patch.object(telemetry, "_build_exporter", return_value=exporter):
            telemetry.configure_tracing(TelemetryConfig(enabled=True))

        mcp = FastMCP("otel-e2e")

        @mcp.tool
        def echo(text: str) -> str:
            """Echo text."""
            return f"{secret_result}:{text}"

        async with Client(mcp) as client:
            result = await client.call_tool("echo", {"text": secret_arg})
        assert secret_result in str(result)

        telemetry.shutdown_tracing()  # flushes the batch processor

        spans = exporter.get_finished_spans()
        tool_spans = [
            s for s in spans if s.attributes.get("gen_ai.tool.name") == "echo"
        ]
        assert tool_spans, [s.name for s in spans]
        assert any(s.kind.name == "SERVER" for s in tool_spans)

        for span in spans:
            blob = repr(dict(span.attributes)) + repr(
                [dict(e.attributes or {}) for e in span.events]
            )
            assert secret_arg not in blob
            assert secret_result not in blob
            assert secret_arg not in span.name
            # Every attribute is FastMCP/MCP-native; none is added by us.
            for key in span.attributes:
                assert key.startswith(
                    ("mcp.", "fastmcp.", "gen_ai.", "enduser.", "error.", "jsonrpc.")
                ), key
