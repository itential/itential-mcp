# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from typing import Annotated, Any

from pydantic import Field

from fastmcp import Context
from fastmcp.server.elicitation import (
    AcceptedElicitation,
    CancelledElicitation,
    DeclinedElicitation,
)

from mcp.types import (
    ClientCapabilities,
    ElicitationCapability,
    ElicitRequest,
    ElicitRequestFormParams,
    InputRequiredResult,
)
from mcp.types.version import MODERN_PROTOCOL_VERSIONS

from itential_mcp import config
from itential_mcp.utilities import json as jsonutils
from itential_mcp.utilities.tool import annotate
from itential_mcp.core import exceptions

from itential_mcp.models import gateway_manager as models


__tags__ = ("gateway_manager",)


# Top-level document keys that indicate the presence of secret or credential
# material in a gateway configuration export.
_SENSITIVE_EXPORT_KEYS = ("secrets", "users")


_CONFIRM_KEY = "confirm"
_CONFIRM_MESSAGE = (
    "This gateway configuration export contains secrets or user "
    "credentials. Confirm to proceed and return the export?"
)


def _export_contains_sensitive_data(document: dict[str, Any]) -> bool:
    """
    Determine whether a gateway configuration export contains sensitive data

    Checks the top-level document for non-empty `secrets` or `users` fields,
    as well as any nested `secrets` field on individual entries in the
    `services` list, since a service entry may reference secret material
    independently of the top-level `secrets` list.

    Args:
        document (dict[str, Any]): The exported gateway configuration
            document

    Returns:
        bool: True if the document contains secrets or user credentials,
            False otherwise
    """
    if any(document.get(key) for key in _SENSITIVE_EXPORT_KEYS):
        return True

    services = document.get("services")
    if isinstance(services, list):
        for service in services:
            if isinstance(service, dict) and service.get("secrets"):
                return True

    return False


@annotate(read_only=True, idempotent=True, open_world=False, title="Get Services")
async def get_services(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
) -> models.GetServicesResponse:
    """
    Get the list of all know services from Itential Platform Gateway Manager

    Args:
        ctx (Context): The FastMCP Context object

    Returns:
        GetServicesResponse: List of service objects with the following fields:
            - name: The service name
            - cluster: The cluster name
            - type: The service type (ansible-playbook, python-script, opentofu-plan)
            - description: Short description of the service
            - decorator: JSON schema that defines the service input

    Raises:
        Exception: If there is an error retrieving services from Gateway Manager
    """
    await ctx.debug("inside get_services(...)")

    client = ctx.request_context.lifespan_context.get("client")

    data = await client.gateway_manager.get_services()

    results = []

    for ele in data:
        results.append(
            models.ServiceElement(
                name=ele["service_metadata"]["name"],
                cluster=ele["service_metadata"]["location"],
                type=ele["service_metadata"]["type"],
                description=ele["service_metadata"]["description"],
                decorator=ele["service_metadata"]["decorator"],
            )
        )

    return models.GetServicesResponse(results)


@annotate(read_only=True, idempotent=True, open_world=False, title="Get Gateways")
async def get_gateways(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
) -> models.GetGatewaysResponse:
    """
    Get the list of all know services from Itential Platform Gateway Manager

    Args:
        ctx (Context): The FastMCP Context object

    Returns:
        GetGatewaysResponse: List of gateway objects with the following fields:
            - name: The gateway name
            - cluster: The cluster name
            - description: Short description of the gateway
            - status: Current status of the gateway connection
            - enabled: Whether or not the gateway is enabled and usable

    Raises:
        Exception: If there is an error retrieving gateways from Gateway Manager
    """
    await ctx.debug("inside get_gateways(...)")

    client = ctx.request_context.lifespan_context.get("client")

    data = await client.gateway_manager.get_gateways()

    results = []

    # XXX (privateip) The results are filtered to only return gateways that
    # have a connection status of `connected` since we do not care about
    # disconnected gateways.  Additionally if a gateway status is disconnected,
    # the API does not return the name property.

    # Handle both response formats: direct array or wrapped in "results" key
    gateway_list = data.get("results", data) if isinstance(data, dict) else data

    for ele in gateway_list:
        if (
            ele.get("connection_status") == "connected"
            or ele.get("status") == "connected"
        ):
            results.append(
                models.GatewayElement(
                    name=ele.get("name", ele.get("gateway_name", "")),
                    cluster=ele.get("cluster", ele.get("cluster_id", "")),
                    description=ele.get("description", ""),
                    status=ele.get("status", ele.get("connection_status", "")),
                    enabled=ele.get("enabled", False),
                )
            )

    return models.GetGatewaysResponse(results)


@annotate(
    read_only=False,
    destructive=True,
    open_world=True,
    title="Run Service",
)
async def run_service(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    name: Annotated[str, Field(description="The name of the service to run")],
    cluster: Annotated[
        str, Field(description="The name of the cluster where the service lives")
    ],
    input_params: Annotated[
        dict | str | None,
        Field(
            description="Optional input parameters to pass to the service", default=None
        ),
    ],
) -> models.RunServiceResponse:
    """
    Run an existing service using the optional input parameters

    Args:
        ctx (Context): The FastMCP Context object
        name (str): The name of the service to run
        cluster (str): The name of the cluster that owns the service
        input_params (dict): Optional input parameters to pass to the service

    Returns:
        RunServiceResponse: An object that represents output from the service
            with the following fields:
                - stdout: The output sent to stdout
                - stderr: The output sent to stderr
                - return_code: The return code generated by the service
                - start_time: The start time when the service was started
                - end_time: The end time when the service run completed
                - elapsed_time: The number of seconds the service ran for

    Raises:
        Exception: If there is an error running the service on Gateway Manager
    """
    await ctx.debug("inside run_service(...)")

    client = ctx.request_context.lifespan_context.get("client")

    # Parse input_params if it's a JSON string
    if isinstance(input_params, str):
        input_params = jsonutils.loads(input_params)

    res = await client.gateway_manager.run_service(
        name, cluster, input_params=input_params
    )

    if "error" in res:
        raise ValueError(res["error"]["data"])

    # Attempt to parse stdout as JSON, but keep raw string if parsing fails
    try:
        stdout_json = jsonutils.loads(res["result"]["stdout"])
        res["result"]["stdout"] = stdout_json
    except (exceptions.ValidationException, ValueError, TypeError):
        # Not valid JSON, keep as raw string
        pass

    return models.RunServiceResponse(**res["result"])


def _confirm_export_modern(
    ctx: Context, document: dict[str, Any]
) -> models.ExportGatewayConfigurationResponse | InputRequiredResult:
    """
    Confirm a sensitive export using the 2026-07-28 input-required flow

    On the first round (no client answers yet) this returns an
    InputRequiredResult carrying a boolean confirmation request. On the
    retry it inspects the client's answer and either releases the document
    or fails closed. The flow is stateless (no request state is set; the
    answer is a plain ElicitResult supplied by the client), so the answer is
    client-asserted rather than server-verified.

    Args:
        ctx (Context): The FastMCP Context object
        document (dict[str, Any]): The exported gateway configuration

    Returns:
        ExportGatewayConfigurationResponse | InputRequiredResult: The
            document when confirmed, otherwise the confirmation request

    Raises:
        AuthorizationException: If the operator declined, cancelled, or
            answered false, or the answer is missing or malformed
    """
    answers = ctx.input_responses

    if answers is None:
        return InputRequiredResult(
            result_type="input_required",
            input_requests={
                _CONFIRM_KEY: ElicitRequest(
                    method="elicitation/create",
                    params=ElicitRequestFormParams(
                        message=_CONFIRM_MESSAGE,
                        requested_schema={
                            "type": "object",
                            "properties": {
                                "confirm": {
                                    "type": "boolean",
                                    "title": "Confirm export",
                                    "description": (
                                        "Return the export including secrets "
                                        "or user credentials"
                                    ),
                                }
                            },
                            "required": ["confirm"],
                        },
                    ),
                )
            },
        )

    answer = answers.get(_CONFIRM_KEY)
    action = getattr(answer, "action", None)
    content = getattr(answer, "content", None)

    if (
        action == "accept"
        and isinstance(content, dict)
        and content.get("confirm") is True
    ):
        return models.ExportGatewayConfigurationResponse(document)

    raise exceptions.AuthorizationException(
        "export declined: the gateway configuration contains "
        "secrets or user credentials and confirmation was not "
        "granted"
    )


@annotate(
    read_only=False,
    destructive=False,
    open_world=True,
    title="Export Gateway Configuration",
)
async def export_gateway_configuration(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    cluster_id: Annotated[
        str, Field(description="The cluster ID of the target gateway, e.g. 'cluster_1'")
    ],
) -> models.ExportGatewayConfigurationResponse | InputRequiredResult:
    """
    Export a gateway cluster's full DB configuration as a DSL document

    The gateway must be connected and active. The returned document can be
    passed unchanged as the content of a future import_gateway_configuration
    call. If the export contains secrets or user credentials, this prompts
    for explicit confirmation before returning. On handshake-era clients
    (MCP 2025-11-25 and earlier) the prompt is a server-initiated MCP
    elicitation. On 2026-07-28 clients, which have no server-to-client
    back-channel, the tool instead returns an InputRequiredResult asking the
    client to collect the confirmation and retry the call with the answer.

    The confirmation can be disabled by setting
    `ITENTIAL_MCP_SERVER_DISABLE_ELICITATION=true` (or `disable_elicitation`
    in the `[server]` config section). This is a deliberate security
    downgrade: sensitive exports are then returned without any prompt.

    The confirmation is client-asserted. The 2026-07-28 flow is stateless:
    the answer is round-tripped by the client as input_responses and the
    server holds no state between rounds, so a client may supply
    input_responses on its first call and receive the document without a
    prompt. Likewise a misbehaving handshake-era client can answer
    "accept" without a human seeing the prompt. The guard is a
    confirmation step for well-behaved clients and UIs, not server-side
    proof that a human approved the export.

    Args:
        ctx (Context): The FastMCP Context object
        cluster_id (str): The cluster ID of the target gateway

    Returns:
        ExportGatewayConfigurationResponse | InputRequiredResult: The
            exported DSL configuration document, or (2026-07-28 clients
            only) an InputRequiredResult requesting operator confirmation

    Raises:
        AuthorizationException: If the export contains secrets or user
            credentials and the operator declines confirmation, or if the
            connected client does not support the required confirmation
            prompt (the confirmation prompt is skipped only when
            disable_elicitation is enabled)
        Exception: If there is an error exporting the configuration from
            Gateway Manager
    """
    await ctx.debug("inside export_gateway_configuration(...)")

    client = ctx.request_context.lifespan_context.get("client")

    document = await client.gateway_manager.export_configuration(cluster_id)

    if not _export_contains_sensitive_data(document):
        return models.ExportGatewayConfigurationResponse(document)

    if config.get().server.disable_elicitation:
        await ctx.debug(
            "disable_elicitation is set; returning sensitive gateway "
            "configuration export without confirmation"
        )
        return models.ExportGatewayConfigurationResponse(document)

    # The 2026-07-28 protocol era has no server-to-client back-channel, so
    # ctx.elicit() cannot be used. mcp.types exposes the public
    # MODERN_PROTOCOL_VERSIONS constant (the same one FastMCP itself uses);
    # fastmcp's Context._is_modern_protocol() is private and avoided.
    if ctx.request_context.protocol_version in MODERN_PROTOCOL_VERSIONS:
        return _confirm_export_modern(ctx, document)

    if not ctx.session.check_client_capability(
        ClientCapabilities(elicitation=ElicitationCapability())
    ):
        raise exceptions.AuthorizationException(
            "the exported gateway configuration contains secrets or user "
            "credentials, but the connected client does not support the "
            "confirmation prompt required to return it"
        )

    result = await ctx.elicit(
        message=_CONFIRM_MESSAGE,
        response_type=bool,
    )

    match result:
        case AcceptedElicitation(data=True):
            return models.ExportGatewayConfigurationResponse(document)
        case (
            AcceptedElicitation(data=False)
            | DeclinedElicitation()
            | CancelledElicitation()
        ):
            raise exceptions.AuthorizationException(
                "export declined: the gateway configuration contains "
                "secrets or user credentials and confirmation was not "
                "granted"
            )
        case _:
            raise exceptions.AuthorizationException(
                "export refused: received an unexpected or unrecognized "
                "elicitation result while confirming the gateway "
                "configuration export"
            )


@annotate(
    read_only=False,
    destructive=True,
    open_world=True,
    title="Import Gateway Configuration",
)
async def import_gateway_configuration(
    ctx: Annotated[Context, Field(description="The FastMCP Context object")],
    cluster_id: Annotated[
        str, Field(description="The cluster ID of the target gateway")
    ],
    content: Annotated[
        dict | str | None,
        Field(
            description=(
                "Inline DSL document to import — either the object returned by "
                "export_gateway_configuration, or a raw YAML/JSON string. "
                "Mutually exclusive with the git_* parameters."
            ),
            default=None,
        ),
    ],
    git_url: Annotated[
        str | None,
        Field(
            description="Git repository URL to import from. Requires git_file. Mutually exclusive with content.",
            default=None,
        ),
    ],
    git_file: Annotated[
        str | None,
        Field(
            description="Path to the DSL file within the git repository. Required when git_url is set.",
            default=None,
        ),
    ],
    git_reference: Annotated[
        str | None,
        Field(
            description="Branch, tag, or SHA to check out. Defaults to the repository's default branch.",
            default=None,
        ),
    ],
    git_username: Annotated[
        str | None,
        Field(
            description="HTTP basic auth username for HTTPS git repositories.",
            default=None,
        ),
    ],
    git_password: Annotated[
        str | None,
        Field(
            description=(
                "HTTP basic auth password for HTTPS git repositories. Supports "
                "$GATEWAYSECRET_(alias) references resolved by the gateway."
            ),
            default=None,
        ),
    ],
    git_private_key: Annotated[
        str | None,
        Field(
            description="SSH private key file path on the gateway host filesystem.",
            default=None,
        ),
    ],
    force: Annotated[
        bool, Field(description="Overwrite existing resources.", default=False)
    ],
    validate: Annotated[
        bool,
        Field(
            description="Parse and validate only, with no writes. Mutually exclusive with check.",
            default=False,
        ),
    ],
    check: Annotated[
        bool,
        Field(
            description="Dry-run diff showing what would change, with no writes. Mutually exclusive with validate.",
            default=False,
        ),
    ],
) -> models.ImportGatewayConfigurationResponse:
    """
    Import a DB configuration into a connected gateway cluster

    The configuration content may be supplied inline via content, or fetched
    from a git repository via the git_* parameters. The gateway must be
    connected and active.

    Args:
        ctx (Context): The FastMCP Context object
        cluster_id (str): The cluster ID of the target gateway
        content (dict | str | None): Inline DSL document to import
        git_url (str | None): Git repository URL to import from
        git_file (str | None): Path to the DSL file within the git repository
        git_reference (str | None): Branch, tag, or SHA to check out
        git_username (str | None): HTTP basic auth username for the git repository
        git_password (str | None): HTTP basic auth password for the git repository
        git_private_key (str | None): SSH private key file path on the gateway host
        force (bool): Overwrite existing resources
        validate (bool): Parse and validate only, with no writes
        check (bool): Dry-run diff showing what would change, with no writes

    Returns:
        ImportGatewayConfigurationResponse: Summary of resources added,
            replaced, and skipped by the import

    Raises:
        ValidationException: If validate and check are both set, if content
            and git parameters are both set, if neither is set, or if only
            one of git_url/git_file is set
        Exception: If there is an error importing the configuration into
            Gateway Manager
    """
    await ctx.debug("inside import_gateway_configuration(...)")

    if validate and check:
        raise exceptions.ValidationException(
            "validate and check are mutually exclusive"
        )

    git_params = (
        git_url,
        git_file,
        git_reference,
        git_username,
        git_password,
        git_private_key,
    )

    if content is not None and any(param is not None for param in git_params):
        raise exceptions.ValidationException(
            "content and the git_* parameters are mutually exclusive"
        )

    if content is None and git_url is None:
        raise exceptions.ValidationException(
            "either content or git_url must be provided"
        )

    if (git_url is None) != (git_file is None):
        raise exceptions.ValidationException(
            "git_url and git_file are both required together for a git source"
        )

    client = ctx.request_context.lifespan_context.get("client")

    source = "content" if content is not None else "git"

    git: dict[str, Any] | None = None
    if source == "git":
        git = {"url": git_url, "file": git_file}
        if git_reference is not None:
            git["reference"] = git_reference
        if git_username is not None:
            git["username"] = git_username
        if git_password is not None:
            git["password"] = git_password
        if git_private_key is not None:
            git["privateKey"] = git_private_key

    result = await client.gateway_manager.import_configuration(
        cluster_id,
        source=source,
        content=content,
        git=git,
        force=force,
        validate=validate,
        check=check,
    )

    return models.ImportGatewayConfigurationResponse(**result)
