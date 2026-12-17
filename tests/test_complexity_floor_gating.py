"""Regression tests for NEXT_TODO Defect 5: tool count discrepancy.

Before the fix, the discover_tools description hardcoded '12 total' even
though the registry has 11 tools and HTTP transport exposes only 7 via
expose_complexity_floor. These tests lock the gating contract so future
registry changes can't silently regress the per-transport counts.
"""

from __future__ import annotations

import re
from unittest.mock import MagicMock

from pixi_task.lean_mcp_interface import LeanMCPInterface


# The expected core+extended set is the durable contract: any addition
# at one of those complexity levels MUST also be reflected here so the
# test forces a deliberate update.
HTTP_EXPOSED = {
    "pixi_run_task",
    "pixi_task_status",
    "pixi_wait",
    "pixi_search",
    "pixi_exec",
    "pixi_list_tasks",
    "pixi_task_exists",
    "pixi_install",
    "pixi_update",
    "pixi_info",
    "pixi_project_status",
    "pixi_list_dependencies",
    "pixi_add_dependency",
    "pixi_remove_dependency",
    "conda_smithy_lint",
    "conda_smithy_rerender",
    "conda_smithy_rerender_result",
    "rattler_build_build",
    "rattler_build_test",
    "rattler_build_result",
}


def _build_interface(floor):
    business = MagicMock()
    return LeanMCPInterface(business, expose_complexity_floor=floor)


def test_http_floor_exposes_exactly_core_and_extended():
    """HTTP transport floor must expose only core+extended tools."""
    iface = _build_interface(["core", "extended"])
    result = iface.dispatch_meta_tool("discover_tools", {})
    names = {t["name"] for t in result["available_tools"]}
    assert names == HTTP_EXPOSED, (
        "HTTP floor surface drifted. Update HTTP_EXPOSED if intentional, "
        f"or fix the registry. Diff: {names ^ HTTP_EXPOSED}"
    )
    assert result["total_tools"] == len(HTTP_EXPOSED)


def test_specialized_tool_blocked_under_http_floor():
    """A specialized tool must error when called via dispatch under the HTTP floor."""
    iface = _build_interface(["core", "extended"])
    # no real specialized tools remain; inject a synthetic one
    iface.tool_registry["_fake_specialized"] = {
        "implementation": lambda: {"ok": True},
        "description": "synthetic specialized tool",
        "domain": "project",
        "complexity": "specialized",
        "schema": {"type": "object", "properties": {}},
        "examples": [{}],
    }
    result = iface.dispatch_meta_tool(
        "execute_tool",
        {"tool_name": "_fake_specialized", "parameters": {}},
    )
    assert result.get("status") == "error"
    assert "not exposed" in result.get("error", "").lower()


def test_specialized_tool_hidden_in_discover_under_http_floor():
    """discover_tools must omit a specialized tool and list it as hidden under the HTTP floor."""
    iface = _build_interface(["core", "extended"])
    # no real specialized tools remain; inject a synthetic one
    iface.tool_registry["_fake_specialized"] = {
        "implementation": lambda: {"ok": True},
        "description": "synthetic specialized tool",
        "domain": "project",
        "complexity": "specialized",
        "schema": {"type": "object", "properties": {}},
        "examples": [{}],
    }
    result = iface.dispatch_meta_tool("discover_tools", {})
    names = {t["name"] for t in result["available_tools"]}
    assert "_fake_specialized" not in names
    assert "_fake_specialized" in result["hidden_tools"]


def test_discover_tools_description_does_not_hardcode_count():
    """Regression: description string must not contain a hardcoded total."""
    src_path = __file__.replace(
        "tests/test_complexity_floor_gating.py",
        "src/pixi_task/http_server.py",
    )
    with open(src_path) as f:
        body = f.read()
    assert not re.search(r"\(\d+ total\)", body), (
        "Hardcoded '(N total)' count found in http_server.py"
    )
    assert "Discover available pixi tools" in body, (
        "Expected new discover_tools description text not found"
    )
