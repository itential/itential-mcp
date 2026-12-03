# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reusable, era-aware elicitation for tools that need operator input.

This module owns the *mechanism* of asking the connected client for input
and failing closed when the answer is anything other than a strictly valid
acceptance. Tools own the *policy* (when to ask) and the *copy* (what the
prompt says).

Two public entry points are provided:

- `require_confirmation` -- a yes/no gate. It is the only function that
  honors the ``disable_elicitation`` server setting, because that setting is
  scoped to confirmations.
- `collect_input` -- gathers one or more values described by a JSON-Schema
  property map. It is never short-circuited by ``disable_elicitation``:
  turning confirmations off must not skip collecting required input.

Both return `InputRequiredResult` when a round must be handed back to the
client (2026-07-28 protocol era), so a tool adopting them should annotate its
return type as `Elicitable[Model]` (or the literal union
``Model | InputRequiredResult``) and return the outcome unchanged when it is
an `InputRequiredResult`.

Protocol eras:

- Handshake era (2025-11-25 and earlier): the server asks mid-call via
  ``ctx.elicit`` (confirmations) or the session's form elicitation
  (collected input), after checking the client advertised the elicitation
  capability.
- Modern era (2026-07-28): there is no server-to-client back-channel, so
  ``ctx.elicit`` and capability checks are never used. Round one returns an
  `InputRequiredResult` carrying the request plus a non-secret
  ``request_state`` marker. FastMCP seals that state on the wire and unseals
  it on the retry, so the retry is only honored when a valid marker is echoed
  back; an answer supplied up front without the marker fails closed. A
  single-process server seals under an ephemeral key; multi-replica
  deployments would need a shared request-state key (not configurable in
  this project yet).

  The marker also carries a digest of the caller-supplied ``tool`` identity
  and ``binding`` (the arguments that select what is being protected), so a
  state issued for one request cannot authorize a retry carrying different
  arguments. FastMCP's Context does not expose the running tool's name
  publicly, so the identity is an explicit string the caller passes rather
  than something introspected.

The request factory (`_form_request`) is isolated so a URL-mode entry point
can be added later without changing the public functions. URL mode is not
implemented.

Every refusal raises `AuthorizationException` with a generic message. The
default is refuse: only an explicit, well-formed ``accept`` proceeds.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar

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
from mcp.shared.exceptions import MCPError
from mcp.types.version import MODERN_PROTOCOL_VERSIONS

from itential_mcp import config
from itential_mcp.core import exceptions

__all__ = (
    "CollectedInput",
    "Elicitable",
    "collect_input",
    "require_confirmation",
)

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Return-type alias for tools that may hand an elicitation round back to the
# client. It is plain `T | InputRequiredResult`; there is no decorator magic.
Elicitable = T | InputRequiredResult

_STATE_PREFIX = "itential-mcp:elicitation:v1"

_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "boolean": (bool,),
    "integer": (int,),
    "number": (int, float),
}


@dataclass(frozen=True)
class CollectedInput:
    """Values collected from the operator and validated against the schema.

    Attributes:
        values (dict[str, Any]): The validated field values keyed by name
    """

    values: dict[str, Any] = field(default_factory=dict)


class _Refusal(exceptions.AuthorizationException):
    """Internal refusal that remembers its bare reason.

    The public entry points catch this to re-issue the refusal with the
    caller's optional refusal context appended.

    Attributes:
        reason (str): The short, tool-agnostic reason
    """

    def __init__(self, reason: str) -> None:
        super().__init__(f"request refused: {reason}")
        self.reason = reason


def _refuse(
    reason: str, context: str | None = None
) -> exceptions.AuthorizationException:
    """Build the generic refusal exception.

    Args:
        reason (str): A short, tool-agnostic reason
        context (str | None): Optional constant text appended in parentheses

    Returns:
        AuthorizationException: The exception to raise
    """
    if context:
        return exceptions.AuthorizationException(
            f"request refused: {reason} ({context})"
        )
    return _Refusal(reason)


def _is_modern(ctx: Context) -> bool:
    """Return True when the active request uses the 2026-07-28 era.

    Args:
        ctx (Context): The FastMCP Context object

    Returns:
        bool: True for the modern (input-required) protocol era
    """
    return ctx.request_context.protocol_version in MODERN_PROTOCOL_VERSIONS


def _state_marker(
    purpose: str,
    key: str,
    *,
    tool: str,
    binding: Mapping[str, Any] | None = None,
) -> str:
    """Build the non-secret request_state marker for a round.

    The marker ends in a digest of the tool identity and the bound
    arguments, so it only matches a retry for the same request.

    Args:
        purpose (str): Either "confirm" or "collect"
        key (str): The input_requests key carried by the round
        tool (str): Stable identity of the calling tool
        binding (Mapping[str, Any] | None): Arguments the state is bound to

    Returns:
        str: The marker echoed back (sealed) by the client on the retry

    Raises:
        AuthorizationException: If the binding cannot be serialized
    """
    try:
        payload = json.dumps(
            {"tool": tool, "args": dict(binding or {})},
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode()
    except (TypeError, ValueError, RecursionError):
        # e.g. mixed key types under sort_keys or a circular binding; fail
        # closed without echoing any of the binding's contents.
        raise _refuse("the request binding is not supported") from None
    digest = hashlib.sha256(payload).hexdigest()[:32]
    return f"{_STATE_PREFIX}:{purpose}:{key}:{digest}"


def _requested_schema(
    schema: Mapping[str, Any], required: Sequence[str] | None
) -> dict[str, Any]:
    """Wrap a property map in an object schema.

    Args:
        schema (Mapping[str, Any]): Field name to JSON-Schema property map
        required (Sequence[str] | None): Names of required fields

    Returns:
        dict[str, Any]: The requested_schema for the elicitation
    """
    return {
        "type": "object",
        "properties": {name: dict(prop) for name, prop in schema.items()},
        "required": list(required or ()),
    }


def _form_request(message: str, requested_schema: dict[str, Any]) -> ElicitRequest:
    """Build a form-mode elicitation request.

    This is the single seam for request construction; a URL-mode factory can
    be added alongside it later.

    Args:
        message (str): The prompt shown to the operator
        requested_schema (dict[str, Any]): The object schema to collect

    Returns:
        ElicitRequest: The elicitation/create request
    """
    return ElicitRequest(
        method="elicitation/create",
        params=ElicitRequestFormParams(
            message=message, requested_schema=requested_schema
        ),
    )


def _check_schema(schema: Mapping[str, Any]) -> None:
    """Refuse schemas with a missing or unsupported JSON type.

    Args:
        schema (Mapping[str, Any]): Field name to JSON-Schema property map

    Raises:
        AuthorizationException: If any property lacks a supported type
    """
    for prop in schema.values():
        try:
            supported = prop.get("type") in _JSON_TYPES
        except (AttributeError, TypeError):
            supported = False
        if not supported:
            raise _refuse("the request schema is not supported")


def _in_enum(value: Any, enum: Any) -> bool:
    """Strict enum membership: bool never equals int (True != 1).

    Args:
        value (Any): The supplied value
        enum (Any): The allowed values

    Returns:
        bool: True only for a same-kind match
    """
    try:
        candidates = list(enum)
    except TypeError:
        return False
    return any(
        isinstance(value, bool) == isinstance(allowed, bool) and value == allowed
        for allowed in candidates
    )


def _validate_content(
    content: Any, schema: Mapping[str, Any], required: Sequence[str]
) -> dict[str, Any]:
    """Validate accepted content against the property map.

    Args:
        content (Any): The content supplied by the client
        schema (Mapping[str, Any]): Field name to JSON-Schema property map
        required (Sequence[str]): Names of required fields

    Returns:
        dict[str, Any]: A copy of the validated content

    Raises:
        AuthorizationException: If the content is malformed or does not
            match the schema
    """
    _check_schema(schema)

    if not isinstance(content, dict):
        raise _refuse("the response was missing or malformed")

    for name in required:
        if name not in content:
            raise _refuse("a required value was not provided")

    for name, value in content.items():
        prop = schema.get(name)
        if prop is None:
            raise _refuse("the response contained an unexpected value")

        enum = prop.get("enum")
        if enum is not None and not _in_enum(value, enum):
            raise _refuse("a value was not one of the allowed choices")

        expected = _JSON_TYPES[prop["type"]]
        if not isinstance(value, expected):
            raise _refuse("a value had the wrong type")
        # bool is a subclass of int; do not let it satisfy numeric types
        if isinstance(value, bool) and bool not in expected:
            raise _refuse("a value had the wrong type")
        # NaN and infinity are not meaningful operator input
        if isinstance(value, float) and not math.isfinite(value):
            raise _refuse("a value had the wrong type")

    return dict(content)


def _check_answer(
    action: Any,
    content: Any,
    schema: Mapping[str, Any],
    required: Sequence[str],
) -> dict[str, Any]:
    """Shared validation path for both eras and both purposes.

    Args:
        action (Any): The elicitation action (only "accept" proceeds)
        content (Any): The accepted content
        schema (Mapping[str, Any]): Field name to JSON-Schema property map
        required (Sequence[str]): Names of required fields

    Returns:
        dict[str, Any]: The validated content

    Raises:
        AuthorizationException: For anything other than a valid accept
    """
    if action != "accept":
        raise _refuse("the operator did not grant the request")
    return _validate_content(content, schema, required)


async def _handshake_answer(
    ctx: Context,
    *,
    purpose: str,
    message: str,
    key: str,
    requested_schema: dict[str, Any],
) -> tuple[Any, Any]:
    """Ask the client mid-call (handshake era) and normalise the answer.

    Args:
        ctx (Context): The FastMCP Context object
        purpose (str): Either "confirm" or "collect"
        message (str): The prompt shown to the operator
        key (str): The confirmation field name
        requested_schema (dict[str, Any]): The object schema to collect

    Returns:
        tuple[Any, Any]: The (action, content) pair

    Raises:
        AuthorizationException: If the client cannot elicit, has no
            back-channel, or the result is unrecognized
    """
    if not ctx.session.check_client_capability(
        ClientCapabilities(elicitation=ElicitationCapability())
    ):
        raise _refuse("the connected client does not support elicitation prompts")

    try:
        return await _ask(
            ctx,
            purpose=purpose,
            message=message,
            key=key,
            requested_schema=requested_schema,
        )
    except MCPError:
        # Includes NoBackChannelError. Fail closed without leaking transport
        # details to the agent.
        logger.debug("elicitation transport failure", exc_info=True)
        raise _refuse("the client could not be asked for input") from None


async def _ask(
    ctx: Context,
    *,
    purpose: str,
    message: str,
    key: str,
    requested_schema: dict[str, Any],
) -> tuple[Any, Any]:
    """Issue the handshake-era elicitation and normalise the answer.

    Args:
        ctx (Context): The FastMCP Context object
        purpose (str): Either "confirm" or "collect"
        message (str): The prompt shown to the operator
        key (str): The confirmation field name
        requested_schema (dict[str, Any]): The object schema to collect

    Returns:
        tuple[Any, Any]: The (action, content) pair

    Raises:
        AuthorizationException: If the result is unrecognized
        MCPError: If the transport cannot carry the request
    """
    if purpose == "confirm":
        result = await ctx.elicit(message=message, response_type=bool)
        match result:
            case AcceptedElicitation(data=data):
                return "accept", {key: data}
            case DeclinedElicitation():
                return "decline", None
            case CancelledElicitation():
                return "cancel", None
            case _:
                raise _refuse("received an unrecognized elicitation result")

    # ctx.elicit() only accepts Python types, not arbitrary JSON Schema, so
    # collected input goes through the session's form elicitation.
    result = await ctx.session.elicit_form(
        message=message,
        requested_schema=requested_schema,
        related_request_id=ctx.request_id,
    )
    return getattr(result, "action", None), getattr(result, "content", None)


async def _resolve(
    ctx: Context,
    *,
    purpose: str,
    message: str,
    schema: Mapping[str, Any],
    required: Sequence[str],
    key: str,
    tool: str,
    binding: Mapping[str, Any] | None = None,
    refusal_context: str | None = None,
) -> InputRequiredResult | dict[str, Any]:
    """Private engine shared by both public entry points.

    Wraps `_resolve_inner` so every refusal carries the optional context.

    Args:
        ctx (Context): The FastMCP Context object
        purpose (str): Either "confirm" or "collect"
        message (str): The prompt shown to the operator
        schema (Mapping[str, Any]): Field name to JSON-Schema property map
        required (Sequence[str]): Names of required fields
        key (str): The input_requests / input_responses key
        tool (str): Stable identity of the calling tool
        binding (Mapping[str, Any] | None): Arguments the state is bound to
        refusal_context (str | None): Constant text appended to refusals

    Returns:
        InputRequiredResult | dict[str, Any]: A round to hand back to the
            client, or the validated content of an accepted answer

    Raises:
        AuthorizationException: On any refusal
    """
    try:
        return await _resolve_inner(
            ctx,
            purpose=purpose,
            message=message,
            schema=schema,
            required=required,
            key=key,
            tool=tool,
            binding=binding,
        )
    except _Refusal as exc:
        raise _refuse(exc.reason, refusal_context) from None


async def _resolve_inner(
    ctx: Context,
    *,
    purpose: str,
    message: str,
    schema: Mapping[str, Any],
    required: Sequence[str],
    key: str,
    tool: str,
    binding: Mapping[str, Any] | None,
) -> InputRequiredResult | dict[str, Any]:
    """Resolve one round; refusals are `_Refusal` instances.

    Args:
        ctx (Context): The FastMCP Context object
        purpose (str): Either "confirm" or "collect"
        message (str): The prompt shown to the operator
        schema (Mapping[str, Any]): Field name to JSON-Schema property map
        required (Sequence[str]): Names of required fields
        key (str): The input_requests / input_responses key
        tool (str): Stable identity of the calling tool
        binding (Mapping[str, Any] | None): Arguments the state is bound to

    Returns:
        InputRequiredResult | dict[str, Any]: A round or validated content

    Raises:
        AuthorizationException: On any refusal
    """
    _check_schema(schema)
    requested_schema = _requested_schema(schema, required)

    if not _is_modern(ctx):
        action, content = await _handshake_answer(
            ctx,
            purpose=purpose,
            message=message,
            key=key,
            requested_schema=requested_schema,
        )
        return _check_answer(action, content, schema, required)

    # Modern era: never call ctx.elicit or check_client_capability.
    answers = ctx.input_responses
    state = ctx.request_state
    marker = _state_marker(purpose, key, tool=tool, binding=binding)

    if answers is None and state is None:
        return InputRequiredResult(
            result_type="input_required",
            input_requests={key: _form_request(message, requested_schema)},
            request_state=marker,
        )

    # An answer is only honored alongside the server-issued marker (which
    # FastMCP seals and verifies); an up-front forged answer fails closed.
    if not isinstance(state, str) or not hmac.compare_digest(
        state.encode(), marker.encode()
    ):
        raise _refuse("the response was not bound to a server-issued request")

    if answers is None:
        # Retried with valid state but no answer: ask again, release nothing.
        return InputRequiredResult(
            result_type="input_required",
            input_requests={key: _form_request(message, requested_schema)},
            request_state=marker,
        )

    try:
        answer = answers.get(key)
    except AttributeError:
        raise _refuse("the response was missing or malformed") from None

    return _check_answer(
        getattr(answer, "action", None),
        getattr(answer, "content", None),
        schema,
        required,
    )


async def require_confirmation(
    ctx: Context,
    *,
    message: str,
    key: str = "confirm",
    title: str | None = None,
    description: str | None = None,
    tool: str,
    binding: Mapping[str, Any] | None = None,
    refusal_context: str | None = None,
) -> InputRequiredResult | None:
    """Require explicit operator confirmation before proceeding.

    Returns None when the caller may proceed: the operator confirmed, or the
    ``disable_elicitation`` server setting is enabled (a deliberate security
    downgrade; this is the only place that setting is honored).

    Args:
        ctx (Context): The FastMCP Context object
        message (str): The prompt shown to the operator
        key (str): The input_requests key and confirmation field name
        title (str | None): Optional label for the confirmation field
        description (str | None): Optional help text for the field
        tool (str): Stable identity of the calling tool (required), folded
            into the request-state digest
        binding (Mapping[str, Any] | None): The arguments that select what is
            being protected; a state issued for one binding is refused for
            another. None binds to no arguments (the tool
            identity is always part of the digest).
        refusal_context (str | None): Constant text appended in parentheses
            to refusal messages. Never pass arguments or protected content.

    Returns:
        InputRequiredResult | None: A round to return to the client
            (modern era only), or None when the caller may proceed

    Raises:
        AuthorizationException: If the operator declined or cancelled, the
            answer was false, missing or malformed, or the client cannot be
            asked
    """
    if config.get().server.disable_elicitation:
        logger.debug("disable_elicitation is set; skipping confirmation prompt")
        return None

    prop: dict[str, Any] = {"type": "boolean", "title": title or "Confirm"}
    if description is not None:
        prop["description"] = description

    outcome = await _resolve(
        ctx,
        purpose="confirm",
        message=message,
        schema={key: prop},
        required=[key],
        key=key,
        tool=tool,
        binding=binding,
        refusal_context=refusal_context,
    )

    if isinstance(outcome, InputRequiredResult):
        return outcome

    if outcome.get(key) is not True:
        raise _refuse("the operator did not grant the request", refusal_context)

    return None


async def collect_input(
    ctx: Context,
    *,
    message: str,
    schema: Mapping[str, Any],
    required: Sequence[str] | None = None,
    key: str = "input",
    tool: str,
    binding: Mapping[str, Any] | None = None,
    refusal_context: str | None = None,
) -> InputRequiredResult | CollectedInput:
    """Collect validated values from the operator.

    Not affected by ``disable_elicitation``: disabling confirmations never
    skips collecting required input.

    Args:
        ctx (Context): The FastMCP Context object
        message (str): The prompt shown to the operator
        schema (Mapping[str, Any]): Field name to JSON-Schema property map
            (for example ``{"env": {"type": "string", "enum": ["a", "b"]}}``)
        required (Sequence[str] | None): Names of required fields
        key (str): The input_requests key for this round
        tool (str): Stable identity of the calling tool (required), folded
            into the request-state digest
        binding (Mapping[str, Any] | None): The arguments the state is bound
            to; a state issued for one binding is refused for another
        refusal_context (str | None): Constant text appended in parentheses
            to refusal messages. Never pass arguments or protected content.

    Returns:
        InputRequiredResult | CollectedInput: A round to return to the
            client (modern era only), or the validated values

    Raises:
        AuthorizationException: If the operator declined or cancelled, the
            answer is malformed or does not match the schema, or the client
            cannot be asked
    """
    outcome = await _resolve(
        ctx,
        purpose="collect",
        message=message,
        schema=schema,
        required=list(required or ()),
        key=key,
        tool=tool,
        binding=binding,
        refusal_context=refusal_context,
    )

    if isinstance(outcome, InputRequiredResult):
        return outcome

    return CollectedInput(values=outcome)
