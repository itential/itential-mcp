# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Confirmation behavior of the tools that adopt ``require_confirmation``.

Covers restart_adapter, stop_adapter, restart_application, stop_application
and delete_inventory: default-off (no prompt), enabled and accepted,
enabled and declined (no side effect), enabled with a client that cannot be
asked (no side effect), and the published output schema staying object-rooted.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastmcp import Context, FastMCP
from fastmcp.server.elicitation import AcceptedElicitation, DeclinedElicitation
from mcp.types import (
    ClientCapabilities,
    ElicitationCapability,
    FormElicitationCapability,
    InputRequiredResult,
)

from itential_mcp.core.exceptions import AuthorizationException
from itential_mcp.models import adapters as adapter_models
from itential_mcp.models import applications as app_models
from itential_mcp.models import inventory_manager as inventory_models
from itential_mcp.tools import adapters, applications, inventory_manager

_STATE = {"id": "target", "state": "RUNNING"}
_DELETED = {"status": "OK", "message": "deleted"}

# (tool, kwargs, service attribute, service method, service return, model)
CASES = [
    (
        adapters.restart_adapter,
        {"name": "target", "timeout": 10},
        "adapters",
        "restart_adapter",
        _STATE,
        adapter_models.RestartAdapterResponse,
    ),
    (
        adapters.stop_adapter,
        {"name": "target", "timeout": 10},
        "adapters",
        "stop_adapter",
        _STATE,
        adapter_models.StopAdapterResponse,
    ),
    (
        applications.restart_application,
        {"name": "target", "timeout": 10},
        "applications",
        "restart_application",
        _STATE,
        app_models.RestartApplicationResponse,
    ),
    (
        applications.stop_application,
        {"name": "target", "timeout": 10},
        "applications",
        "stop_application",
        _STATE,
        app_models.StopApplicationResponse,
    ),
    (
        inventory_manager.delete_inventory,
        {"name": "target"},
        "inventory_manager",
        "delete_inventory",
        _DELETED,
        inventory_models.DeleteInventoryResponse,
    ),
]
IDS = [case[0].__name__ for case in CASES]


def _build(
    service_attr: str, method: str, value: dict, *, enabled: bool, modern: bool = False
):
    ctx = AsyncMock(spec=Context)
    ctx.request_context.protocol_version = "2026-07-28" if modern else "2025-11-25"
    ctx.input_responses = None
    ctx.request_state = None
    ctx.session = MagicMock()
    ctx.session.client_capabilities = ClientCapabilities(
        elicitation=ElicitationCapability(form=FormElicitationCapability())
    )
    ctx.session.check_client_capability = MagicMock(return_value=True)
    ctx.elicit = AsyncMock()

    service = MagicMock()
    mocked = AsyncMock(return_value=value)
    setattr(service, method, mocked)
    client = MagicMock()
    setattr(client, service_attr, service)
    ctx.request_context.lifespan_context.get.return_value = client

    cfg = MagicMock()
    cfg.server.enable_elicitation = enabled
    return ctx, mocked, cfg


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=IDS)
async def test_default_off_proceeds_without_prompt(case):
    tool, kwargs, attr, method, value, model = case
    ctx, mocked, cfg = _build(attr, method, value, enabled=False)

    with patch("itential_mcp.config.get", return_value=cfg):
        result = await tool(ctx, **kwargs)

    assert isinstance(result, model)
    mocked.assert_awaited_once()
    ctx.elicit.assert_not_called()
    ctx.session.check_client_capability.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=IDS)
async def test_enabled_accepted_proceeds(case):
    tool, kwargs, attr, method, value, model = case
    ctx, mocked, cfg = _build(attr, method, value, enabled=True)
    ctx.elicit.return_value = AcceptedElicitation(data=True)

    with patch("itential_mcp.config.get", return_value=cfg):
        result = await tool(ctx, **kwargs)

    assert isinstance(result, model)
    mocked.assert_awaited_once()
    ctx.elicit.assert_called_once()
    assert "target" in ctx.elicit.call_args.kwargs.get(
        "message", ctx.elicit.call_args.args[0] if ctx.elicit.call_args.args else ""
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=IDS)
async def test_enabled_declined_refuses_without_side_effect(case):
    tool, kwargs, attr, method, value, _ = case
    ctx, mocked, cfg = _build(attr, method, value, enabled=True)
    ctx.elicit.return_value = DeclinedElicitation()

    with patch("itential_mcp.config.get", return_value=cfg):
        with pytest.raises(AuthorizationException) as exc:
            await tool(ctx, **kwargs)

    mocked.assert_not_called()
    assert "target" not in str(exc.value)
    assert "enable_elicitation" not in str(exc.value).lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=IDS)
async def test_enabled_without_capability_refuses_without_side_effect(case):
    tool, kwargs, attr, method, value, _ = case
    ctx, mocked, cfg = _build(attr, method, value, enabled=True)
    ctx.session.check_client_capability.return_value = False

    with patch("itential_mcp.config.get", return_value=cfg):
        with pytest.raises(AuthorizationException) as exc:
            await tool(ctx, **kwargs)

    mocked.assert_not_called()
    ctx.elicit.assert_not_called()
    assert "target" not in str(exc.value)
    assert "enable_elicitation" not in str(exc.value).lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=IDS)
async def test_output_schema_object_rooted_and_description_clean(case):
    """The InputRequiredResult arm must not leak into the published schema."""
    tool_fn = case[0]
    mcp = FastMCP("t")
    mcp.tool(tool_fn)
    tools = await mcp.list_tools()
    tool = next(t for t in tools if t.name == tool_fn.__name__)

    assert tool.output_schema is not None
    assert tool.output_schema["type"] == "object"
    assert "InputRequiredResult" not in str(tool.output_schema)
    desc = (tool.description or "").lower()
    assert "enable_elicitation" not in desc


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=IDS)
async def test_modern_era_first_round_returns_input_required(case):
    tool, kwargs, attr, method, value, _ = case
    ctx, mocked, cfg = _build(attr, method, value, enabled=True, modern=True)

    with patch("itential_mcp.config.get", return_value=cfg):
        result = await tool(ctx, **kwargs)

    assert isinstance(result, InputRequiredResult)
    assert "confirm" in result.input_requests
    assert "target" in result.input_requests["confirm"].params.message
    mocked.assert_not_called()
    ctx.elicit.assert_not_called()
