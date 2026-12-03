# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests: tool failures must surface as isError tool results.

MCP 2026-07-28 requires tool-execution errors to be returned as a
``CallToolResult`` with ``isError=true`` so the model can read and react to the
message, not as a JSON-RPC ``-32603`` internal error.
"""

from __future__ import annotations

import pytest
from fastmcp import Client

from itential_mcp.config import Config
from itential_mcp.core import exceptions
from itential_mcp.server import server as server_module


async def _built_server() -> server_module.Server:
    srv = server_module.Server(Config())
    await srv.__init_server__()

    @srv.mcp.tool()
    async def raise_server_error() -> str:
        raise exceptions.ServerException("platform exploded")

    @srv.mcp.tool()
    async def raise_not_found() -> str:
        raise exceptions.NotFoundError("workflow 'x' not found")

    return srv


class TestToolErrorsAreToolResults:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("tool", "message"),
        [
            ("raise_server_error", "platform exploded"),
            ("raise_not_found", "workflow 'x' not found"),
        ],
    )
    async def test_exception_becomes_is_error_result(self, tool, message):
        srv = await _built_server()
        async with Client(srv.mcp) as client:
            result = await client.call_tool(tool, {}, raise_on_error=False)

        assert result.is_error is True
        text = result.content[0].text
        assert text.startswith("Error calling tool")
        assert message in text
        assert "Internal error" not in text

    @pytest.mark.asyncio
    async def test_error_handling_middleware_not_installed(self):
        srv = await _built_server()
        names = [type(m).__name__ for m in srv.mcp.middleware]
        assert "ErrorHandlingMiddleware" not in names
