"""End-to-end meta-tool workflow: discover -> spec -> execute, plus a size guard."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from pixi_task.lean_mcp_interface import LeanMCPInterface


def _iface() -> LeanMCPInterface:
    return LeanMCPInterface(MagicMock(), expose_complexity_floor=["core", "extended"])


def test_discover_spec_execute_workflow():
    iface = _iface()

    found = iface.dispatch_meta_tool("discover_tools", {"pattern": "pixi_info"})
    names = [t["name"] for t in found["available_tools"]]
    assert "pixi_info" in names

    spec = iface.dispatch_meta_tool("get_tool_spec", {"tool_name": "pixi_info"})
    assert spec["name"] == "pixi_info"
    assert "schema" in spec

    iface.tool_registry["pixi_info"]["implementation"] = lambda **_: {"ok": True}
    result = iface.dispatch_meta_tool("execute_tool", {"tool_name": "pixi_info", "parameters": {}})
    assert result["status"] == "success"
    assert result["tool"] == "pixi_info"


def test_discovery_payload_is_compact():
    """Discovery must stay far smaller than the full tool schemas it summarises."""
    iface = _iface()
    listing = iface.dispatch_meta_tool("discover_tools", {})
    discovery = len(json.dumps(listing))
    full = sum(
        len(json.dumps(iface.dispatch_meta_tool("get_tool_spec", {"tool_name": t["name"]})))
        for t in listing["available_tools"]
    )
    assert discovery < full
