# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Unit tests for the reusable elicitation helper.

These tests use a mocked Context. They cannot prove that the FastMCP boundary
seals/unseals request_state on the wire (and so binds it to the tool, the
arguments and the principal), that a real client cannot forge it, that
ctx.elicit raises on the modern era, that a real client populates
``session.client_capabilities`` from its per-request metadata, that a union
output schema stays ``type: object`` on both eras, or that disable_elicitation
resolves through real config precedence. Those are covered by in-process
real-client round trips and integration testing.

The capability tests (``TestCapabilityCheck``) mock ``ctx.session``. The real
SDK mapping (``Connection.from_envelope`` parsing ``_meta``) is covered only by
reading its source plus the live integration run. The ``"malformed"`` string
case is a mock artifact: over the real transport the SDK rejects a malformed
``clientCapabilities`` block earlier, before the guard runs (still failing
closed, with no document released).
"""

from __future__ import annotations

import inspect
import math

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from fastmcp import Context
from fastmcp.server.elicitation import (
    AcceptedElicitation,
    CancelledElicitation,
    DeclinedElicitation,
)
from mcp.shared.exceptions import NoBackChannelError
from mcp.types import (
    ClientCapabilities,
    ElicitationCapability,
    ElicitResult,
    FormElicitationCapability,
    InputRequiredResult,
    UrlElicitationCapability,
)

from itential_mcp.core.exceptions import AuthorizationException
from itential_mcp.utilities.elicitation import (
    CollectedInput,
    _state_marker,
    collect_input,
    require_confirmation,
)

CONFIRM_MARKER = _state_marker("confirm", "confirm")
COLLECT_MARKER = _state_marker("collect", "input")

SCHEMA = {
    "env": {"type": "string", "enum": ["dev", "prod"]},
    "count": {"type": "integer"},
    "dry_run": {"type": "boolean"},
}

DECLARED = ClientCapabilities(elicitation=ElicitationCapability())


def make_ctx(
    *, modern: bool = False, capable: bool = True, capabilities=DECLARED
) -> MagicMock:
    ctx = AsyncMock(spec=Context)
    ctx.request_context.protocol_version = "2026-07-28" if modern else "2025-11-25"
    ctx.session = MagicMock()
    ctx.session.check_client_capability = MagicMock(return_value=capable)
    ctx.session.client_capabilities = capabilities
    ctx.session.elicit_form = AsyncMock()
    ctx.elicit = AsyncMock()
    ctx.input_responses = None
    ctx.request_state = None
    return ctx


@pytest.fixture(autouse=True)
def cfg():
    mock = MagicMock()
    mock.server.disable_elicitation = False
    with patch("itential_mcp.config.get", return_value=mock):
        yield mock


class TestRequireConfirmationHandshake:
    @pytest.mark.asyncio
    async def test_accept(self):
        ctx = make_ctx()
        ctx.elicit.return_value = AcceptedElicitation(data=True)
        assert await require_confirmation(ctx, message="ok?") is None
        ctx.elicit.assert_called_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "result",
        [
            AcceptedElicitation(data=False),
            DeclinedElicitation(),
            CancelledElicitation(),
            object(),
        ],
    )
    async def test_not_confirmed_raises(self, result):
        ctx = make_ctx()
        ctx.elicit.return_value = result
        with pytest.raises(AuthorizationException) as exc:
            await require_confirmation(ctx, message="ok?")
        assert "DISABLE_ELICITATION" not in str(exc.value)

    @pytest.mark.asyncio
    async def test_incapable_client_raises_without_elicit(self):
        ctx = make_ctx(capable=False)
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="ok?")
        ctx.elicit.assert_not_called()


class TestRequireConfirmationDisabled:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("modern", [False, True])
    async def test_disable_flag_returns_none(self, cfg, modern):
        cfg.server.disable_elicitation = True
        ctx = make_ctx(modern=modern)
        assert await require_confirmation(ctx, message="ok?") is None
        ctx.elicit.assert_not_called()
        ctx.session.check_client_capability.assert_not_called()


class TestRequireConfirmationModern:
    @pytest.mark.asyncio
    async def test_first_round(self):
        ctx = make_ctx(modern=True)
        result = await require_confirmation(
            ctx, message="ok?", title="T", description="D"
        )
        assert isinstance(result, InputRequiredResult)
        assert result.input_requests
        assert "confirm" in result.input_requests
        assert result.request_state is not None
        params = result.input_requests["confirm"].params
        assert params.message == "ok?"
        assert params.requested_schema["properties"]["confirm"]["title"] == "T"
        ctx.elicit.assert_not_called()
        ctx.session.check_client_capability.assert_not_called()

    @pytest.mark.asyncio
    async def test_accept_with_valid_state(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = {
            "confirm": ElicitResult(action="accept", content={"confirm": True})
        }
        assert await require_confirmation(ctx, message="ok?") is None
        ctx.elicit.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("state", [None, "forged", CONFIRM_MARKER + "x"])
    async def test_accept_without_valid_state_raises(self, state):
        ctx = make_ctx(modern=True)
        ctx.request_state = state
        ctx.input_responses = {
            "confirm": ElicitResult(action="accept", content={"confirm": True})
        }
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="ok?")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "answer",
        [
            ElicitResult(action="decline"),
            ElicitResult(action="cancel"),
            ElicitResult(action="accept", content={"confirm": False}),
            ElicitResult(action="accept", content=None),
            ElicitResult(action="accept", content={}),
            ElicitResult(action="accept", content={"other": True}),
            ElicitResult(action="accept", content={"confirm": "true"}),
            None,
            object(),
        ],
    )
    async def test_bad_answers_raise(self, answer):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = {"confirm": answer}
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="ok?")

    @pytest.mark.asyncio
    async def test_empty_responses_raise(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = {}
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="ok?")

    @pytest.mark.asyncio
    async def test_wrong_key_raises(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = {
            "nope": ElicitResult(action="accept", content={"confirm": True})
        }
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="ok?")

    @pytest.mark.asyncio
    async def test_valid_state_without_answer_reasks(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        result = await require_confirmation(ctx, message="ok?")
        assert isinstance(result, InputRequiredResult)

    @pytest.mark.asyncio
    async def test_collect_state_not_accepted_for_confirm(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = COLLECT_MARKER
        ctx.input_responses = {
            "confirm": ElicitResult(action="accept", content={"confirm": True})
        }
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="ok?")


class TestCollectInputHandshake:
    @pytest.mark.asyncio
    async def test_accept(self):
        ctx = make_ctx()
        ctx.session.elicit_form.return_value = ElicitResult(
            action="accept", content={"env": "dev", "count": 2, "dry_run": True}
        )
        out = await collect_input(ctx, message="m", schema=SCHEMA, required=["env"])
        assert isinstance(out, CollectedInput)
        assert out.values == {"env": "dev", "count": 2, "dry_run": True}
        ctx.elicit.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("action", ["decline", "cancel"])
    async def test_decline_cancel_raise(self, action):
        ctx = make_ctx()
        ctx.session.elicit_form.return_value = ElicitResult(action=action)
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA)

    @pytest.mark.asyncio
    async def test_incapable_client_raises(self):
        ctx = make_ctx(capable=False)
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA)
        ctx.session.elicit_form.assert_not_called()

    @pytest.mark.asyncio
    async def test_disable_flag_does_not_short_circuit(self, cfg):
        cfg.server.disable_elicitation = True
        ctx = make_ctx()
        ctx.session.elicit_form.return_value = ElicitResult(
            action="accept", content={"env": "prod"}
        )
        out = await collect_input(ctx, message="m", schema=SCHEMA)
        assert out.values == {"env": "prod"}
        ctx.session.elicit_form.assert_called_once()

    @pytest.mark.asyncio
    async def test_disable_flag_modern_still_asks(self, cfg):
        cfg.server.disable_elicitation = True
        ctx = make_ctx(modern=True)
        out = await collect_input(ctx, message="m", schema=SCHEMA)
        assert isinstance(out, InputRequiredResult)


class TestCollectInputModern:
    @pytest.mark.asyncio
    async def test_first_round(self):
        ctx = make_ctx(modern=True)
        out = await collect_input(ctx, message="m", schema=SCHEMA, required=["env"])
        assert isinstance(out, InputRequiredResult)
        assert "input" in out.input_requests
        assert out.request_state is not None
        schema = out.input_requests["input"].params.requested_schema
        assert schema["required"] == ["env"]
        assert set(schema["properties"]) == set(SCHEMA)
        ctx.elicit.assert_not_called()

    @pytest.mark.asyncio
    async def test_valid_answer_multi_field(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = COLLECT_MARKER
        ctx.input_responses = {
            "input": ElicitResult(
                action="accept", content={"env": "prod", "count": 3, "dry_run": False}
            )
        }
        out = await collect_input(ctx, message="m", schema=SCHEMA, required=["env"])
        assert out.values == {"env": "prod", "count": 3, "dry_run": False}

    @pytest.mark.asyncio
    async def test_forged_answer_without_state_raises(self):
        ctx = make_ctx(modern=True)
        ctx.input_responses = {
            "input": ElicitResult(action="accept", content={"env": "prod"})
        }
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "answer",
        [
            ElicitResult(action="decline"),
            ElicitResult(action="cancel"),
            ElicitResult(action="accept", content=None),
            ElicitResult(action="accept", content={"count": 1}),  # missing required
            ElicitResult(action="accept", content={"env": "staging"}),  # enum
            ElicitResult(action="accept", content={"env": 5}),  # type
            ElicitResult(action="accept", content={"env": "dev", "count": "1"}),
            ElicitResult(action="accept", content={"env": "dev", "count": True}),
            ElicitResult(action="accept", content={"env": "dev", "dry_run": "yes"}),
            ElicitResult(action="accept", content={"env": "dev", "extra": 1}),
            None,
        ],
    )
    async def test_invalid_answers_raise(self, answer):
        ctx = make_ctx(modern=True)
        ctx.request_state = COLLECT_MARKER
        ctx.input_responses = {"input": answer}
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA, required=["env"])


def _accept(content):
    # model_construct skips the SDK's content-type validation so tests can
    # also exercise values the SDK model would never let a client send
    # (for example a list of ints); the helper must still refuse them.
    return ElicitResult.model_construct(action="accept", content=content)


class TestHardening:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("prop", "value"),
        [
            ({"type": "string", "enum": ["1"]}, True),
            ({"type": "string", "enum": ["0"]}, False),
            ({"type": "string", "enum": ["a"]}, 1),
            ({"type": "boolean"}, 1),
            ({"type": "number"}, float("nan")),
            ({"type": "number"}, math.inf),
            ({"type": "number"}, True),
            ({"type": "integer"}, True),
            ({"type": "integer"}, 3.0),
            ({"type": "string"}, True),
        ],
    )
    async def test_bad_values_refused(self, prop, value):
        ctx = make_ctx(modern=True)
        ctx.request_state = COLLECT_MARKER
        ctx.input_responses = {"input": _accept({"v": value})}
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema={"v": prop})

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "prop", [{}, {"type": "array"}, {"type": "object"}, {"type": None}, "x"]
    )
    @pytest.mark.parametrize("modern", [False, True])
    async def test_unsupported_schema_type_refused(self, prop, modern):
        ctx = make_ctx(modern=modern)
        ctx.request_state = _state_marker("collect", "input")
        ctx.input_responses = {"input": _accept({"v": "x"})}
        ctx.session.elicit_form.return_value = _accept({"v": "x"})
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema={"v": prop})

    @pytest.mark.asyncio
    async def test_non_dict_input_responses_refused(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = ["confirm"]
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="m")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("action", ["ACCEPT", "Accept", " accept", "accepted", ""])
    async def test_action_must_be_literal_accept(self, action):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        answer = MagicMock()
        answer.action = action
        answer.content = {"confirm": True}
        ctx.input_responses = {"confirm": answer}
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="m")

    @pytest.mark.asyncio
    async def test_no_back_channel_confirm(self):
        ctx = make_ctx()
        ctx.elicit.side_effect = NoBackChannelError("elicitation/create")
        with pytest.raises(AuthorizationException) as exc:
            await require_confirmation(ctx, message="m")
        assert "elicitation/create" not in str(exc.value)
        assert "DISABLE_ELICITATION" not in str(exc.value)

    @pytest.mark.asyncio
    async def test_no_back_channel_collect(self):
        ctx = make_ctx()
        ctx.session.elicit_form.side_effect = NoBackChannelError("x")
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA)


class TestRefusalContext:
    @pytest.mark.asyncio
    async def test_default_has_no_parentheses(self):
        ctx = make_ctx()
        ctx.elicit.return_value = DeclinedElicitation()
        with pytest.raises(AuthorizationException) as exc:
            await require_confirmation(ctx, message="m")
        assert (
            str(exc.value) == "request refused: the operator did not grant the request"
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("modern", [False, True])
    async def test_context_appended_confirm(self, modern):
        ctx = make_ctx(modern=modern)
        ctx.elicit.return_value = AcceptedElicitation(data=False)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = {"confirm": _accept({"confirm": False})}
        with pytest.raises(AuthorizationException) as exc:
            await require_confirmation(ctx, message="m", refusal_context="why")
        assert str(exc.value).endswith("(why)")

    @pytest.mark.asyncio
    async def test_context_appended_on_forged_state_and_collect(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = "forged"
        ctx.input_responses = {"input": _accept({"env": "dev"})}
        with pytest.raises(AuthorizationException) as exc:
            await collect_input(ctx, message="m", schema=SCHEMA, refusal_context="why")
        assert str(exc.value).endswith("(why)")

    @pytest.mark.asyncio
    async def test_incapable_message_is_neutral(self):
        ctx = make_ctx(capable=False)
        with pytest.raises(AuthorizationException) as exc:
            await collect_input(ctx, message="m", schema=SCHEMA)
        assert "elicitation prompts" in str(exc.value)
        assert "confirmation" not in str(exc.value)
        assert "DISABLE_ELICITATION" not in str(exc.value)


class TestDisableFlagScope:
    @pytest.mark.asyncio
    async def test_flag_short_circuits_only_confirmation(self, cfg):
        cfg.server.disable_elicitation = True
        ctx = make_ctx()
        assert await require_confirmation(ctx, message="m") is None
        ctx.elicit.assert_not_called()
        ctx.session.elicit_form.return_value = _accept({"env": "dev"})
        out = await collect_input(ctx, message="m", schema=SCHEMA)
        assert out.values == {"env": "dev"}
        ctx.session.elicit_form.assert_called_once()


class TestMarker:
    def test_marker_is_a_plain_discriminator(self):
        assert CONFIRM_MARKER == "itential-mcp:elicitation:v1:confirm:confirm"
        assert COLLECT_MARKER == "itential-mcp:elicitation:v1:collect:input"
        assert _state_marker("confirm", "k") != _state_marker("collect", "k")
        assert _state_marker("confirm", "a") != _state_marker("confirm", "b")

    @pytest.mark.asyncio
    async def test_round_one_issues_marker_and_it_round_trips(self):
        ctx = make_ctx(modern=True)
        first = await require_confirmation(ctx, message="m")
        assert first.request_state == CONFIRM_MARKER
        ctx.request_state = first.request_state
        ctx.input_responses = {"confirm": _accept({"confirm": True})}
        assert await require_confirmation(ctx, message="m") is None

    @pytest.mark.asyncio
    async def test_confirm_state_refused_for_collect(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = {"input": _accept({"env": "dev"})}
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA)

    @pytest.mark.asyncio
    async def test_marker_for_other_key_refused(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = _state_marker("collect", "other")
        ctx.input_responses = {"input": _accept({"env": "dev"})}
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("state", [None, 5, b"x", ["a"], "", COLLECT_MARKER + "x"])
    async def test_missing_or_bad_state_fails_closed(self, state):
        ctx = make_ctx(modern=True)
        ctx.request_state = state
        ctx.input_responses = {"confirm": _accept({"confirm": True})}
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="m")

    @pytest.mark.parametrize("func", [require_confirmation, collect_input])
    def test_signature_has_no_tool_or_binding(self, func):
        params = inspect.signature(func).parameters
        assert "tool" not in params
        assert "binding" not in params
        assert params["refusal_context"].kind is inspect.Parameter.KEYWORD_ONLY

    @pytest.mark.asyncio
    async def test_tool_and_binding_keywords_rejected(self):
        ctx = make_ctx(modern=True)
        with pytest.raises(TypeError):
            await require_confirmation(ctx, message="m", tool="t")  # type: ignore[call-arg]
        with pytest.raises(TypeError):
            await collect_input(ctx, message="m", schema=SCHEMA, binding={})  # type: ignore[call-arg]


class TestCapabilityCheck:
    """Modern era: no round is emitted to a client that did not declare it."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "capabilities",
        [
            None,
            ClientCapabilities(),
            ClientCapabilities(
                elicitation=ElicitationCapability(url=UrlElicitationCapability())
            ),
            "malformed",
            object(),
        ],
    )
    @pytest.mark.parametrize("which", ["confirm", "collect"])
    async def test_undeclared_refused_without_round(self, capabilities, which):
        ctx = make_ctx(modern=True, capabilities=capabilities)
        with pytest.raises(AuthorizationException) as exc:
            if which == "confirm":
                await require_confirmation(ctx, message="m", refusal_context="why")
            else:
                await collect_input(
                    ctx, message="m", schema=SCHEMA, refusal_context="why"
                )
        text = str(exc.value)
        assert "does not support elicitation prompts" in text
        assert text.endswith("(why)")
        assert "DISABLE_ELICITATION" not in text
        ctx.elicit.assert_not_called()

    @pytest.mark.asyncio
    async def test_unreadable_capabilities_fail_closed(self):
        ctx = make_ctx(modern=True)
        type(ctx.session).client_capabilities = property(
            lambda self: (_ for _ in ()).throw(RuntimeError("no session"))
        )
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="m")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "elicitation",
        [
            ElicitationCapability(),  # empty object == form only
            ElicitationCapability(form=FormElicitationCapability()),
            ElicitationCapability(
                form=FormElicitationCapability(), url=UrlElicitationCapability()
            ),
        ],
    )
    async def test_declared_accepted(self, elicitation):
        ctx = make_ctx(
            modern=True, capabilities=ClientCapabilities(elicitation=elicitation)
        )
        first = await require_confirmation(ctx, message="m")
        assert isinstance(first, InputRequiredResult)
        second = await collect_input(ctx, message="m", schema=SCHEMA)
        assert isinstance(second, InputRequiredResult)

    @pytest.mark.asyncio
    async def test_check_also_applies_to_the_answer_round(self):
        ctx = make_ctx(modern=True, capabilities=None)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = {"confirm": _accept({"confirm": True})}
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="m")

    @pytest.mark.asyncio
    async def test_disable_flag_skips_prompt_even_for_non_declaring_client(self, cfg):
        cfg.server.disable_elicitation = True
        ctx = make_ctx(modern=True, capabilities=None)
        assert await require_confirmation(ctx, message="m") is None

    @pytest.mark.asyncio
    async def test_disable_flag_does_not_excuse_collect(self, cfg):
        cfg.server.disable_elicitation = True
        ctx = make_ctx(modern=True, capabilities=None)
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA)

    @pytest.mark.asyncio
    async def test_handshake_era_unchanged(self):
        # Handshake gating still goes through check_client_capability only.
        ctx = make_ctx(modern=False, capable=True, capabilities=None)
        ctx.session.elicit_form.return_value = _accept({"env": "dev"})
        out = await collect_input(ctx, message="m", schema=SCHEMA)
        assert out.values == {"env": "dev"}


def _collect_ctx(answer_content):
    ctx = make_ctx(modern=True)
    ctx.request_state = COLLECT_MARKER
    ctx.input_responses = {"input": _accept(answer_content)}
    return ctx


async def _run(prop, value):
    ctx = _collect_ctx({"v": value})
    out = await collect_input(ctx, message="m", schema={"v": prop})
    return out.values["v"]


class TestSchemaContractAccept:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("prop", "value"),
        [
            ({"type": "string"}, ""),
            ({"type": "string", "minLength": 2, "maxLength": 3}, "ab"),
            ({"type": "string", "minLength": 2, "maxLength": 3}, "abc"),
            ({"type": "string", "format": "date"}, "2024-02-29"),
            ({"type": "string", "format": "date-time"}, "2024-02-29T23:59:59Z"),
            ({"type": "string", "format": "date-time"}, "2024-02-29t01:02:03.5+05:30"),
            ({"type": "integer", "minimum": 1, "maximum": 3}, 1),
            ({"type": "integer", "minimum": 1, "maximum": 3}, 3),
            ({"type": "number", "minimum": 0.5, "maximum": 1.5}, 1),
            ({"type": "number", "minimum": 0.5, "maximum": 1.5}, 1.25),
            ({"type": "boolean"}, False),
            ({"type": "boolean", "default": True}, False),
            ({"type": "string", "enum": ["a", "b"], "enumNames": ["A", "B"]}, "b"),
            (
                {
                    "type": "string",
                    "oneOf": [
                        {"const": "x", "title": "X"},
                        {"const": "y", "title": "Y"},
                    ],
                },
                "y",
            ),
            (
                {
                    "type": "array",
                    "items": {"type": "string", "enum": ["a", "b", "c"]},
                    "minItems": 1,
                    "maxItems": 2,
                },
                ["a", "c"],
            ),
            (
                {
                    "type": "array",
                    "items": {
                        "anyOf": [
                            {"const": "x", "title": "X"},
                            {"const": "y", "title": "Y"},
                        ]
                    },
                    "default": ["x"],
                },
                ["y"],
            ),
            ({"type": "array", "items": {"type": "string", "enum": ["a"]}}, []),
        ],
    )
    async def test_accepts(self, prop, value):
        assert await _run(prop, value) == value


class TestSchemaContractReject:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("prop", "value"),
        [
            ({"type": "string", "minLength": 2}, "a"),
            ({"type": "string", "maxLength": 2}, "abc"),
            ({"type": "string", "format": "date"}, "2023-02-29"),
            ({"type": "string", "format": "date"}, "20240229"),
            ({"type": "string", "format": "date"}, "2024-W09-4"),
            ({"type": "string", "format": "date"}, "٢٠٢٤-02-29"),
            ({"type": "string", "format": "date-time"}, "2024-02-29T10:00:00"),
            ({"type": "string", "format": "date-time"}, "2024-02-29 10:00:00Z"),
            ({"type": "string", "format": "date-time"}, "2024-02-29T24:00:00Z"),
            ({"type": "string", "format": "date-time"}, "2024-02-29T10:60:00Z"),
            ({"type": "string", "format": "date-time"}, "2024-02-29T10:00:00+24:00"),
            ({"type": "string", "format": "date-time"}, "2024-13-29T10:00:00Z"),
            ({"type": "integer", "minimum": 1}, 0),
            ({"type": "integer", "maximum": 3}, 4),
            ({"type": "number", "minimum": 0.5}, 0.4),
            ({"type": "number", "maximum": 1.5}, 1.6),
            ({"type": "string", "enum": ["a"]}, "b"),
            ({"type": "string", "enum": ["a"]}, None),
            ({"type": "integer"}, None),
            ({"type": "boolean"}, None),
            (
                {
                    "type": "string",
                    "oneOf": [{"const": "x", "title": "X"}],
                },
                "X",
            ),
            (
                {
                    "type": "array",
                    "items": {"type": "string", "enum": ["a", "b"]},
                    "minItems": 2,
                },
                ["a"],
            ),
            (
                {
                    "type": "array",
                    "items": {"type": "string", "enum": ["a", "b"]},
                    "maxItems": 1,
                },
                ["a", "b"],
            ),
            ({"type": "array", "items": {"type": "string", "enum": ["a", "b"]}}, ["c"]),
            (
                {"type": "array", "items": {"type": "string", "enum": ["a", "b"]}},
                ["a", "a"],
            ),
            ({"type": "array", "items": {"type": "string", "enum": ["a"]}}, "a"),
            ({"type": "array", "items": {"type": "string", "enum": ["a"]}}, [1]),
            ({"type": "array", "items": {"type": "string", "enum": ["a"]}}, [True]),
            ({"type": "array", "items": {"type": "string", "enum": ["a"]}}, None),
        ],
    )
    async def test_rejects(self, prop, value):
        with pytest.raises(AuthorizationException):
            await _run(prop, value)

    @pytest.mark.asyncio
    async def test_unknown_key_and_missing_required_refused(self):
        ctx = _collect_ctx({"v": "a", "extra": "b"})
        with pytest.raises(AuthorizationException):
            await collect_input(
                ctx, message="m", schema={"v": {"type": "string"}}, required=["v"]
            )
        ctx = _collect_ctx({})
        with pytest.raises(AuthorizationException):
            await collect_input(
                ctx, message="m", schema={"v": {"type": "string"}}, required=["v"]
            )

    @pytest.mark.asyncio
    async def test_boolean_default_is_not_a_substitute_answer(self):
        ctx = _collect_ctx({})
        with pytest.raises(AuthorizationException):
            await collect_input(
                ctx,
                message="m",
                schema={"v": {"type": "boolean", "default": True}},
                required=["v"],
            )


BUILD_REJECTS = [
    {},
    {"type": "object"},
    {"type": "null"},
    {"type": ["string", "null"]},
    {"type": "string", "pattern": "^a+$"},
    {"type": "string", "format": "uuid"},
    {"type": "string", "format": "email"},
    {"type": "string", "format": "uri"},
    {"type": "integer", "minimum": 10**400},
    {"type": "number", "maximum": 10**400},
    {"type": "number", "minimum": -(10**400)},
    {"type": "number", "minimum": math.nan},
    {"type": "number", "maximum": -math.inf},
    {"type": "string", "format": "email", "enum": ["a@b.co"]},
    {"type": "string", "minLength": -1},
    {"type": "string", "minLength": True},
    {"type": "string", "minLength": 3, "maxLength": 2},
    {"type": "string", "minLength": 1.5},
    {"type": "string", "default": 5},
    {"type": "string", "title": 5},
    {"type": "string", "unexpected": 1},
    {"type": "integer", "minimum": "1"},
    {"type": "integer", "minimum": True},
    {"type": "integer", "minimum": math.inf},
    {"type": "integer", "minimum": 3, "maximum": 2},
    {"type": "integer", "minLength": 1},
    {"type": "integer", "enum": [1]},
    {"type": "integer", "default": 1.5},
    {"type": "number", "default": 2, "maximum": 1},
    {"type": "boolean", "enum": [True]},
    {"type": "boolean", "default": "yes"},
    {"type": "boolean", "minimum": 0},
    {"type": "string", "enum": []},
    {"type": "string", "enum": 5},
    {"type": "string", "enum": [1, 2]},
    {"type": "string", "enum": ["a", "a"]},
    {"type": "string", "enum": ["a"], "enumNames": ["A", "B"]},
    {"type": "string", "enum": ["a"], "enumNames": [1]},
    {"type": "string", "enum": ["a"], "enumNames": "A"},
    {"type": "string", "enum": ["a"], "default": "b"},
    {"type": "string", "enum": ["a"], "oneOf": [{"const": "a", "title": "A"}]},
    {"type": "string", "oneOf": []},
    {"type": "string", "oneOf": [{"const": "a"}]},
    {"type": "string", "oneOf": [{"const": 1, "title": "A"}]},
    {"type": "string", "oneOf": [{"const": "a", "title": "A", "x": 1}]},
    {"type": "string", "oneOf": ["a"]},
    {"type": "string", "oneOf": [{"const": "a", "title": 1}]},
    {"type": "array"},
    {"type": "array", "items": "string"},
    {"type": "array", "items": {"type": "integer"}},
    {"type": "array", "items": {"type": "string"}},
    {"type": "array", "items": {"type": "string", "enum": []}},
    {"type": "array", "items": {"type": "string", "enum": [1]}},
    {"type": "array", "items": {"type": "string", "enum": ["a"], "pattern": "a"}},
    {"type": "array", "items": {"anyOf": []}},
    {"type": "array", "items": {"anyOf": [{"const": "a"}]}},
    {"type": "array", "items": {"anyOf": [{"const": "a", "title": "A"}], "x": 1}},
    {"type": "array", "items": {"type": "string", "enum": ["a"]}, "uniqueItems": True},
    {"type": "array", "items": {"type": "string", "enum": ["a"]}, "minItems": -1},
    {"type": "array", "items": {"type": "string", "enum": ["a"]}, "maxItems": "1"},
    {
        "type": "array",
        "items": {"type": "string", "enum": ["a"]},
        "minItems": 2,
        "maxItems": 1,
    },
    {"type": "array", "items": {"type": "string", "enum": ["a"]}, "default": ["b"]},
    {"type": "array", "items": {"type": "string", "enum": ["a"]}, "default": "a"},
    "string",
    None,
]


class TestSchemaBuildTimeRejection:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("modern", [False, True])
    @pytest.mark.parametrize("prop", BUILD_REJECTS)
    async def test_out_of_subset_refused_before_any_prompt(self, prop, modern):
        ctx = make_ctx(modern=modern)
        with pytest.raises(AuthorizationException) as exc:
            await collect_input(ctx, message="m", schema={"v": prop})
        assert "schema is not supported" in str(exc.value)
        ctx.elicit.assert_not_called()
        ctx.session.elicit_form.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("schema", "required"),
        [
            ({}, []),
            ({"v": {"type": "string"}}, ["missing"]),
            ({"v": {"type": "string"}}, [1]),
            ({1: {"type": "string"}}, []),
        ],
    )
    async def test_bad_schema_shape_refused(self, schema, required):
        ctx = make_ctx(modern=True)
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=schema, required=required)

    @pytest.mark.asyncio
    async def test_non_mapping_schema_refused(self):
        ctx = make_ctx(modern=True)
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=["x"])  # type: ignore[arg-type]

    @pytest.mark.asyncio
    async def test_round_one_emits_validated_schema_unchanged(self):
        prop = {
            "type": "array",
            "title": "T",
            "items": {"type": "string", "enum": ["a", "b"]},
            "minItems": 1,
        }
        ctx = make_ctx(modern=True)
        out = await collect_input(ctx, message="m", schema={"v": prop})
        sent = out.input_requests["input"].params.requested_schema
        assert sent["properties"]["v"] == prop


class TestNumericOverflow:
    """Huge ints must be refused, never leak an OverflowError."""

    HUGE = 10**400

    @pytest.mark.asyncio
    @pytest.mark.parametrize("kind", ["integer", "number"])
    @pytest.mark.parametrize("sign", [1, -1])
    async def test_huge_answer_with_bound_refused_generically(self, kind, sign):
        value = sign * self.HUGE
        prop = {"type": kind, "minimum": -5, "maximum": 5}
        with pytest.raises(AuthorizationException) as exc:
            await _run(prop, value)
        assert str(value)[:20] not in str(exc.value)
        expected = "allowed constraints" if kind == "integer" else "wrong type"
        assert expected in str(exc.value)

    @pytest.mark.asyncio
    async def test_huge_answer_for_number_is_wrong_type(self):
        with pytest.raises(AuthorizationException) as exc:
            await _run({"type": "number"}, self.HUGE)
        assert "wrong type" in str(exc.value)
        assert "1000000" not in str(exc.value)

    @pytest.mark.asyncio
    async def test_huge_answer_for_unbounded_integer_is_a_valid_int(self):
        assert await _run({"type": "integer"}, self.HUGE) == self.HUGE

    @pytest.mark.asyncio
    @pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan, True])
    async def test_non_finite_and_bool_answers_refused(self, value):
        with pytest.raises(AuthorizationException):
            await _run({"type": "number"}, value)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("modern", [False, True])
    @pytest.mark.parametrize("bound", ["minimum", "maximum"])
    async def test_huge_bound_refused_at_build_time(self, bound, modern):
        ctx = make_ctx(modern=modern)
        with pytest.raises(AuthorizationException) as exc:
            await collect_input(
                ctx, message="m", schema={"v": {"type": "number", bound: self.HUGE}}
            )
        assert "schema is not supported" in str(exc.value)
        ctx.session.elicit_form.assert_not_called()

    @pytest.mark.asyncio
    async def test_huge_default_refused_at_build_time(self):
        ctx = make_ctx(modern=True)
        with pytest.raises(AuthorizationException):
            await collect_input(
                ctx,
                message="m",
                schema={"v": {"type": "number", "default": self.HUGE}},
            )
