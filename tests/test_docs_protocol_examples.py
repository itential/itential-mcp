# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check that the JSON examples in docs/protocol.md are valid JSON.

Every fenced ``json`` block must parse. Blocks that need ``...`` style elisions
must use placeholder strings so they stay valid JSON, or use a different fence
language (for example ``jsonc``), which this test deliberately skips.
"""

from __future__ import annotations

import json
import pathlib
import re

import pytest

DOC = pathlib.Path(__file__).parent.parent / "docs" / "protocol.md"

_FENCE = re.compile(r"^```json[ \t]*\n(.*?)^```[ \t]*$", re.DOTALL | re.MULTILINE)


def _blocks() -> list[str]:
    return _FENCE.findall(DOC.read_text(encoding="utf-8"))


def test_protocol_doc_has_json_examples() -> None:
    assert len(_blocks()) > 0


@pytest.mark.parametrize("index", range(len(_blocks())))
def test_protocol_doc_json_block_parses(index: int) -> None:
    block = _blocks()[index]

    try:
        json.loads(block)
    except json.JSONDecodeError as exc:
        pytest.fail(f"docs/protocol.md json block {index} is not valid JSON: {exc}")
