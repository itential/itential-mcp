# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
#
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import ast
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent.parent / "src" / "itential_mcp" / "tools"


FORBIDDEN = {"debug", "info", "warning", "error"}


def test_tools_do_not_call_ctx_log_methods() -> None:
    """Tools must use the repo logger, not send ctx log notifications."""
    offenders: list[str] = []
    for path in sorted(TOOLS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in FORBIDDEN
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in {"ctx", "context"}
            ):
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, f"ctx log calls found: {offenders}"
