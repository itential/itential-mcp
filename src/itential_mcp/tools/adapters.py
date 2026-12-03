# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from typing import Annotated

from pydantic import Field

from fastmcp import Context

from itential_mcp.core import logging

from mcp.types import InputRequiredResult

from itential_mcp.models import adapters as models
from itential_mcp.utilities.elicitation import Elicitable, require_confirmation
from itential_mcp.utilities.tool import annotate


__tags__ = ("adapters",)


@annotate(read_only=True, idempotent=True, open_world=False, title="Get Adapters")
async def get_adapters(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
) -> models.GetAdaptersResponse:
    """
    Get all adapters configured on the Itential Platform instance.

    Args:
        ctx (Context): The FastMCP Context object

    Returns:
        GetAdaptersResponse: Response object that provides the list of
            configured adapters from the server
    """
    logging.debug("inside get_adapters(...)")

    client = ctx.request_context.lifespan_context.get("client")

    data = await client.health.get_adapters_health()

    elements = list()

    for ele in data["results"]:
        elements.append(
            models.GetAdaptersElement(
                name=ele["id"],
                package=ele.get("package_id"),
                version=ele["version"],
                description=ele.get("description"),
                state=ele["state"],
            )
        )

    return models.GetAdaptersResponse(elements)


@annotate(
    read_only=False,
    destructive=True,
    open_world=True,
    title="Start Adapter",
)
async def start_adapter(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    name: Annotated[str, Field(description="The name of the adapter to start")],
    timeout: Annotated[
        int, Field(description="Timeout waiting for adapter to start", default=10)
    ],
) -> models.StartAdapterResponse:
    """
    Start an adapter on Itential Platform.

    Behavior based on current adapter state:
    - RUNNING: No action taken (already started)
    - STOPPED: Attempts to start and waits for RUNNING state
    - DEAD/DELETED: Raises InvalidStateError (cannot start)

    Args:
        ctx (Context): The FastMCP Context object
        name (str): Case-sensitive adapter name. Use `get_adapters` to see available adapters.
        timeout (int): Seconds to wait for adapter to reach RUNNING state

    Returns:
        StartAdapterResponse: Response object that indicates the status of
            the start adapter operation

    Raises:
        TimeoutExceededError: If adapter doesn't reach RUNNING state within timeout
        InvalidStateError: If adapter is in DEAD or DELETED state

    Notes:
        - Adapter name is case-sensitive
        - Function polls adapter state every second until timeout
    """
    logging.debug("inside start_adapter(...)")
    client = ctx.request_context.lifespan_context.get("client")
    data = await client.adapters.start_adapter(name=name, timeout=timeout)
    return models.StartAdapterResponse(name=data["id"], state=data["state"])


_STOP_ADAPTER_CONFIRM_MESSAGE = "Confirm to stop adapter '{name}'?"
_STOP_ADAPTER_REFUSAL_CONTEXT = "stop adapter"


@annotate(
    read_only=False,
    destructive=True,
    open_world=True,
    title="Stop Adapter",
)
async def stop_adapter(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    name: Annotated[str, Field(description="The name of the adapter to stop")],
    timeout: Annotated[
        int, Field(description="Timeout waiting for adapter to stop", default=10)
    ],
) -> Elicitable[models.StopAdapterResponse]:
    """
    Stop an adapter on Itential Platform.

    Behavior based on current adapter state:
    - RUNNING: Attempts to stop and waits for STOPPED state
    - STOPPED: No action taken (already stopped)
    - DEAD/DELETED: Raises InvalidStateError (cannot stop)

    Args:
        ctx (Context): The FastMCP Context object
        name (str): Case-sensitive adapter name. Use `get_adapters` to see available adapters.
        timeout (int): Seconds to wait for adapter to reach STOPPED state

    Returns:
        StopAdapterResponse | InputRequiredResult: Response object that
            indicates the status of the stop adapter operation

    Raises:
        AuthorizationException: If the operator declines the confirmation, or
            the connected client cannot be asked for it
        TimeoutExceededError: If adapter doesn't reach STOPPED state within timeout
        InvalidStateError: If adapter is in DEAD or DELETED state

    Notes:
        - Adapter name is case-sensitive
        - Function polls adapter state every second until timeout
    """
    logging.debug("inside stop_adapter(...)")

    outcome = await require_confirmation(
        ctx,
        message=_STOP_ADAPTER_CONFIRM_MESSAGE.format(name=name),
        refusal_context=_STOP_ADAPTER_REFUSAL_CONTEXT,
    )

    if isinstance(outcome, InputRequiredResult):
        return outcome

    client = ctx.request_context.lifespan_context.get("client")
    data = await client.adapters.stop_adapter(name=name, timeout=timeout)
    return models.StopAdapterResponse(name=data["id"], state=data["state"])


_RESTART_ADAPTER_CONFIRM_MESSAGE = "Confirm to restart adapter '{name}'?"
_RESTART_ADAPTER_REFUSAL_CONTEXT = "restart adapter"


@annotate(
    read_only=False,
    destructive=True,
    open_world=True,
    title="Restart Adapter",
)
async def restart_adapter(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    name: Annotated[str, Field(description="The name of the adapter to restart")],
    timeout: Annotated[
        int, Field(description="Timeout waiting for adapter to restart", default=10)
    ],
) -> Elicitable[models.RestartAdapterResponse]:
    """
    Restart an adapter on Itential Platform.

    Behavior based on current adapter state:
    - RUNNING: Attempts to restart and waits for RUNNING state
    - STOPPED/DEAD/DELETED: Raises InvalidStateError (cannot restart)

    Args:
        ctx (Context): The FastMCP Context object
        name (str): Case-sensitive adapter name. Use `get_adapters` to see available adapters.
        timeout (int): Seconds to wait for adapter to return to RUNNING state

    Returns:
        RestartAdapterResponse | InputRequiredResult: Response object that
            indicates the status of the restart adapter operation

    Raises:
        AuthorizationException: If the operator declines the confirmation, or
            the connected client cannot be asked for it
        TimeoutExceededError: If adapter doesn't return to RUNNING state within timeout
        InvalidStateError: If adapter is not in RUNNING state initially

    Notes:
        - Adapter name is case-sensitive
        - Only RUNNING adapters can be restarted
        - For STOPPED adapters, use `start_adapter` instead
        - Function polls adapter state every second until timeout
    """
    logging.debug("inside restart_adapter(...)")

    outcome = await require_confirmation(
        ctx,
        message=_RESTART_ADAPTER_CONFIRM_MESSAGE.format(name=name),
        refusal_context=_RESTART_ADAPTER_REFUSAL_CONTEXT,
    )

    if isinstance(outcome, InputRequiredResult):
        return outcome

    client = ctx.request_context.lifespan_context.get("client")
    data = await client.adapters.restart_adapter(name=name, timeout=timeout)
    return models.RestartAdapterResponse(name=data["id"], state=data["state"])
