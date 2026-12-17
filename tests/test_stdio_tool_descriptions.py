"""Issue #45 acceptance: get_tool_spec not-found hint lists only registered tools."""

from __future__ import annotations

from unittest.mock import MagicMock

from pixi_task.lean_mcp_interface import LeanMCPInterface


def test_get_tool_spec_not_found_hint_lists_only_registered_tools():
    iface = LeanMCPInterface(MagicMock())
    hint = iface.dispatch_meta_tool("get_tool_spec", {"tool_name": "rattler_build_smart_typo"})
    assert hint["error"].startswith("Tool 'rattler_build_smart_typo' not found")
    assert set(hint["available_tools"]) == set(iface.tool_registry)
