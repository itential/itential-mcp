# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import logging
import warnings
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest

from fastmcp import Client, Context, FastMCP

from itential_mcp.models.devices import GetDeviceConfigurationResponse
from itential_mcp.tools import devices

CONFIG = "hostname r1\ninterface Gi0/1\n ip address 10.0.0.1 255.255.255.0\n"


def _make_ctx(service_result=None, side_effect=None):
    """Build a mock Context whose client's configuration_manager is mocked."""
    ctx = AsyncMock(spec=Context)
    client = MagicMock()
    client.configuration_manager.get_device_configuration = AsyncMock(
        return_value=service_result, side_effect=side_effect
    )
    ctx.request_context.lifespan_context = {"client": client}
    return ctx, client


class TestGetDeviceConfiguration:
    """Tests for the get_device_configuration tool function."""

    @pytest.mark.asyncio
    async def test_returns_response_model(self):
        ctx, client = _make_ctx(CONFIG)

        result = await devices.get_device_configuration(ctx, name="r1")

        assert isinstance(result, GetDeviceConfigurationResponse)
        assert result.root == CONFIG
        client.configuration_manager.get_device_configuration.assert_awaited_once_with(
            "r1"
        )

    @pytest.mark.asyncio
    async def test_empty_configuration(self):
        ctx, _ = _make_ctx("")

        result = await devices.get_device_configuration(ctx, name="r1")

        assert isinstance(result, GetDeviceConfigurationResponse)
        assert result.root == ""

    @pytest.mark.asyncio
    async def test_service_error_propagates(self):
        ctx, _ = _make_ctx(side_effect=ValueError("device not found"))

        with pytest.raises(ValueError, match="device not found"):
            await devices.get_device_configuration(ctx, name="missing")


class TestGetDeviceConfigurationThroughFastMCP:
    """Call the tool through a real FastMCP server and client."""

    @pytest.mark.asyncio
    async def test_no_serializer_warning_and_content(self, caplog):
        _, client = _make_ctx(CONFIG)

        @asynccontextmanager
        async def lifespan(_server):
            yield {"client": client}

        mcp = FastMCP("t", lifespan=lifespan)
        mcp.tool(devices.get_device_configuration)

        with caplog.at_level(logging.DEBUG):
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                async with Client(mcp) as c:
                    result = await c.call_tool(
                        "get_device_configuration", {"name": "r1"}
                    )

        messages = [str(w.message) for w in caught] + [
            r.getMessage() for r in caplog.records
        ]
        assert not [m for m in messages if "serializ" in m.lower()], messages
        assert result.content[0].text == CONFIG
        assert result.structured_content == {"result": CONFIG}
