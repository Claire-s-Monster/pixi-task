"""Tests for the pixi_update tool (executor, service, MCP registry)."""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

from adapters.execution import PixiExecutionAdapter
from core.models import PixiExecutionContext
from core.pixi_service import PixiShellService
from pixi_task.lean_mcp_interface import LeanMCPInterface


def _adapter() -> PixiExecutionAdapter:
    return PixiExecutionAdapter(
        environment=MagicMock(), logging=MagicMock(), validation=MagicMock()
    )


def _command(adapter: PixiExecutionAdapter, ctx: PixiExecutionContext, **kwargs) -> list[str]:
    with patch.object(adapter, "_execute_with_timeout", return_value=("ok", "", 0, 0.1)) as m:
        adapter.update(ctx, **kwargs)
    return m.call_args.kwargs["command"]


@pytest.mark.parametrize(
    ("kwargs", "env", "expected"),
    [
        ({}, None, ["update", "--no-install"]),
        ({"no_install": False}, None, ["update"]),
        ({"dry_run": True}, None, ["update", "--dry-run", "--no-install"]),
        ({"json_output": True}, None, ["update", "--no-install", "--json"]),
        (
            {"packages": ["numpy", "scipy"], "no_install": False},
            "ci",
            ["update", "--environment", "ci", "numpy", "scipy"],
        ),
        (
            {"packages": ["numpy"], "dry_run": True, "json_output": True},
            "ci",
            ["update", "--environment", "ci", "--dry-run", "--no-install", "--json", "numpy"],
        ),
    ],
)
def test_executor_update_command_construction(kwargs, env, expected):
    ctx = PixiExecutionContext(working_dir="/tmp/proj", timeout=600, environment=env)
    command = _command(_adapter(), ctx, **kwargs)
    assert command[1:] == expected


def test_executor_update_uses_context_timeout():
    adapter = _adapter()
    ctx = PixiExecutionContext(working_dir="/tmp/proj", timeout=42)
    with patch.object(adapter, "_execute_with_timeout", return_value=("", "", 0, 0.1)) as m:
        adapter.update(ctx)
    assert m.call_args.kwargs["timeout_seconds"] == 42


@pytest.fixture
def service(tmp_path):
    project = MagicMock()
    project.is_pixi_project.return_value = True
    executor = MagicMock()
    executor.update.return_value = MagicMock(
        success=True, stdout="ok", stderr="", execution_time=0.1
    )
    validation = MagicMock()
    validation.validate_package_name.side_effect = lambda p: p.replace("-", "").isalnum()
    svc = PixiShellService(
        pixi_executor=executor,
        pixi_project=project,
        logging=MagicMock(),
        validation=validation,
    )
    svc.wd = str(tmp_path)
    return svc


def test_service_update_passes_flags(service):
    result = service.update(
        service.wd,
        packages=["numpy"],
        environment="ci",
        dry_run=True,
        no_install=False,
        json_output=True,
        timeout=99,
    )
    ctx = service.pixi_executor.update.call_args.args[0]
    assert ctx.environment == "ci"
    assert ctx.timeout == 99
    kw = service.pixi_executor.update.call_args.kwargs
    assert kw == {
        "packages": ["numpy"],
        "dry_run": True,
        "no_install": False,
        "json_output": True,
    }
    assert result["success"] is True
    assert result["packages"] == ["numpy"]
    assert result["dry_run"] is True
    assert result["lock_changed"] is False


def test_service_update_clamps_timeout(service):
    service.update(service.wd, timeout=10**9)
    assert service.pixi_executor.update.call_args.args[0].timeout == 3600


def test_service_update_rejects_invalid_package(service):
    result = service.update(service.wd, packages=["numpy", "bad;rm -rf"])
    assert result["success"] is False
    assert "Invalid package name" in result["stderr"]
    service.pixi_executor.update.assert_not_called()


def test_service_update_not_a_pixi_project(service):
    service.pixi_project.is_pixi_project.return_value = False
    result = service.update(service.wd)
    assert result["success"] is False
    assert "not a pixi project" in result["stderr"]
    assert result["lock_changed"] is False
    service.pixi_executor.update.assert_not_called()


def test_service_update_detects_lock_change(service, tmp_path):
    lock = tmp_path / "pixi.lock"
    lock.write_text("v1")

    def rewrite(*_a, **_k):
        lock.write_text("v2")
        return MagicMock(success=True, stdout="", stderr="", execution_time=0.1)

    service.pixi_executor.update.side_effect = rewrite
    assert service.update(service.wd)["lock_changed"] is True


def test_service_update_unchanged_lock(service, tmp_path):
    (tmp_path / "pixi.lock").write_text("v1")
    assert service.update(service.wd)["lock_changed"] is False


def test_service_update_lock_created(service, tmp_path):
    def create(*_a, **_k):
        (tmp_path / "pixi.lock").write_text("new")
        return MagicMock(success=True, stdout="", stderr="", execution_time=0.1)

    service.pixi_executor.update.side_effect = create
    assert service.update(service.wd)["lock_changed"] is True


def test_service_update_dry_run_never_reports_change(service, tmp_path):
    lock = tmp_path / "pixi.lock"
    lock.write_text("v1")

    def rewrite(*_a, **_k):
        lock.write_text("v2")
        return MagicMock(success=True, stdout="", stderr="", execution_time=0.1)

    service.pixi_executor.update.side_effect = rewrite
    assert service.update(service.wd, dry_run=True)["lock_changed"] is False


def test_service_update_allows_denylisted_but_valid_names(service):
    result = service.update(service.wd, packages=["rm", "sudo"])
    assert result["success"] is True
    service.pixi_executor.update.assert_called_once()


def test_service_update_touch_without_content_change_not_reported(service, tmp_path):
    lock = tmp_path / "pixi.lock"
    lock.write_text("same")

    def touch(*_a, **_k):
        lock.write_text("same")
        os.utime(lock, (1, 1))
        return MagicMock(success=True, stdout="", stderr="", execution_time=0.1)

    service.pixi_executor.update.side_effect = touch
    assert service.update(service.wd)["lock_changed"] is False


def test_lock_fingerprint_rejects_symlink_and_non_regular(tmp_path):
    target = tmp_path / "real.lock"
    target.write_text("x")
    (tmp_path / "pixi.lock").symlink_to(target)
    assert PixiShellService._lock_fingerprint(str(tmp_path)) is None


def test_project_lock_shared_across_mutations(service):
    with service._project_lock(service.wd):
        with service._project_lock(service.wd):  # re-entrant, same lock
            pass
    assert len(service._project_locks) == 1


def test_registry_exposes_pixi_update():
    iface = LeanMCPInterface(MagicMock(), expose_complexity_floor=["core", "extended"])
    spec = iface.dispatch_meta_tool("get_tool_spec", {"tool_name": "pixi_update"})
    props = spec["schema"]["properties"]
    assert set(props) == {
        "working_dir",
        "packages",
        "environment",
        "dry_run",
        "no_install",
        "json",
        "timeout",
    }
    assert props["no_install"]["default"] is True
    assert props["dry_run"]["default"] is False
    assert props["timeout"]["default"] == 600


def test_impl_maps_json_to_json_output():
    business = MagicMock()
    iface = LeanMCPInterface(business)
    iface._pixi_update_impl(working_dir="/p", packages=["a"], json=True)
    business.pixi_service.update.assert_called_once_with(
        "/p",
        packages=["a"],
        environment=None,
        dry_run=False,
        no_install=True,
        json_output=True,
        timeout=600,
    )
