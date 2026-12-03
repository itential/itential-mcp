# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Unit tests for the reusable elicitation helper.

These tests use a mocked Context. They cannot prove that the FastMCP boundary
seals/unseals request_state on the wire, that a real client cannot forge it,
that ctx.elicit raises on the modern era, that a union output schema stays
``type: object`` on both eras, or that disable_elicitation resolves through
real config precedence. Those are covered by integration testing.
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
from mcp.types import ElicitResult, InputRequiredResult

from itential_mcp.core.exceptions import AuthorizationException
from itential_mcp.utilities.elicitation import (
    _in_enum,
    CollectedInput,
    _state_marker,
    collect_input,
    require_confirmation,
)

CONFIRM_MARKER = _state_marker("confirm", "confirm", tool="t")
COLLECT_MARKER = _state_marker("collect", "input", tool="t")

SCHEMA = {
    "env": {"type": "string", "enum": ["dev", "prod"]},
    "count": {"type": "integer"},
    "dry_run": {"type": "boolean"},
}


def make_ctx(*, modern: bool = False, capable: bool = True) -> MagicMock:
    ctx = AsyncMock(spec=Context)
    ctx.request_context.protocol_version = "2026-07-28" if modern else "2025-11-25"
    ctx.session = MagicMock()
    ctx.session.check_client_capability = MagicMock(return_value=capable)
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
        assert await require_confirmation(ctx, message="ok?", tool="t") is None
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
            await require_confirmation(ctx, message="ok?", tool="t")
        assert "DISABLE_ELICITATION" not in str(exc.value)

    @pytest.mark.asyncio
    async def test_incapable_client_raises_without_elicit(self):
        ctx = make_ctx(capable=False)
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="ok?", tool="t")
        ctx.elicit.assert_not_called()


class TestRequireConfirmationDisabled:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("modern", [False, True])
    async def test_disable_flag_returns_none(self, cfg, modern):
        cfg.server.disable_elicitation = True
        ctx = make_ctx(modern=modern)
        assert await require_confirmation(ctx, message="ok?", tool="t") is None
        ctx.elicit.assert_not_called()
        ctx.session.check_client_capability.assert_not_called()


class TestRequireConfirmationModern:
    @pytest.mark.asyncio
    async def test_first_round(self):
        ctx = make_ctx(modern=True)
        result = await require_confirmation(
            ctx, message="ok?", title="T", description="D", tool="t"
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
        assert await require_confirmation(ctx, message="ok?", tool="t") is None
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
            await require_confirmation(ctx, message="ok?", tool="t")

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
            await require_confirmation(ctx, message="ok?", tool="t")

    @pytest.mark.asyncio
    async def test_empty_responses_raise(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = {}
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="ok?", tool="t")

    @pytest.mark.asyncio
    async def test_wrong_key_raises(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = {
            "nope": ElicitResult(action="accept", content={"confirm": True})
        }
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="ok?", tool="t")

    @pytest.mark.asyncio
    async def test_valid_state_without_answer_reasks(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        result = await require_confirmation(ctx, message="ok?", tool="t")
        assert isinstance(result, InputRequiredResult)

    @pytest.mark.asyncio
    async def test_collect_state_not_accepted_for_confirm(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = COLLECT_MARKER
        ctx.input_responses = {
            "confirm": ElicitResult(action="accept", content={"confirm": True})
        }
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="ok?", tool="t")


class TestCollectInputHandshake:
    @pytest.mark.asyncio
    async def test_accept(self):
        ctx = make_ctx()
        ctx.session.elicit_form.return_value = ElicitResult(
            action="accept", content={"env": "dev", "count": 2, "dry_run": True}
        )
        out = await collect_input(
            ctx, message="m", schema=SCHEMA, required=["env"], tool="t"
        )
        assert isinstance(out, CollectedInput)
        assert out.values == {"env": "dev", "count": 2, "dry_run": True}
        ctx.elicit.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("action", ["decline", "cancel"])
    async def test_decline_cancel_raise(self, action):
        ctx = make_ctx()
        ctx.session.elicit_form.return_value = ElicitResult(action=action)
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA, tool="t")

    @pytest.mark.asyncio
    async def test_incapable_client_raises(self):
        ctx = make_ctx(capable=False)
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA, tool="t")
        ctx.session.elicit_form.assert_not_called()

    @pytest.mark.asyncio
    async def test_disable_flag_does_not_short_circuit(self, cfg):
        cfg.server.disable_elicitation = True
        ctx = make_ctx()
        ctx.session.elicit_form.return_value = ElicitResult(
            action="accept", content={"env": "prod"}
        )
        out = await collect_input(ctx, message="m", schema=SCHEMA, tool="t")
        assert out.values == {"env": "prod"}
        ctx.session.elicit_form.assert_called_once()

    @pytest.mark.asyncio
    async def test_disable_flag_modern_still_asks(self, cfg):
        cfg.server.disable_elicitation = True
        ctx = make_ctx(modern=True)
        out = await collect_input(ctx, message="m", schema=SCHEMA, tool="t")
        assert isinstance(out, InputRequiredResult)


class TestCollectInputModern:
    @pytest.mark.asyncio
    async def test_first_round(self):
        ctx = make_ctx(modern=True)
        out = await collect_input(
            ctx, message="m", schema=SCHEMA, required=["env"], tool="t"
        )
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
        out = await collect_input(
            ctx, message="m", schema=SCHEMA, required=["env"], tool="t"
        )
        assert out.values == {"env": "prod", "count": 3, "dry_run": False}

    @pytest.mark.asyncio
    async def test_forged_answer_without_state_raises(self):
        ctx = make_ctx(modern=True)
        ctx.input_responses = {
            "input": ElicitResult(action="accept", content={"env": "prod"})
        }
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA, tool="t")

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
            await collect_input(
                ctx, message="m", schema=SCHEMA, required=["env"], tool="t"
            )


def _accept(content):
    return ElicitResult(action="accept", content=content)


class TestBinding:
    @pytest.mark.asyncio
    async def test_marker_depends_on_binding_and_tool(self):
        a = _state_marker("confirm", "confirm", tool="t", binding={"c": "A"})
        assert a == _state_marker("confirm", "confirm", tool="t", binding={"c": "A"})
        assert a != _state_marker("confirm", "confirm", tool="t", binding={"c": "B"})
        assert a != _state_marker("confirm", "confirm", tool="u", binding={"c": "A"})
        assert _state_marker("confirm", "confirm", tool="t") == _state_marker(
            "confirm", "confirm", binding={}, tool="t"
        )

    @pytest.mark.asyncio
    async def test_round_one_issues_bound_state_and_same_binding_succeeds(self):
        ctx = make_ctx(modern=True)
        first = await require_confirmation(
            ctx, message="m", tool="t", binding={"cluster_id": "A"}
        )
        assert isinstance(first, InputRequiredResult)
        ctx.request_state = first.request_state
        ctx.input_responses = {"confirm": _accept({"confirm": True})}
        assert (
            await require_confirmation(
                ctx, message="m", tool="t", binding={"cluster_id": "A"}
            )
            is None
        )

    @pytest.mark.asyncio
    async def test_state_for_cluster_a_refused_for_cluster_b(self):
        ctx = make_ctx(modern=True)
        first = await require_confirmation(
            ctx, message="m", tool="t", binding={"cluster_id": "A"}
        )
        ctx.request_state = first.request_state
        ctx.input_responses = {"confirm": _accept({"confirm": True})}
        with pytest.raises(AuthorizationException):
            await require_confirmation(
                ctx, message="m", tool="t", binding={"cluster_id": "B"}
            )

    @pytest.mark.asyncio
    async def test_state_for_other_tool_refused(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = _state_marker(
            "confirm", "confirm", tool="other", binding={"cluster_id": "A"}
        )
        ctx.input_responses = {"confirm": _accept({"confirm": True})}
        with pytest.raises(AuthorizationException):
            await require_confirmation(
                ctx, message="m", tool="t", binding={"cluster_id": "A"}
            )

    @pytest.mark.asyncio
    async def test_unbound_state_refused_for_bound_call(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = {"confirm": _accept({"confirm": True})}
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="m", binding={"c": "A"}, tool="t")

    @pytest.mark.asyncio
    async def test_collect_binding(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = _state_marker(
            "collect", "input", binding={"c": "A"}, tool="t"
        )
        ctx.input_responses = {"input": _accept({"env": "dev"})}
        out = await collect_input(
            ctx, message="m", schema=SCHEMA, binding={"c": "A"}, tool="t"
        )
        assert out.values == {"env": "dev"}
        with pytest.raises(AuthorizationException):
            await collect_input(
                ctx, message="m", schema=SCHEMA, binding={"c": "B"}, tool="t"
            )


class TestHardening:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("prop", "value"),
        [
            ({"type": "integer", "enum": [1]}, True),
            ({"type": "integer", "enum": [0]}, False),
            ({"type": "boolean", "enum": [True]}, 1),
            ({"type": "number", "enum": [1.5]}, 2.5),
            ({"type": "number"}, float("nan")),
            ({"type": "number"}, math.inf),
            ({"type": "number"}, True),
        ],
    )
    async def test_bad_values_refused(self, prop, value):
        ctx = make_ctx(modern=True)
        ctx.request_state = COLLECT_MARKER
        ctx.input_responses = {"input": _accept({"v": value})}
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema={"v": prop}, tool="t")

    @pytest.mark.asyncio
    async def test_enum_exact_member_accepted(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = COLLECT_MARKER
        ctx.input_responses = {"input": _accept({"v": 1})}
        out = await collect_input(
            ctx, message="m", schema={"v": {"type": "integer", "enum": [1]}}, tool="t"
        )
        assert out.values == {"v": 1}

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "prop", [{}, {"type": "array"}, {"type": "object"}, {"type": None}, "x"]
    )
    @pytest.mark.parametrize("modern", [False, True])
    async def test_unsupported_schema_type_refused(self, prop, modern):
        ctx = make_ctx(modern=modern)
        ctx.request_state = _state_marker("collect", "input", tool="t")
        ctx.input_responses = {"input": _accept({"v": "x"})}
        ctx.session.elicit_form.return_value = _accept({"v": "x"})
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema={"v": prop}, tool="t")

    @pytest.mark.asyncio
    async def test_non_dict_input_responses_refused(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = CONFIRM_MARKER
        ctx.input_responses = ["confirm"]
        with pytest.raises(AuthorizationException):
            await require_confirmation(ctx, message="m", tool="t")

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
            await require_confirmation(ctx, message="m", tool="t")

    @pytest.mark.asyncio
    async def test_no_back_channel_confirm(self):
        ctx = make_ctx()
        ctx.elicit.side_effect = NoBackChannelError("elicitation/create")
        with pytest.raises(AuthorizationException) as exc:
            await require_confirmation(ctx, message="m", tool="t")
        assert "elicitation/create" not in str(exc.value)
        assert "DISABLE_ELICITATION" not in str(exc.value)

    @pytest.mark.asyncio
    async def test_no_back_channel_collect(self):
        ctx = make_ctx()
        ctx.session.elicit_form.side_effect = NoBackChannelError("x")
        with pytest.raises(AuthorizationException):
            await collect_input(ctx, message="m", schema=SCHEMA, tool="t")


class TestRefusalContext:
    @pytest.mark.asyncio
    async def test_default_has_no_parentheses(self):
        ctx = make_ctx()
        ctx.elicit.return_value = DeclinedElicitation()
        with pytest.raises(AuthorizationException) as exc:
            await require_confirmation(ctx, message="m", tool="t")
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
            await require_confirmation(
                ctx, message="m", refusal_context="why", tool="t"
            )
        assert str(exc.value).endswith("(why)")

    @pytest.mark.asyncio
    async def test_context_appended_on_forged_state_and_collect(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = "forged"
        ctx.input_responses = {"input": _accept({"env": "dev"})}
        with pytest.raises(AuthorizationException) as exc:
            await collect_input(
                ctx, message="m", schema=SCHEMA, refusal_context="why", tool="t"
            )
        assert str(exc.value).endswith("(why)")

    @pytest.mark.asyncio
    async def test_incapable_message_is_neutral(self):
        ctx = make_ctx(capable=False)
        with pytest.raises(AuthorizationException) as exc:
            await collect_input(ctx, message="m", schema=SCHEMA, tool="t")
        assert "elicitation prompts" in str(exc.value)
        assert "confirmation" not in str(exc.value)
        assert "DISABLE_ELICITATION" not in str(exc.value)


class TestDisableFlagScope:
    @pytest.mark.asyncio
    async def test_flag_short_circuits_only_confirmation(self, cfg):
        cfg.server.disable_elicitation = True
        ctx = make_ctx()
        assert (
            await require_confirmation(ctx, message="m", binding={"c": "A"}, tool="t")
            is None
        )
        ctx.elicit.assert_not_called()
        ctx.session.elicit_form.return_value = _accept({"env": "dev"})
        out = await collect_input(ctx, message="m", schema=SCHEMA, tool="t")
        assert out.values == {"env": "dev"}
        ctx.session.elicit_form.assert_called_once()


class TestRequiredToolAndRobustness:
    @pytest.mark.parametrize("func", [require_confirmation, collect_input])
    def test_tool_is_required_keyword_only(self, func):
        param = inspect.signature(func).parameters["tool"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY
        assert param.default is inspect.Parameter.empty

    @pytest.mark.asyncio
    async def test_omitting_tool_is_type_error(self):
        ctx = make_ctx(modern=True)
        with pytest.raises(TypeError):
            await require_confirmation(ctx, message="m")  # type: ignore[call-arg]
        with pytest.raises(TypeError):
            await collect_input(ctx, message="m", schema=SCHEMA)  # type: ignore[call-arg]
        with pytest.raises(TypeError):
            _state_marker("confirm", "confirm")  # type: ignore[call-arg]

    @pytest.mark.asyncio
    async def test_different_tools_same_binding_differ(self):
        ctx = make_ctx(modern=True)
        a = await require_confirmation(
            ctx, message="m", tool="tool_a", binding={"c": "A"}
        )
        b = await require_confirmation(
            ctx, message="m", tool="tool_b", binding={"c": "A"}
        )
        assert a.request_state != b.request_state

    @pytest.mark.asyncio
    async def test_mixed_key_binding_fails_closed_without_leak(self):
        ctx = make_ctx(modern=True)
        with pytest.raises(AuthorizationException) as exc:
            await require_confirmation(
                ctx, message="m", tool="t", binding={1: "SECRETVAL", "a": 2}
            )
        assert not isinstance(exc.value, TypeError)
        assert "SECRETVAL" not in str(exc.value)

    def test_marker_mixed_key_binding_is_authorization_error(self):
        with pytest.raises(AuthorizationException):
            _state_marker("confirm", "confirm", tool="t", binding={1: 1, "a": 2})

    def test_in_enum_non_iterable_is_false(self):
        assert _in_enum(1, 5) is False

    @pytest.mark.asyncio
    async def test_non_iterable_enum_refuses(self):
        ctx = make_ctx(modern=True)
        ctx.request_state = COLLECT_MARKER
        ctx.input_responses = {"input": _accept({"v": 1})}
        with pytest.raises(AuthorizationException):
            await collect_input(
                ctx,
                message="m",
                tool="t",
                schema={"v": {"type": "integer", "enum": 5}},
            )
