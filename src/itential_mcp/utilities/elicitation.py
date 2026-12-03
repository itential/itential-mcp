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
- `collect_input` -- gathers one or more values described by a property map
  restricted to the MCP form-elicitation schema subset (see `collect_input`
  for the exact contract). It is never short-circuited by
  ``disable_elicitation``: turning confirmations off must not skip collecting
  required input.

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
  ``ctx.elicit`` is never used. Before a round is emitted (and on every
  retry) the helper requires that the client declared the elicitation
  capability, with form support, in this request's
  ``io.modelcontextprotocol/clientCapabilities`` metadata, because servers
  must not send input requests a client has not declared. Round one then
  returns an `InputRequiredResult` carrying the request plus a ``request_state``
  marker, and the retry is validated against the same schema.

What protects the modern retry, and what does not:

- The unforgeability of the retry and its binding to the original request
  come from FastMCP's sealed request-state boundary, not from this module.
  The boundary encrypts ``request_state`` (AES-256-GCM) and binds it to the
  method, the tool name, a digest of the full call arguments, the
  authenticated principal and the server audience, with a short lifetime
  (600 seconds by default); a forged, altered, replayed-on-other-arguments or
  expired state is rejected before the tool body runs. By default the key is
  generated per process, so this holds for single-process deployments;
  multi-replica deployments need a shared request-state key, which is not yet
  configurable in this project.
- The marker this module places in ``request_state`` is only a discriminator
  (``itential-mcp:elicitation:v1:<purpose>:<key>``) checked by strict
  equality. It exists so a state issued for a collection round can never
  satisfy a confirmation round (or the reverse) and so a missing or non-string
  state fails closed. It is not an integrity or forgery control.
- Neither mechanism proves a human saw the prompt; that still depends on the
  host actually displaying it.

The request factory (`_form_request`) is isolated so a URL-mode entry point
can be added later without changing the public functions. URL mode is not
implemented.

Every refusal raises `AuthorizationException` with a generic message. The
default is refuse: only an explicit, well-formed ``accept`` proceeds.
"""

from __future__ import annotations

import logging
import math
import re

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, TypeVar
from urllib.parse import urlsplit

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

_COMMON_KEYS = frozenset({"type", "title", "description", "default"})
_STRING_FORMATS = frozenset({"date", "date-time", "email", "uri"})

_DATETIME_RE = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2})[Tt]([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.[0-9]+)?(?:[Zz]|[+-]([0-9]{2}):([0-9]{2}))"
)
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_EMAIL_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_EMAIL_RE = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    rf"@{_EMAIL_LABEL}(?:\.{_EMAIL_LABEL})+"
)
_SCHEME_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*")
_URI_FORBIDDEN = frozenset('<>"\\^`{|}')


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


def _state_marker(purpose: str, key: str) -> str:
    """Build the request_state discriminator for a round.

    This is not an integrity control (FastMCP's sealed request-state
    boundary provides that); it only tells confirmation rounds from
    collection rounds and rounds with different keys.

    Args:
        purpose (str): Either "confirm" or "collect"
        key (str): The input_requests key carried by the round

    Returns:
        str: The marker echoed back (sealed by FastMCP) on the retry
    """
    return f"{_STATE_PREFIX}:{purpose}:{key}"


def _client_declares_form_elicitation(ctx: Context) -> bool:
    """Return True when this request's client declared form elicitation.

    On 2026-07-28 clients declare capabilities in every request's
    ``_meta["io.modelcontextprotocol/clientCapabilities"]``. The MCP SDK
    parses that envelope into the public ``ServerSession.client_capabilities``
    property for the request (a malformed block degrades to ``None``), so this
    reads the property rather than the raw metadata. An empty ``elicitation``
    object means form mode only; a URL-only declaration does not support the
    form requests this module emits. Anything absent or unreadable counts as
    not declared (fail closed).

    Args:
        ctx (Context): The FastMCP Context object

    Returns:
        bool: True only when elicitation with form support was declared
    """
    try:
        capabilities = ctx.session.client_capabilities
        elicitation = capabilities.elicitation if capabilities is not None else None
    except (AttributeError, RuntimeError):
        return False
    if not isinstance(elicitation, ElicitationCapability):
        return False
    return elicitation.form is not None or elicitation.url is None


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


def _is_int(value: Any) -> bool:
    """Return True for a real int (bool is not an int here)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    """Return True for a finite int or float (bool is not a number here)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return math.isfinite(value)


def _valid_date(value: str) -> bool:
    """Strict RFC 3339 full-date (YYYY-MM-DD, a real calendar date)."""
    if _DATE_RE.fullmatch(value) is None:
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _valid_datetime(value: str) -> bool:
    """Strict RFC 3339 date-time (offset or Z is required)."""
    match = _DATETIME_RE.fullmatch(value)
    if match is None:
        return False
    if not _valid_date(match.group(1)):
        return False
    hour, minute, second = (int(match.group(i)) for i in (2, 3, 4))
    if hour > 23 or minute > 59 or second > 60:
        return False
    if match.group(5) is not None:
        if int(match.group(5)) > 23 or int(match.group(6)) > 59:
            return False
    return True


def _valid_email(value: str) -> bool:
    """Pragmatic ASCII addr-spec check (no display names or comments)."""
    local, _, _domain = value.partition("@")
    if len(value) > 254 or len(local) > 64:
        return False
    return _EMAIL_RE.fullmatch(value) is not None


def _valid_uri(value: str) -> bool:
    """RFC 3986 URI with a scheme (ASCII, no whitespace or unsafe characters)."""
    if not value or any(
        ord(char) <= 0x20 or ord(char) >= 0x7F or char in _URI_FORBIDDEN
        for char in value
    ):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return _SCHEME_RE.fullmatch(parts.scheme) is not None and bool(
        parts.netloc or parts.path
    )


_FORMAT_CHECKS = {
    "date": _valid_date,
    "date-time": _valid_datetime,
    "email": _valid_email,
    "uri": _valid_uri,
}


def _unsupported() -> _Refusal:
    """Return the refusal for a schema outside the supported subset."""
    return _Refusal("the request schema is not supported")


def _check_options(options: Any, *, titled: bool) -> list[str]:
    """Validate and extract the allowed values of a (multi-)select field.

    Args:
        options (Any): A list of strings, or when titled a list of
            ``{"const": str, "title": str}`` mappings
        titled (bool): True for the oneOf / anyOf form

    Returns:
        list[str]: The allowed values

    Raises:
        AuthorizationException: If the options are malformed or empty
    """
    if not isinstance(options, list) or not options:
        raise _unsupported()
    values: list[str] = []
    for option in options:
        if titled:
            if not isinstance(option, Mapping) or set(option) != {"const", "title"}:
                raise _unsupported()
            if not isinstance(option["title"], str):
                raise _unsupported()
            option = option["const"]
        if not isinstance(option, str):
            raise _unsupported()
        values.append(option)
    if len(set(values)) != len(values):
        raise _unsupported()
    return values


def _check_bounds(
    prop: Mapping[str, Any], low: str, high: str, *, number: bool
) -> None:
    """Validate an optional lower/upper bound pair on a property.

    Args:
        prop (Mapping[str, Any]): The property map
        low (str): Name of the lower-bound keyword
        high (str): Name of the upper-bound keyword
        number (bool): True for numeric bounds, False for non-negative ints

    Raises:
        AuthorizationException: If a bound is malformed or low exceeds high
    """
    for name in (low, high):
        if name not in prop:
            continue
        bound = prop[name]
        if number:
            if not _is_finite_number(bound):
                raise _unsupported()
        elif not _is_int(bound) or bound < 0:
            raise _unsupported()
    if low in prop and high in prop and prop[low] > prop[high]:
        raise _unsupported()


def _options_for(prop: Mapping[str, Any]) -> list[str] | None:
    """Return the allowed values of a select field (None for other fields).

    Args:
        prop (Mapping[str, Any]): A property map that passed `_check_property`

    Returns:
        list[str] | None: The allowed values of a single- or multi-select
    """
    if prop["type"] == "array":
        items = prop["items"]
        if "anyOf" in items:
            return _check_options(items["anyOf"], titled=True)
        return _check_options(items["enum"], titled=False)
    if "oneOf" in prop:
        return _check_options(prop["oneOf"], titled=True)
    if "enum" in prop:
        return _check_options(prop["enum"], titled=False)
    return None


def _check_property(prop: Any) -> None:
    """Refuse a property outside the supported form-elicitation subset.

    Supported, mirroring the 2026-07-28 primitive schema definitions:
    string (``minLength``, ``maxLength``, ``format`` of date, date-time,
    email or uri), integer and number (``minimum``, ``maximum``), boolean,
    single-select string (``enum``, optionally ``enumNames``, or ``oneOf``
    of ``const``/``title``) and multi-select array (``items`` with string
    ``enum`` or ``anyOf`` of ``const``/``title``, plus ``minItems`` and
    ``maxItems``). Any other keyword (including ``pattern`` and
    ``uniqueItems``, which the spec does not define) is refused rather than
    silently ignored.

    Args:
        prop (Any): The property map

    Raises:
        AuthorizationException: If the property is outside the subset
    """
    if not isinstance(prop, Mapping) or not all(isinstance(k, str) for k in prop):
        raise _unsupported()
    kind = prop.get("type")
    keys = set(prop)

    for text in ("title", "description"):
        if text in prop and not isinstance(prop[text], str):
            raise _unsupported()

    if kind == "boolean":
        allowed = _COMMON_KEYS
    elif kind in ("integer", "number"):
        allowed = _COMMON_KEYS | {"minimum", "maximum"}
        _check_bounds(prop, "minimum", "maximum", number=True)
    elif kind == "array":
        allowed = _COMMON_KEYS | {"items", "minItems", "maxItems"}
        items = prop.get("items")
        if not isinstance(items, Mapping):
            raise _unsupported()
        if set(items) == {"type", "enum"} and items["type"] == "string":
            pass
        elif set(items) != {"anyOf"}:
            raise _unsupported()
        _check_bounds(prop, "minItems", "maxItems", number=False)
    elif kind == "string":
        if "oneOf" in prop:
            allowed = _COMMON_KEYS | {"oneOf"}
        elif "enum" in prop:
            allowed = _COMMON_KEYS | {"enum", "enumNames"}
        else:
            allowed = _COMMON_KEYS | {"minLength", "maxLength", "format"}
            _check_bounds(prop, "minLength", "maxLength", number=False)
            if "format" in prop and prop["format"] not in _STRING_FORMATS:
                raise _unsupported()
    else:
        raise _unsupported()

    if not keys <= allowed:
        raise _unsupported()

    # Raises when select options are malformed; None for other kinds.
    options = _options_for(prop)

    if "enumNames" in prop:
        names = prop["enumNames"]
        if (
            not isinstance(names, list)
            or not all(isinstance(name, str) for name in names)
            or len(names) != len(options or ())
        ):
            raise _unsupported()

    if "default" in prop:
        # A default that violates its own constraints is a schema bug.
        try:
            _check_value(prop, prop["default"], options)
        except _Refusal:
            raise _unsupported() from None


def _check_schema(schema: Mapping[str, Any], required: Sequence[str] = ()) -> None:
    """Refuse schemas outside the supported subset (fail closed at build time).

    Args:
        schema (Mapping[str, Any]): Field name to JSON-Schema property map
        required (Sequence[str]): Names of required fields

    Raises:
        AuthorizationException: If the schema is empty, a property is outside
            the supported subset, or a required name is not a property
    """
    if not isinstance(schema, Mapping) or not schema:
        raise _unsupported()
    if not all(isinstance(name, str) for name in schema):
        raise _unsupported()
    for prop in schema.values():
        _check_property(prop)
    if not all(isinstance(name, str) and name in schema for name in required):
        raise _unsupported()


def _check_value(
    prop: Mapping[str, Any], value: Any, options: list[str] | None
) -> None:
    """Strictly validate one value against its (already checked) property.

    No coercion is performed and a JSON null is never accepted. A boolean is
    never a number, and numbers and strings are never booleans.

    Args:
        prop (Mapping[str, Any]): The property map
        value (Any): The value supplied by the client
        options (list[str] | None): Allowed values for select fields

    Raises:
        AuthorizationException: If the value violates the property
    """
    kind = prop["type"]

    if kind == "boolean":
        if not isinstance(value, bool):
            raise _Refusal("a value had the wrong type")
    elif kind == "integer":
        if not _is_int(value):
            raise _Refusal("a value had the wrong type")
    elif kind == "number":
        if not _is_finite_number(value):
            raise _Refusal("a value had the wrong type")
    elif kind == "array":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise _Refusal("a value had the wrong type")
        if options is not None and not set(value) <= set(options):
            raise _Refusal("a value was not one of the allowed choices")
        # Selections are a set: a repeated choice is malformed, not extra weight.
        if len(set(value)) != len(value):
            raise _Refusal("a value violated the allowed constraints")
        if len(value) < prop.get("minItems", 0) or len(value) > prop.get(
            "maxItems", len(value)
        ):
            raise _Refusal("a value violated the allowed constraints")
    else:
        if not isinstance(value, str):
            raise _Refusal("a value had the wrong type")
        if options is not None:
            if value not in options:
                raise _Refusal("a value was not one of the allowed choices")
            return
        if len(value) < prop.get("minLength", 0) or len(value) > prop.get(
            "maxLength", len(value)
        ):
            raise _Refusal("a value violated the allowed constraints")
        fmt = prop.get("format")
        if fmt is not None and not _FORMAT_CHECKS[fmt](value):
            raise _Refusal("a value violated the allowed constraints")

    if kind in ("integer", "number"):
        if value < prop.get("minimum", value) or value > prop.get("maximum", value):
            raise _Refusal("a value violated the allowed constraints")


def _validate_content(
    content: Any, schema: Mapping[str, Any], required: Sequence[str]
) -> dict[str, Any]:
    """Validate accepted content against the (already checked) property map.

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
    if not isinstance(content, dict):
        raise _refuse("the response was missing or malformed")

    for name in required:
        if name not in content:
            raise _refuse("a required value was not provided")

    for name, value in content.items():
        prop = schema.get(name)
        if prop is None:
            raise _refuse("the response contained an unexpected value")
        _check_value(prop, value, _options_for(prop))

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
) -> InputRequiredResult | dict[str, Any]:
    """Resolve one round; refusals are `_Refusal` instances.

    Args:
        ctx (Context): The FastMCP Context object
        purpose (str): Either "confirm" or "collect"
        message (str): The prompt shown to the operator
        schema (Mapping[str, Any]): Field name to JSON-Schema property map
        required (Sequence[str]): Names of required fields
        key (str): The input_requests / input_responses key

    Returns:
        InputRequiredResult | dict[str, Any]: A round or validated content

    Raises:
        AuthorizationException: On any refusal
    """
    _check_schema(schema, required)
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

    # Modern era: never call ctx.elicit. Servers must not send an input
    # request the client did not declare support for in this request.
    if not _client_declares_form_elicitation(ctx):
        raise _refuse("the connected client does not support elicitation prompts")

    answers = ctx.input_responses
    state = ctx.request_state
    marker = _state_marker(purpose, key)

    if answers is None and state is None:
        return InputRequiredResult(
            result_type="input_required",
            input_requests={key: _form_request(message, requested_schema)},
            request_state=marker,
        )

    # FastMCP has already unsealed and verified the state (it is bound to the
    # tool, arguments and principal); this only tells confirm rounds from
    # collect rounds and fails closed on a missing or non-string state.
    if not isinstance(state, str) or state != marker:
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
    refusal_context: str | None = None,
) -> InputRequiredResult | None:
    """Require explicit operator confirmation before proceeding.

    Returns None when the caller may proceed: the operator confirmed, or the
    ``disable_elicitation`` server setting is enabled (a deliberate security
    downgrade; this is the only place that setting is honored). With the
    setting enabled the prompt is skipped entirely, so a client that did not
    declare elicitation is not refused either.

    On 2026-07-28 clients the retry's unforgeability and its binding to the
    original tool call (tool name, full arguments, principal, short lifetime)
    are provided by FastMCP's sealed request-state boundary, which uses a
    per-process key by default; multi-replica deployments need a shared
    request-state key that is not yet configurable here. The marker this
    function stores in ``request_state`` only distinguishes a confirmation
    round from a collection round. The prompt still depends on the host
    showing it to a human.

    Args:
        ctx (Context): The FastMCP Context object
        message (str): The prompt shown to the operator
        key (str): The input_requests key and confirmation field name
        title (str | None): Optional label for the confirmation field
        description (str | None): Optional help text for the field
        refusal_context (str | None): Constant text appended in parentheses
            to refusal messages. Never pass arguments or protected content.

    Returns:
        InputRequiredResult | None: A round to return to the client
            (modern era only), or None when the caller may proceed

    Raises:
        AuthorizationException: If the operator declined or cancelled, the
            answer was false, missing or malformed, or the client did not
            declare (or cannot be asked via) elicitation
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
    refusal_context: str | None = None,
) -> InputRequiredResult | CollectedInput:
    """Collect validated values from the operator.

    Not affected by ``disable_elicitation``: disabling confirmations never
    skips collecting required input.

    Schema contract. ``schema`` maps field names to property maps limited to
    the MCP form-elicitation subset; anything else is refused when the round
    is built (before the client is asked), never silently ignored. Every
    property may carry ``title``, ``description`` and ``default`` (a default
    that violates its own property is refused; defaults are display hints and
    are never substituted for a missing answer). Supported properties:

    - ``{"type": "string"}`` with optional ``minLength``/``maxLength``
      (non-negative integers) and ``format`` of ``date``, ``date-time``,
      ``email`` or ``uri``, each parsed strictly. ``pattern`` is not part of
      the spec subset and is refused.
    - ``{"type": "integer"}`` / ``{"type": "number"}`` with optional
      ``minimum``/``maximum``. Integers must be ints (3.0 is refused for
      ``integer``); NaN, infinity and booleans are refused.
    - ``{"type": "boolean"}``.
    - Single select: ``{"type": "string", "enum": [...]}`` (optional
      ``enumNames``) or ``{"type": "string", "oneOf": [{"const", "title"}]}``.
      Options are strings only, as in the spec.
    - Multi select: ``{"type": "array", "items": {"type": "string", "enum":
      [...]}}`` or ``{"type": "array", "items": {"anyOf": [{"const",
      "title"}]}}`` with optional ``minItems``/``maxItems``. A selection must
      not repeat a choice (``uniqueItems`` itself is not in the spec subset
      and is refused as a keyword).

    ``required`` names must be properties. Answers are validated strictly with
    no coercion: JSON null is refused, unknown keys are refused, required keys
    must be present, and a boolean never satisfies a numeric or string field.

    Rounds are stateless: FastMCP 4 has no server-side round cap, so each
    retry is validated on its own and the number of rounds is bounded only by
    the client's own round limit. On 2026-07-28 clients the retry is bound to
    the original call by FastMCP's sealed request-state boundary, not by this
    function (see the module docstring); this function's marker only
    distinguishes collection rounds from confirmation rounds.

    Args:
        ctx (Context): The FastMCP Context object
        message (str): The prompt shown to the operator
        schema (Mapping[str, Any]): Field name to property map, per the
            contract above
        required (Sequence[str] | None): Names of required fields
        key (str): The input_requests key for this round
        refusal_context (str | None): Constant text appended in parentheses
            to refusal messages. Never pass arguments or protected content.

    Returns:
        InputRequiredResult | CollectedInput: A round to return to the
            client (modern era only), or the validated values

    Raises:
        AuthorizationException: If the schema is outside the supported
            subset, the operator declined or cancelled, the answer is
            malformed or violates the schema, or the client did not declare
            (or cannot be asked via) elicitation
    """
    outcome = await _resolve(
        ctx,
        purpose="collect",
        message=message,
        schema=schema,
        required=list(required or ()),
        key=key,
        refusal_context=refusal_context,
    )

    if isinstance(outcome, InputRequiredResult):
        return outcome

    return CollectedInput(values=outcome)
