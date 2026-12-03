# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

import json

from typing import Annotated

from pydantic import Field

from fastmcp import Context

from itential_mcp.core import logging

from itential_mcp.core import exceptions
from itential_mcp.utilities import json as jsonutils
from itential_mcp.utilities.tool import annotate
from itential_mcp.models import lifecycle_manager as models


__tags__ = ("lifecycle_manager",)


@annotate(read_only=True, idempotent=True, open_world=False, title="Get Resources")
async def get_resources(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
) -> models.GetResourcesResponse:
    """
    Get all Lifecycle Manager resource models from Itential Platform.

    Lifecycle Manager resources define data models and workflows for managing
    network services and infrastructure components throughout their lifecycle.
    They provide structured templates for creating and managing resource instances.

    Args:
        ctx (Context): The FastMCP Context object

    Returns:
        models.GetResourcesResponse: List of resource model objects with the following fields:
            - name: Resource model name
            - description: Resource model description
    """
    logging.debug("inside get_resources(...)")

    client = ctx.request_context.lifespan_context.get("client")

    res = await client.lifecycle_manager.get_resources()

    results = []

    for ele in res:
        results.append(
            models.GetResourcesElement(
                name=ele["name"],
                description=ele.get("description"),
            )
        )

    return models.GetResourcesResponse(root=results)


@annotate(
    read_only=False,
    destructive=False,
    open_world=False,
    title="Create Resource",
)
async def create_resource(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    name: Annotated[
        str, Field(description="The name of the resource model to describe")
    ],
    schema: Annotated[
        dict, Field(description="JSON Schema representation of this resource")
    ],
    description: Annotated[
        str | None,
        Field(description="Short description of this resource", default=None),
    ],
) -> models.CreateResourceResponse:
    """
    Create a new Lifecycle Manager resource model on Itential Platform.

    Resource models define the structure, validation rules, and lifecycle workflows
    for network services and infrastructure components. They serve as templates
    for creating and managing resource instances.

    Args:
        ctx (Context): The FastMCP Context object
        name (str): Name of the resource model to create
        schema (dict): JSON Schema definition for resource structure and validation.
            Should include type, properties, and required fields without metadata.
        description (str | None): Human-readable description of the resource (optional)

    Returns:
        CreateResourceResponse: Created resource model response

    Raises:
        AlreadyExistsError: If a resource with the given name already exists

    Notes:
        - Schema should contain core definition (type, properties, required) only
        - Metadata fields like $schema, title should be passed as separate parameters
        - Resource models enable structured lifecycle management of network services
    """
    logging.debug("inside create_resource(...)")

    client = ctx.request_context.lifespan_context.get("client")

    try:
        await client.lifecycle_manager.describe_resource(name)
        raise exceptions.AlreadyExistsError(f"resource {name} already exists")
    except exceptions.NotFoundError:
        # Resource doesn't exist, we can create it
        pass

    await client.lifecycle_manager.create_resource(name, schema, description)

    return models.CreateResourceResponse()


@annotate(
    read_only=True,
    idempotent=True,
    open_world=False,
    title="Describe Resource",
)
async def describe_resource(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    name: Annotated[
        str, Field(description="The name of the resource model to describe")
    ],
) -> models.DescribeResourceResponse:
    """
    Get detailed information about a Lifecycle Manager resource model.

    Args:
        ctx (Context): The FastMCP Context object
        name (str): Name of the resource model to retrieve

    Returns:
        models.DescribeResourceResponse: Resource model details with the following fields:
            - name: Resource model name
            - description: Resource description
            - actions: List of lifecycle actions associated with this resource

    Notes:
        - Resource names are case sensitive
        - For each action the following fields will be returned:
            - name: The name of the action
            - type: The type of action (CREATE, UPDATE, DELETE)
            - input_schema: The input schema required to execute the action
    """
    logging.debug("inside describe_resource(...)")

    client = ctx.request_context.lifespan_context.get("client")

    try:
        item = await client.lifecycle_manager.describe_resource(name)
    except exceptions.NotFoundError as exc:
        raise exceptions.NotFoundError(
            f"resource {name} not found on the server"
        ) from exc

    actions = []

    for ele in item["actions"]:
        action_schema = item["schema"]

        if ele["preWorkflowJst"] is not None:
            try:
                jst = await client.transformations.describe_transformation(
                    ele["preWorkflowJst"]
                )
                action_schema = jst["incoming"]
            except exceptions.NotFoundError as exc:
                raise exceptions.NotFoundError(
                    f"The transformation for the {ele['name']} action could "
                    "not be found, please verify it exists and you have "
                    "permissions to access it"
                ) from exc

        elif ele["workflow"] is not None:
            try:
                wf = await client.automation_studio.describe_workflow_with_id(
                    ele["workflow"]
                )
                action_schema = wf["inputSchema"]
            except exceptions.NotFoundError as exc:
                raise exceptions.NotFoundError(
                    f"The workflow for the {ele['name']} action could not be "
                    "found,  please verify it exists and you have "
                    "permissions to access it"
                ) from exc

        actions.append(
            models.Action(
                name=ele["name"], type=ele["type"], input_schema=action_schema
            )
        )

    return models.DescribeResourceResponse(
        name=item["name"], description=item.get("description"), actions=actions
    )


@annotate(read_only=True, idempotent=True, open_world=False, title="Get Instances")
async def get_instances(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    resource_name: Annotated[
        str,
        Field(
            description="The Lifecycle Manager resource name to retrieve instances for"
        ),
    ],
) -> models.GetInstancesResponse:
    """
    Get all instances of a Lifecycle Manager resource from Itential Platform.

    Resource instances represent actual network services or infrastructure
    components created from resource models. They contain the specific data
    and state information for managed resources.

    Args:
        ctx (Context): The FastMCP Context object
        resource_name (str): Name of the resource model to get instances for

    Returns:
        models.GetInstancesResponse: List of resource instance objects with the following fields:
            - name: Instance name
            - description: Instance description
            - instance_data: Data object associated with this instance
            - last_action: Last lifecycle action performed on the instance
    """
    logging.debug("inside get_instances(...)")

    client = ctx.request_context.lifespan_context.get("client")

    data = await client.lifecycle_manager.get_instances(resource_name)

    results = []

    for ele in data:
        results.append(
            models.GetInstancesElement(
                name=ele["name"],
                description=ele.get("description"),
                instance_data=ele["instanceData"],
                last_action=models.LastAction(
                    name=ele["lastAction"]["name"],
                    type=ele["lastAction"]["type"],
                    status=ele["lastAction"]["status"],
                ),
            )
        )

    return models.GetInstancesResponse(root=results)


@annotate(
    read_only=True,
    idempotent=True,
    open_world=False,
    title="Describe Instance",
)
async def describe_instance(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    resource_name: Annotated[
        str, Field(description="The Lifecycle Manager resource name")
    ],
    instance_name: Annotated[
        str | None, Field(description="The instance name", default=None)
    ],
) -> models.DescribeInstanceResponse:
    """
    Get details about an instance of a Lifecycle Manager resource

    Gets the resource instance that is specified in the instance_name
    argument and returns the instance details.  This function will return
    an error if the instance does not exist

    Args:
        ctx (Context): The FastMCP Context object

        resource_name (str): Name of the resource to get the instance for

        instance_name (str): Name of the instance to return

    Returns:
        models.DescribeInstanceResponse: An object that represents the instance with the following fields:
            - description: Short description of the instance
            - instance_data: Data about the instance
            - last_action: The last action performed on the instance

    Raises:
        NotFoundError: If the named instance cannot be found on the server
    """
    logging.debug("inside describe_instance(...)")

    client = ctx.request_context.lifespan_context.get("client")

    data = await client.lifecycle_manager.describe_instance(
        resource_name, instance_name
    )

    return models.DescribeInstanceResponse(
        description=data.get("description"),
        instance_data=data["instanceData"],
        last_action=models.LastAction(
            name=data["lastAction"]["name"],
            type=data["lastAction"]["type"],
            status=data["lastAction"]["status"],
        ),
    )


@annotate(
    read_only=False,
    destructive=True,
    open_world=True,
    title="Run Action",
)
async def run_action(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    resource_name: Annotated[
        str, Field(description="The Lifecycle Manager resource name")
    ],
    action_name: Annotated[str, Field(description="The action to run")],
    instance_name: Annotated[
        str | None, Field(description="The instance name", default=None)
    ],
    instance_description: Annotated[
        str | None, Field(description="The instance description", default=None)
    ],
    input_params: Annotated[
        dict | str | None,
        Field(description="The input parameters for the action", default=None),
    ],
) -> models.RunActionResponse:
    """
    Run an action that is associated with a Lifecycle Manager resource

    Args:
        ctx (Context): The FastMCP Context object

        resource_name (str): The name of the Lifecycle Manager resource model

        instance_name (str): The name of the instance associated with the
            Lifecycle Manager resource

        instance_description (str): A short description of the instance

        action_name (str): The name of the action to trigger on the instance of
            the Lifecycle Mmanager model

        input_params (dict): An optional object to use as the input parameters
            when running the action

    Returns:
        models.RunActionResponse: Action details with the following fields:
            - job_id: Id used to get status updates using describe_job tool
            - start_time: The time the action was started on the server
            - status: The current status of the action
            - message: Status message about the action


    Raises:
        NotFoundError: If a resource, instance or action could not be found on
            the server
        ClientException: If the server rejects the action request
    """
    logging.debug("inside run_action(...)")

    client = ctx.request_context.lifespan_context.get("client")

    # Parse input_params if it's a JSON string
    if isinstance(input_params, str):
        input_params = jsonutils.loads(input_params)

    try:
        json_data = await client.lifecycle_manager.run_action(
            resource_name,
            action_name,
            instance_name,
            instance_description,
            input_params,
        )
    except exceptions.NotFoundError as exc:
        raise exceptions.NotFoundError(
            f"Could not find a resource named {resource_name}"
        ) from exc
    except exceptions.ClientException as exc:
        raise exceptions.ClientException(exc.message) from exc
    except exceptions.ItentialMcpException as exc:
        json_data = json.loads(exc.message)
        raise exceptions.ClientException(json_data["message"]) from exc

    return models.RunActionResponse(
        message=json_data.get("message"),
        start_time=json_data["data"]["startTime"],
        job_id=json_data["data"]["jobId"],
        status=json_data["data"]["status"],
    )


@annotate(
    read_only=True,
    idempotent=True,
    open_world=False,
    title="Get Action Executions",
)
async def get_action_executions(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    resource_name: Annotated[
        str, Field(description="The Lifecycle Manager resource name")
    ],
    instance_name: Annotated[str, Field(description="The instance name")],
) -> models.GetActionExecutionsResponse:
    """
    Get action execution history from Lifecycle Manager filtered by resource and instance.

    Retrieves the history of action executions performed in the Lifecycle Manager,
    including details about action runs, their status, timestamps, and associated
    resources and instances.

    Args:
        ctx (Context): The FastMCP Context object
        resource_name (str): The Lifecycle Manager resource name.
            Returns only action executions for resources whose name starts with this value.
        instance_name (str): The instance name. Returns only action
            executions for instances whose name starts with this value.

    Returns:
        models.GetActionExecutionsResponse: List of action execution objects with the following fields:
            - id: Unique identifier for this action execution
            - model_name: Name of the resource model
            - instance_name: Name of the resource instance
            - action_name: Name of the action that was executed
            - action_type: Type of action (create, update, delete)
            - start_time: ISO 8601 timestamp when execution started
            - end_time: ISO 8601 timestamp when execution completed
            - initiator_name: Username of the initiator
            - job_id: Job ID associated with this execution
            - status: Current status (complete, error, canceled, running, etc.)
            - progress: Progress information for various execution stages
            - errors: List of errors that occurred during execution
            - initial_instance_data: Data before the action was executed
            - final_instance_data: Data after the action was executed

    Raises:
        Exception: If there is an error retrieving action executions from the platform

    Examples:
        # Get executions for both resource and instance
        get_action_executions(ctx, resource_name="MyResource", instance_name="prod")
    """
    logging.debug("inside get_action_executions(...)")

    client = ctx.request_context.lifespan_context.get("client")

    data = await client.lifecycle_manager.get_action_executions(
        resource_name=resource_name, instance_name=instance_name
    )

    results = []

    for ele in data:
        results.append(models.ActionExecutionElement(**ele))

    return models.GetActionExecutionsResponse(root=results)
