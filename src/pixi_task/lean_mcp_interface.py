#!/usr/bin/env python3
"""
Lean MCP Interface for Pixi Shell Server

Implements the revolutionary meta-tool pattern that reduces context consumption
from 20-50K tokens to ~500 tokens while maintaining 100% functionality through
dynamic discovery.

Key Architecture:
- 4 meta-tools: discover_tools, get_tool_spec, execute_tool, server_info
- Dynamic tool registry with comprehensive metadata
- Token limiting and intelligent response optimization
- Zero functionality loss compared to traditional MCP
- 95%+ reduction in context consumption

Context Impact:
- Traditional MCP: ~20-50K tokens for 11 tools
- Lean MCP: ~500 tokens for 4 meta-tools
- Savings: 95%+ reduction enabling 10+ MCP servers without context saturation

Business Logic:
- All existing pixi-task functionality preserved
- Same Container/DI pattern for consistency
- Enhanced with discovery metadata and optimization
"""

import inspect
import json
import logging
from functools import wraps
from typing import Any, Dict

from fastmcp import FastMCP

from core.container import Container

logger = logging.getLogger("pixi_task.lean_mcp_interface")


class LeanMCPInterface:
    """
    Lean MCP Interface implementing the meta-tool pattern.

    Reduces context consumption from 20-50K tokens to ~500 tokens
    while maintaining 100% functionality through dynamic discovery.
    Exposes 4 meta-tools: discover_tools, get_tool_spec, execute_tool,
    server_info.
    """

    def __init__(
        self,
        business_engine: Container,
        expose_complexity_floor: list[str] | None = None,
        transport: str = "stdio",
    ):
        """Initialize lean interface with business logic container.

        Args:
            business_engine: DI container holding pixi-task service implementations.
            expose_complexity_floor: Restrict surface to tools whose
                complexity field is in this list. Pass None to expose every
                tool in the registry (stdio default). Pass ["core", "extended"]
                to gate out specialized tools (HTTP default — see http_server.py).
            transport: Transport label exposed via the server_info meta-tool
                so debugging clients can tell stdio vs http instances apart.
                Defaults to "stdio"; the HTTP entry point passes "http".
        """
        self.business_engine = business_engine
        self.expose_complexity_floor = expose_complexity_floor
        self.transport = transport
        self.app = FastMCP("pixi-task-lean", version="0.1.0")

        # Tool registry: maps tool names to implementations and metadata
        self.tool_registry = self._build_tool_registry()

        # Setup the 4 meta-tools
        self._setup_meta_tools()

        logger.info("Lean MCP Interface initialized with %d tools", len(self.tool_registry))
        logger.info("Context consumption: ~500 tokens (vs 20-50K for traditional MCP)")

    def _build_tool_registry(self) -> Dict[str, Dict[str, Any]]:
        """
        Build comprehensive tool registry with metadata for dynamic discovery.

        Each tool entry contains:
        - implementation: The actual function
        - schema: Full parameter schema
        - domain: Tool domain (task, environment, dependency, project)
        - complexity: Tool complexity (core, extended, specialized)
        - description: Brief description
        - examples: Usage examples
        """
        registry = {}

        # TIER 1: CORE TASK EXECUTION FUNCTIONS
        registry["pixi_run_task"] = {
            "implementation": self._wrap_tool(self._pixi_run_task_impl),
            "description": "Execute a pixi task with arguments (replaces Bash('pixi run ...'))",
            "domain": "task",
            "complexity": "core",
            "aliases": {"task": "task_name"},
            "schema": {
                "type": "object",
                "properties": {
                    "task_name": {
                        "type": "string",
                        "description": "Name of the pixi task to execute (alias: task)",
                    },
                    "args": {
                        "type": "array",
                        "items": {"type": "string"},
                        "default": [],
                        "description": "Arguments to pass to the task",
                    },
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (optional)",
                    },
                    "environment": {
                        "type": "string",
                        "description": "Pixi environment to run the task in (e.g. 'default', 'test', 'docs')",
                    },
                    "manifest_path": {
                        "type": "string",
                        "description": "Path to parent project's pixi.toml (for sub-packages that share a parent's pixi environment)",
                    },
                    "timeout": {
                        "type": "integer",
                        "default": 300,
                        "description": "Timeout in seconds",
                    },
                    "background": {
                        "type": "boolean",
                        "default": False,
                        "description": "Run the task detached in the background and return a job_id immediately instead of blocking. Use for long-running tasks (e.g. a full pytest suite) that exceed the MCP transport window. Poll results with pixi_task_status(job_id) or read the returned output_file.",
                    },
                    "output_file": {
                        "type": "string",
                        "description": "When background=true, write combined stdout/stderr to this path. Defaults to an auto-generated per-job log file whose path is returned in the response.",
                    },
                },
                "required": ["task_name"],
            },
            "examples": [
                {"task_name": "test"},
                {"task_name": "lint", "args": ["--fix"]},
                {"task_name": "test", "environment": "test"},
                {"task_name": "build", "timeout": 600},
                {"task_name": "test", "environment": "ci", "background": True},
            ],
        }

        registry["pixi_task_status"] = {
            "implementation": self._wrap_tool(self._pixi_task_status_impl),
            "description": "Check the status and output of a background pixi task launched via pixi_run_task(background=true) or pixi_exec(background=true)",
            "domain": "task",
            "complexity": "core",
            "schema": {
                "type": "object",
                "properties": {
                    "job_id": {
                        "type": "string",
                        "description": "Job id returned by pixi_run_task(background=true) or pixi_exec(background=true)",
                    },
                    "tail_lines": {
                        "type": "integer",
                        "default": 50,
                        "description": "Number of trailing output lines to include (0 = full output)",
                    },
                },
                "required": ["job_id"],
            },
            "examples": [
                {"job_id": "a1b2c3d4e5f6"},
                {"job_id": "a1b2c3d4e5f6", "tail_lines": 200},
            ],
        }

        registry["pixi_wait"] = {
            "implementation": self._wrap_tool(self._pixi_wait_impl),
            "description": "Wait (bounded, <=15s per call) for a background pixi task or pixi_exec job to finish instead of polling pixi_task_status. Returns state done|waiting|error, job_status, exit_code, and only the output lines matching result_contains. Call again while state=waiting.",
            "domain": "task",
            "complexity": "core",
            "schema": {
                "type": "object",
                "properties": {
                    "job_id": {
                        "type": "string",
                        "description": "Job id returned by pixi_run_task(background=true) or pixi_exec(background=true)",
                    },
                    "wait_s": {
                        "type": "number",
                        "default": 15,
                        "minimum": 0,
                        "maximum": 15,
                        "description": "Max seconds to block (clamped to [0, 15]; 0 = check once). NaN/inf rejected.",
                    },
                    "result_contains": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 256},
                        "maxItems": 10,
                        "description": "Plain substrings (NOT regex). When the job is done, lines of the output tail containing any of them are returned as matched_lines.",
                    },
                    "max_result_lines": {
                        "type": "integer",
                        "default": 25,
                        "minimum": 1,
                        "maximum": 100,
                        "description": "Max matched_lines returned (keeps the last N; clamped to [1, 100])",
                    },
                },
                "required": ["job_id"],
            },
            "examples": [
                {"job_id": "a1b2c3d4e5f6"},
                {"job_id": "a1b2c3d4e5f6", "wait_s": 5},
                {
                    "job_id": "a1b2c3d4e5f6",
                    "wait_s": 15,
                    "result_contains": ["FAILED", "ERROR", " passed", " failed"],
                    "max_result_lines": 25,
                },
            ],
        }

        registry["pixi_list_tasks"] = {
            "implementation": self._wrap_tool(self._pixi_list_tasks_impl),
            "description": "List all available pixi tasks with descriptions",
            "domain": "task",
            "complexity": "core",
            "schema": {
                "type": "object",
                "properties": {
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (optional)",
                    },
                    "environment": {
                        "type": "string",
                        "description": "Pixi environment name. None (default) lists tasks from base + all features. 'default' lists base [tasks] only. A named env walks [environments.<name>.features].",
                    },
                    "manifest_path": {
                        "type": "string",
                        "description": "Path to parent project's pixi.toml (for sub-packages that share a parent's pixi environment)",
                    },
                },
            },
            "examples": [
                {},
                {"working_dir": "/path/to/project"},
                {"environment": "ci"},
                {"working_dir": "/path/to/sub", "manifest_path": "/path/to/parent/pixi.toml"},
            ],
        }

        registry["pixi_task_exists"] = {
            "implementation": self._wrap_tool(self._pixi_task_exists_impl),
            "description": "Check if a pixi task exists before attempting to run it",
            "domain": "task",
            "complexity": "core",
            "schema": {
                "type": "object",
                "properties": {
                    "task_name": {
                        "type": "string",
                        "description": "Name of the task to check",
                    },
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (optional)",
                    },
                    "environment": {
                        "type": "string",
                        "description": "Pixi environment name. None (default) lists tasks from base + all features. 'default' lists base [tasks] only. A named env walks [environments.<name>.features].",
                    },
                },
                "required": ["task_name"],
            },
            "examples": [
                {"task_name": "test"},
                {"task_name": "deploy", "working_dir": "/project"},
                {"task_name": "test", "environment": "ci"},
            ],
        }

        registry["pixi_install"] = {
            "implementation": self._wrap_tool(self._pixi_install_impl),
            "description": "Install/sync pixi environment and dependencies",
            "domain": "environment",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (optional)",
                    },
                    "environment": {
                        "type": "string",
                        "description": "Pixi environment to install/sync (e.g. 'default', 'ci', 'docs'). When omitted, pixi installs the default environment only.",
                    },
                },
            },
            "examples": [
                {},
                {"working_dir": "/path/to/project"},
                {"environment": "ci"},
            ],
        }

        registry["pixi_update"] = {
            "implementation": self._wrap_tool(self._pixi_update_impl),
            "description": "Update pixi.lock (pixi update), optionally for specific packages/environment; dry_run to preview.",
            "domain": "environment",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (optional)",
                    },
                    "packages": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Package names to update. Omit to update all.",
                    },
                    "environment": {
                        "type": "string",
                        "description": "Pixi environment to update (--environment).",
                    },
                    "dry_run": {
                        "type": "boolean",
                        "default": False,
                        "description": "Preview changes without writing pixi.lock (--dry-run).",
                    },
                    "no_install": {
                        "type": "boolean",
                        "default": True,
                        "description": "Only update the lock file; skip installing (--no-install).",
                    },
                    "json": {
                        "type": "boolean",
                        "default": False,
                        "description": "Emit JSON output (--json).",
                    },
                    "timeout": {
                        "type": "integer",
                        "default": 600,
                        "description": "Execution timeout in seconds (max 3600).",
                    },
                },
            },
            "examples": [
                {},
                {"packages": ["numpy"], "dry_run": True},
                {"environment": "ci", "no_install": False},
            ],
        }

        # TIER 2: ENVIRONMENT AND PROJECT MANAGEMENT
        registry["pixi_info"] = {
            "implementation": self._wrap_tool(self._pixi_info_impl),
            "description": "Get pixi project information and environment status",
            "domain": "environment",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (optional)",
                    }
                },
            },
            "examples": [{}],
        }

        registry["pixi_project_status"] = {
            "implementation": self._wrap_tool(self._pixi_project_status_impl),
            "description": "Get comprehensive project status and health check",
            "domain": "project",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (optional)",
                    }
                },
            },
            "examples": [{}],
        }

        # TIER 3: DEPENDENCY MANAGEMENT
        registry["pixi_add_dependency"] = {
            "implementation": self._wrap_tool(self._pixi_add_dependency_impl),
            "description": "Add conda dependencies to pixi project (compact result)",
            "domain": "dependency",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "packages": {
                        "type": "array",
                        "items": {"type": "string", "description": "Conda match spec"},
                        "minItems": 1,
                        "description": "Conda match specs to add, e.g. 'xlrd', 'openpyxl>=3.1'",
                    },
                    "channel": {
                        "type": "string",
                        "description": "Conda channel (optional); prefixed onto each spec",
                    },
                    "feature": {
                        "type": "string",
                        "description": "Feature to add to (pixi add --feature)",
                    },
                    "platform": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Platforms (repeated --platform), e.g. ['linux-64']",
                    },
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (optional)",
                    },
                },
                "required": ["packages"],
            },
            "examples": [
                {"packages": ["pytest"]},
                {"packages": ["xlrd", "openpyxl>=3.1"], "feature": "quality"},
                {"packages": ["ruff"], "channel": "conda-forge", "platform": ["linux-64"]},
            ],
        }

        registry["pixi_remove_dependency"] = {
            "implementation": self._wrap_tool(self._pixi_remove_dependency_impl),
            "description": "Remove conda dependencies from pixi project (compact result; warns on dangling feature refs)",
            "domain": "dependency",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "packages": {
                        "type": "array",
                        "items": {"type": "string", "description": "Package name/match spec"},
                        "minItems": 1,
                        "description": "Packages to remove, e.g. ['xlrd']",
                    },
                    "feature": {
                        "type": "string",
                        "description": "Feature to remove from (pixi remove --feature)",
                    },
                    "platform": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Platforms (repeated --platform), e.g. ['linux-64']",
                    },
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (optional)",
                    },
                },
                "required": ["packages"],
            },
            "examples": [{"packages": ["pytest"]}, {"packages": ["black"], "feature": "dev"}],
        }

        registry["pixi_list_dependencies"] = {
            "implementation": self._wrap_tool(self._pixi_list_dependencies_impl),
            "description": "List all project dependencies with versions",
            "domain": "dependency",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (optional)",
                    }
                },
            },
            "examples": [{}],
        }

        # TIER 4: PROJECT INITIALIZATION
        registry["pixi_init"] = {
            "implementation": self._wrap_tool(self._pixi_init_impl),
            "description": "Initialize a new pixi project",
            "domain": "project",
            "complexity": "specialized",
            "schema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path where to initialize the project",
                    },
                    "template": {
                        "type": "string",
                        "description": "Template to use (optional)",
                    },
                },
                "required": ["path"],
            },
            "examples": [
                {"path": "./new-project"},
                {"path": "./ml-project", "template": "python-ml"},
            ],
        }

        registry["pixi_search"] = {
            "implementation": self._wrap_tool(self._pixi_search_impl),
            "description": "Search conda channels for packages (pixi search). Returns found plus up to 25 matches (name, version, build, subdir, channel). No manifest needed.",
            "domain": "package",
            "complexity": "core",
            "schema": {
                "type": "object",
                "properties": {
                    "spec": {
                        "type": "string",
                        "description": "MatchSpec to search for, e.g. 'numpy', 'ocaml-menhir 20230608.*', 'py*'",
                    },
                    "channels": {
                        "type": "array",
                        "items": {"type": "string"},
                        "default": ["conda-forge"],
                        "description": "Channels to search",
                    },
                    "platform": {
                        "type": "string",
                        "description": "Subdir to search, e.g. 'linux-64' or 'noarch' (default: pixi's choice)",
                    },
                    "limit": {
                        "type": "integer",
                        "default": 5,
                        "minimum": 1,
                        "maximum": 50,
                        "description": "Max versions per package per subdir (newest first)",
                    },
                    "timeout": {
                        "type": "integer",
                        "default": 60,
                        "description": "Timeout in seconds",
                    },
                },
                "required": ["spec"],
            },
            "examples": [
                {"spec": "numpy"},
                {"spec": "ocaml-menhir 20230608.*", "limit": 10},
                {"spec": "rattler-build", "channels": ["conda-forge"], "platform": "linux-64"},
            ],
        }

        registry["pixi_exec"] = {
            "implementation": self._wrap_tool(self._pixi_exec_impl),
            "description": "Run an allowlisted tool in a throwaway environment via `pixi exec` (e.g. rattler-build, grayskull). Supports background=true (returns job_id; poll with pixi_wait / pixi_task_status). Tools outside the server allowlist are refused.",
            "domain": "exec",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "tool": {
                        "type": "string",
                        "description": "Executable to run; must be in the server's exec allowlist",
                    },
                    "args": {
                        "type": "array",
                        "items": {"type": "string"},
                        "default": [],
                        "description": "Arguments passed to the tool (may start with '-')",
                    },
                    "specs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "default": [],
                        "description": "Extra conda specs to add to the environment (each becomes --with)",
                    },
                    "channels": {
                        "type": "array",
                        "items": {"type": "string"},
                        "default": [],
                        "description": "Channels (each becomes -c)",
                    },
                    "working_dir": {
                        "type": "string",
                        "description": "Working directory (must exist; need not be a pixi project)",
                    },
                    "timeout": {
                        "type": "integer",
                        "default": 300,
                        "description": "Timeout in seconds (foreground only)",
                    },
                    "background": {
                        "type": "boolean",
                        "default": False,
                        "description": "Run detached and return a job_id immediately",
                    },
                    "output_file": {
                        "type": "string",
                        "description": "When background=true, write combined output to this path",
                    },
                },
                "required": ["tool"],
            },
            "examples": [
                {"tool": "rattler-build", "args": ["--version"]},
                {"tool": "grayskull", "args": ["pypi", "requests"], "channels": ["conda-forge"]},
                {"tool": "rattler-build", "args": ["build", "--recipe", "."], "background": True},
            ],
        }

        # TIER 6: CONDA-FORGE FEEDSTOCK TOOLS (conda-smithy via `pixi exec`)
        registry["conda_smithy_lint"] = {
            "implementation": self._wrap_tool(self._conda_smithy_lint_impl),
            "description": "Lint a conda recipe with conda-smithy recipe-lint. Returns status clean|hints|lint plus parsed lints and hints (max 50 each). A crashed run raises. Recipes outside a feedstock (staged-recipes) will show a 'no .ci_support files' lint with conda_forge=true.",
            "domain": "conda-forge",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "recipe_dir": {
                        "type": "string",
                        "description": "Recipe directory (relative paths resolve against the server's base directory)",
                    },
                    "conda_forge": {
                        "type": "boolean",
                        "default": True,
                        "description": "Apply conda-forge specific lint rules (--conda-forge)",
                    },
                    "feedstock_dir": {
                        "type": "string",
                        "description": "Feedstock directory (--feedstock-dir), if the recipe belongs to one",
                    },
                    "timeout": {
                        "type": "integer",
                        "default": 300,
                        "description": "Timeout in seconds",
                    },
                },
                "required": ["recipe_dir"],
            },
            "examples": [
                {"recipe_dir": "/path/to/zig-feedstock/recipe"},
                {"recipe_dir": "recipes/foo", "conda_forge": False},
                {
                    "recipe_dir": "/path/to/foo-feedstock/recipe",
                    "feedstock_dir": "/path/to/foo-feedstock",
                },
            ],
        }

        registry["conda_smithy_rerender"] = {
            "implementation": self._wrap_tool(self._conda_smithy_rerender_impl),
            "description": "Rerender a conda-forge feedstock with conda-smithy and report changed files (never the full log). Needs a git work tree with conda-forge.yml. Failures (missing token, bad YAML) raise. commit=auto lets conda-smithy commit; background=true returns a job_id (poll with pixi_wait, then conda_smithy_rerender_result).",
            "domain": "conda-forge",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "feedstock_dir": {
                        "type": "string",
                        "description": "Feedstock directory (must contain conda-forge.yml and be a git work tree)",
                    },
                    "commit": {
                        "type": "string",
                        "enum": ["none", "auto"],
                        "default": "none",
                        "description": "'auto' passes -c auto so conda-smithy commits the rerender; 'none' leaves changes uncommitted",
                    },
                    "no_check_uptodate": {
                        "type": "boolean",
                        "default": False,
                        "description": "Pass --no-check-uptodate",
                    },
                    "timeout": {
                        "type": "integer",
                        "default": 600,
                        "description": "Timeout in seconds (foreground only)",
                    },
                    "background": {
                        "type": "boolean",
                        "default": False,
                        "description": "Run detached and return a job_id; finish with conda_smithy_rerender_result",
                    },
                    "output_file": {
                        "type": "string",
                        "description": "When background=true, write combined output to this path",
                    },
                },
                "required": ["feedstock_dir"],
            },
            "examples": [
                {"feedstock_dir": "/path/to/foo-feedstock"},
                {"feedstock_dir": "/path/to/foo-feedstock", "commit": "auto"},
                {"feedstock_dir": "/path/to/foo-feedstock", "background": True},
            ],
        }

        registry["conda_smithy_rerender_result"] = {
            "implementation": self._wrap_tool(self._conda_smithy_rerender_result_impl),
            "description": "Outcome of a background conda_smithy_rerender job: state running while it runs, the changed-files report once done, an error if conda-smithy failed.",
            "domain": "conda-forge",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "job_id": {
                        "type": "string",
                        "description": "Job id returned by conda_smithy_rerender(background=true)",
                    },
                    "tail_lines": {
                        "type": "integer",
                        "default": 30,
                        "description": "Output lines included in the error if the job failed",
                    },
                },
                "required": ["job_id"],
            },
            "examples": [{"job_id": "a1b2c3d4e5f6"}],
        }

        # TIER 7: RATTLER-BUILD (via `pixi exec`, json logs, filtered summaries)
        string_list = {"type": "array", "items": {"type": "string"}}
        specs_prop = {
            **string_list,
            "description": "extra conda packages for the build environment, e.g. ['conda']; each becomes `pixi exec --with <spec>`",
        }
        registry["rattler_build_build"] = {
            "implementation": self._wrap_tool(self._rattler_build_build_impl),
            "description": "Build a conda package with rattler-build (json logs). Background by default: returns a job_id; poll with pixi_wait, then call rattler_build_result for the filtered summary (status, phase render|solve|install|source|patch|build|package|test, error, context, error_block). The full log stays in output_file. A failed build is data (status failed), not an error.",
            "domain": "build",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "recipe": {
                        "type": "string",
                        "description": "Recipe file or directory (must exist; relative to working_dir)",
                    },
                    "variant_config": {
                        **string_list,
                        "description": "Variant config files, each passed as -m (must exist)",
                    },
                    "target_platform": {
                        "type": "string",
                        "description": "Target platform, e.g. 'linux-64' (--target-platform)",
                    },
                    "output_dir": {
                        "type": "string",
                        "description": "Output directory (--output-dir)",
                    },
                    "channels": {**string_list, "description": "Channels, each passed as -c"},
                    "specs": specs_prop,
                    "skip_existing": {
                        "type": "string",
                        "enum": ["none", "local", "all"],
                        "description": "Skip already-built packages (--skip-existing)",
                    },
                    "test": {
                        "type": "string",
                        "enum": ["skip", "native", "native-and-emulated"],
                        "description": "Package test strategy (--test)",
                    },
                    "extra_args": {
                        **string_list,
                        "description": "Extra rattler-build build args, appended verbatim (not --log-style)",
                    },
                    "working_dir": {
                        "type": "string",
                        "default": ".",
                        "description": "Working directory (must exist)",
                    },
                    "background": {
                        "type": "boolean",
                        "default": True,
                        "description": "Run detached and return a job_id (recommended); false blocks and returns the summary",
                    },
                    "output_file": {
                        "type": "string",
                        "description": "When background=true, write the full log to this path",
                    },
                    "timeout": {
                        "type": "integer",
                        "default": 3600,
                        "description": "Timeout in seconds (foreground only)",
                    },
                },
                "required": ["recipe"],
            },
            "examples": [
                {"recipe": "recipe", "channels": ["conda-forge"]},
                {
                    "recipe": "recipe/recipe.yaml",
                    "variant_config": ["variants.yaml"],
                    "test": "skip",
                },
                {"recipe": "recipe", "background": False, "target_platform": "linux-64"},
            ],
        }

        registry["rattler_build_test"] = {
            "implementation": self._wrap_tool(self._rattler_build_test_impl),
            "description": "Test a built conda package with rattler-build test (json logs). Background by default: returns a job_id; poll with pixi_wait, then call rattler_build_result for the filtered summary (status, phase, error, context, error_block). The full log stays in output_file. A failing test is data (status failed).",
            "domain": "build",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "package_file": {
                        "type": "string",
                        "description": "Built package file (.conda / .tar.bz2; must exist; relative to working_dir)",
                    },
                    "channels": {**string_list, "description": "Channels, each passed as -c"},
                    "specs": specs_prop,
                    "extra_args": {
                        **string_list,
                        "description": "Extra rattler-build test args, appended verbatim (not --log-style)",
                    },
                    "working_dir": {
                        "type": "string",
                        "default": ".",
                        "description": "Working directory (must exist)",
                    },
                    "background": {
                        "type": "boolean",
                        "default": True,
                        "description": "Run detached and return a job_id (recommended); false blocks and returns the summary",
                    },
                    "output_file": {
                        "type": "string",
                        "description": "When background=true, write the full log to this path",
                    },
                    "timeout": {
                        "type": "integer",
                        "default": 1800,
                        "description": "Timeout in seconds (foreground only)",
                    },
                },
                "required": ["package_file"],
            },
            "examples": [
                {"package_file": "output/linux-64/foo-1.0-h0_0.conda"},
                {"package_file": "foo.conda", "channels": ["conda-forge"], "background": False},
            ],
        }

        registry["rattler_build_result"] = {
            "implementation": self._wrap_tool(self._rattler_build_result_impl),
            "description": "Filtered summary of a finished rattler_build_build / rattler_build_test background job (call after pixi_wait): status, phase render|solve|install|source|patch|build|package|test, error, context, error_block, packages. Returns state running while the job runs. The full log stays in the job's output_file.",
            "domain": "build",
            "complexity": "extended",
            "schema": {
                "type": "object",
                "properties": {
                    "job_id": {
                        "type": "string",
                        "description": "Job id returned by rattler_build_build / rattler_build_test",
                    },
                    "context_lines": {
                        "type": "integer",
                        "default": 20,
                        "description": "Log lines of context kept before the failure",
                    },
                },
                "required": ["job_id"],
            },
            "examples": [
                {"job_id": "a1b2c3d4e5f6"},
                {"job_id": "a1b2c3d4e5f6", "context_lines": 40},
            ],
        }

        return registry

    def _wrap_tool(self, tool_func):
        """Wrap tool function with token limiting and error handling."""

        @wraps(tool_func)
        def wrapper(*args, **kwargs):
            try:
                result = tool_func(*args, **kwargs)
                return apply_token_limits(result, tool_func.__name__)
            except Exception as e:
                logger.error(f"Error in {tool_func.__name__}: {e}")
                raise

        return wrapper

    def _hidden_tool_names(self) -> list[str]:
        """Registry tools excluded by expose_complexity_floor (empty when no floor)."""
        if self.expose_complexity_floor is None:
            return []
        return [
            name
            for name, info in self.tool_registry.items()
            if info.get("complexity") not in self.expose_complexity_floor
        ]

    @staticmethod
    def _resolve_aliases(aliases: dict[str, str], parameters: dict) -> dict:
        """Rewrite alias parameter names to their canonical names; raise on conflict."""
        resolved = dict(parameters)
        for alias, canonical in aliases.items():
            if alias not in resolved:
                continue
            value = resolved.pop(alias)
            if canonical in resolved and resolved[canonical] != value:
                raise ValueError(
                    f"Conflicting values for '{canonical}' and its alias '{alias}': "
                    f"{resolved[canonical]!r} vs {value!r}; pass only '{canonical}'"
                )
            resolved[canonical] = value
        return resolved

    def dispatch_meta_tool(self, name: str, params: dict) -> dict:
        """
        Single dispatch entry point for the three meta-tools.

        Used both by the FastMCP closures registered in _setup_meta_tools
        and by transport adapters (e.g., HTTPServer) that need to invoke
        meta-tool behavior without going through the FastMCP protocol layer.

        name must be one of: "discover_tools", "get_tool_spec", "execute_tool",
        "server_info".
        """
        if name == "discover_tools":
            pattern = params.get("pattern", "")

            exposed_items = [
                (name_, info)
                for name_, info in self.tool_registry.items()
                if self.expose_complexity_floor is None
                or info.get("complexity") in self.expose_complexity_floor
            ]

            tools = []
            for tool_name, info in exposed_items:
                if pattern and pattern.strip() and pattern.lower() not in tool_name.lower():
                    continue

                tools.append(
                    {
                        "name": tool_name,
                        "description": info["description"],
                        "domain": info["domain"],
                        "complexity": info["complexity"],
                    }
                )

            return {
                "available_tools": tools,
                "total_tools": len(exposed_items),
                "filtered_count": len(tools),
                "hidden_tools": self._hidden_tool_names(),
                "domains": list(set(info["domain"] for _, info in exposed_items)),
                "complexity_levels": list(set(info["complexity"] for _, info in exposed_items)),
            }

        if name == "get_tool_spec":
            tool_name = params.get("tool_name") or ""
            if tool_name not in self.tool_registry or (
                self.expose_complexity_floor is not None
                and self.tool_registry[tool_name]["complexity"] not in self.expose_complexity_floor
            ):
                exposed = [
                    n
                    for n, info in self.tool_registry.items()
                    if self.expose_complexity_floor is None
                    or info["complexity"] in self.expose_complexity_floor
                ]
                return {
                    "error": f"Tool '{tool_name}' not found",
                    "available_tools": exposed,
                }

            tool_info = self.tool_registry[tool_name]
            return {
                "name": tool_name,
                "description": tool_info["description"],
                "domain": tool_info["domain"],
                "complexity": tool_info["complexity"],
                "schema": tool_info["schema"],
                "examples": tool_info["examples"],
            }

        if name == "execute_tool":
            tool_name = params.get("tool_name") or ""
            parameters = params.get("parameters", {})

            if tool_name not in self.tool_registry:
                exposed_names = [
                    n
                    for n, info in self.tool_registry.items()
                    if self.expose_complexity_floor is None
                    or info.get("complexity") in self.expose_complexity_floor
                ]
                return {
                    "tool": tool_name,
                    "status": "error",
                    "error": f"Tool '{tool_name}' not found",
                    "available_tools": exposed_names,
                }

            if (
                self.expose_complexity_floor is not None
                and self.tool_registry[tool_name]["complexity"] not in self.expose_complexity_floor
            ):
                return {
                    "tool": tool_name,
                    "status": "error",
                    "error": f"Tool '{tool_name}' is not exposed on this transport",
                }

            tool_func = self.tool_registry[tool_name]["implementation"]

            if isinstance(parameters, str):
                try:
                    parameters = json.loads(parameters)
                except (json.JSONDecodeError, TypeError) as e:
                    return {
                        "tool": tool_name,
                        "status": "error",
                        "error": f"Invalid parameters JSON: {e}",
                    }
            if not isinstance(parameters, dict):
                return {
                    "tool": tool_name,
                    "status": "error",
                    "error": (f"parameters must be a mapping, got {type(parameters).__name__}"),
                }

            tool_info = self.tool_registry[tool_name]
            try:
                parameters = self._resolve_aliases(tool_info.get("aliases", {}), parameters)
            except ValueError as e:
                return {"tool": tool_name, "status": "error", "error": str(e)}

            # Validate binding up front so only argument mismatches (not TypeErrors
            # raised inside the tool's own logic) get the self-correcting hint.
            try:
                inspect.signature(tool_func).bind(**parameters)
            except TypeError as e:
                return {
                    "tool": tool_name,
                    "status": "error",
                    "error": f"Invalid arguments for '{tool_name}': {e}",
                    "properties": list(tool_info["schema"].get("properties", {})),
                    "required": tool_info["schema"].get("required", []),
                }

            try:
                result = tool_func(**parameters)
                return {"tool": tool_name, "status": "success", "result": result}
            except Exception as e:
                logger.error(f"Error executing {tool_name}: {e}")
                return {"tool": tool_name, "status": "error", "error": str(e)}

        if name == "server_info":
            return self._server_info_impl()

        return {
            "error": f"Unknown meta-tool: {name}",
            "available_meta_tools": [
                "discover_tools",
                "get_tool_spec",
                "execute_tool",
                "server_info",
            ],
        }

    def _setup_meta_tools(self):
        """Setup the 4 meta-tools for dynamic discovery."""

        @self.app.tool(
            description=(
                "Discover available pixi tools (count varies by transport). "
                "USE WHEN: running pixi tasks, managing dependencies, checking project status. "
                "Returns total_tools and filtered_count in the response — those are the live counts."
            )
        )
        def discover_tools(pattern: str = "") -> Dict[str, Any]:
            """
            [STEP 1] Get available pixi-task tools with minimal context consumption.

            USE WHEN:
            - Starting work on a pixi-managed Python project
            - Need to run tests, lint, or other pixi tasks
            - Managing project dependencies (add/remove packages)
            - Checking pixi environment status
            - Building conda packages with rattler-build

            COMMON TASKS:
            - Run tests: pixi_run_task(task_name="test")
            - Lint code: pixi_run_task(task_name="lint")
            - Add package: pixi_add_dependency(packages=["pytest"])
            - Check status: pixi_project_status()

            WORKFLOW:
            1. discover_tools() → Find available tools
            2. get_tool_spec(name) → Get parameters for specific tool
            3. execute_tool(name, params) → Run the tool

            Args:
                pattern: Filter by name pattern (substring match). Try "task", "dependency", "build"

            Returns:
                {
                    "available_tools": [...],
                    "total_tools": <n>,  # depends on transport
                    "domains": ["task", "environment", "dependency", "project", "build"]
                }

                The set of exposed tools is determined by expose_complexity_floor on this
                interface; HTTP transport currently exposes 'core' and 'extended', stdio
                exposes everything.

            Examples:
                - discover_tools() → List all exposed tools (transport-filtered)
                - discover_tools("task") → Filter task-related tools
                - discover_tools("dependency") → Filter dependency management tools
            """
            return self.dispatch_meta_tool("discover_tools", {"pattern": pattern})

        @self.app.tool(
            description="Get pixi-task tool specification with schema and examples. USE WHEN: need parameter details before executing a tool"
        )
        def get_tool_spec(tool_name: str) -> Dict[str, Any]:
            """
            [STEP 2] Get full specification for specific pixi-task tool.

            DON'T SKIP THIS STEP! Get the schema before calling execute_tool()
            to understand required/optional parameters and see usage examples.

            USE WHEN:
            - About to run a tool and need parameter schema
            - Unsure about required vs optional parameters
            - Need working_dir or timeout parameter details
            - Want to see usage examples

            WORKFLOW:
            1. discover_tools() → Found "pixi_run_task"
            2. get_tool_spec("pixi_run_task") → Get parameters ← YOU ARE HERE
            3. execute_tool("pixi_run_task", {...}) → Run with correct params

            Args:
                tool_name: Exact tool name from discover_tools() result.
                    Common tools: pixi_run_task, pixi_list_tasks, pixi_add_dependency,
                    pixi_project_status, rattler_build_build

            Returns:
                {
                    "name": "pixi_run_task",
                    "description": "...",
                    "schema": {"properties": {...}, "required": [...]},
                    "examples": [{"task_name": "test"}, ...]
                }

            TOOL NOT FOUND? Run discover_tools() first to see available tools.
            """
            return self.dispatch_meta_tool("get_tool_spec", {"tool_name": tool_name})

        @self.app.tool(
            description="Execute pixi-task tool with parameters. USE WHEN: running pixi tasks, managing dependencies, building packages"
        )
        def execute_tool(tool_name: str, parameters: Dict[str, Any] | str) -> Dict[str, Any]:
            """
            [STEP 3] Execute pixi-task tool with parameters using dynamic dispatch.

            USE WHEN:
            - Running pixi tasks (test, lint, build, etc.)
            - Managing dependencies (add/remove packages)
            - Checking project status
            - Building conda packages with rattler-build

            WORKFLOW:
            1. discover_tools() → Found available tools
            2. get_tool_spec(name) → Got parameter schema
            3. execute_tool(name, params) → Execute the tool ← YOU ARE HERE

            COMMON OPERATIONS:
            - Run tests: execute_tool("pixi_run_task", {"task_name": "test"})
            - Run lint: execute_tool("pixi_run_task", {"task_name": "lint"})
            - Add package: execute_tool("pixi_add_dependency", {"packages": ["pytest"]})
            - Project status: execute_tool("pixi_project_status", {})
            - Build package: execute_tool("rattler_build_build", {"recipe": "recipe"})
              (background; then pixi_wait(job_id) and rattler_build_result(job_id))

            Args:
                tool_name: Exact tool name from discover_tools()
                parameters: Tool parameters as JSON object. Get schema via get_tool_spec()

            Returns:
                {
                    "tool": "pixi_run_task",
                    "status": "success",
                    "result": {...task output...}
                }

            ERROR RESPONSE:
                {"tool": "...", "status": "error", "error": "error message"}

            DON'T KNOW PARAMETERS? Run get_tool_spec(tool_name) first.
            """
            return self.dispatch_meta_tool(
                "execute_tool", {"tool_name": tool_name, "parameters": parameters}
            )

        @self.app.tool(
            description=(
                "Return server self-identification: name, version, source URLs, "
                "transport label, and live tool counts. "
                "USE WHEN: filing bug reports, debugging which instance you reached, "
                "or fingerprinting the server version."
            )
        )
        def server_info() -> dict[str, Any]:
            """Return server metadata for clients and harnesses."""
            return self._server_info_impl()

    def get_app(self) -> FastMCP:
        """Get the FastMCP application instance."""
        return self.app

    # Implementation methods that delegate to business engine
    def _pixi_run_task_impl(
        self,
        task_name: str,
        args: list[str] = [],
        working_dir: str | None = None,
        environment: str | None = None,
        manifest_path: str | None = None,
        timeout: int = 300,
        background: bool = False,
        output_file: str | None = None,
    ) -> dict[str, Any]:
        if background:
            return self.business_engine.pixi_service.run_task_background(
                task_name,
                args,
                working_dir,
                environment=environment,
                manifest_path=manifest_path,
                output_file=output_file,
            )
        return self.business_engine.pixi_service.run_task(
            task_name,
            args,
            working_dir,
            timeout,
            environment=environment,
            manifest_path=manifest_path,
        )

    def _pixi_task_status_impl(
        self,
        job_id: str,
        tail_lines: int = 50,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.get_job_status(job_id, tail_lines)

    def _pixi_wait_impl(
        self,
        job_id: str,
        wait_s: float = 15,
        result_contains: list[str] | None = None,
        max_result_lines: int = 25,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.wait_for_job(
            job_id, wait_s, result_contains, max_result_lines
        )

    def _pixi_search_impl(
        self,
        spec: str,
        channels: list[str] | None = None,
        platform: str | None = None,
        limit: int = 5,
        timeout: int = 60,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.search_packages(
            spec, channels, platform, limit, timeout
        )

    def _pixi_exec_impl(
        self,
        tool: str,
        args: list[str] | None = None,
        specs: list[str] | None = None,
        channels: list[str] | None = None,
        working_dir: str | None = None,
        timeout: int = 300,
        background: bool = False,
        output_file: str | None = None,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.exec_tool(
            tool, args, specs, channels, working_dir, timeout, background, output_file
        )

    def _conda_smithy_lint_impl(
        self,
        recipe_dir: str,
        conda_forge: bool = True,
        feedstock_dir: str | None = None,
        timeout: int = 300,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.conda_smithy_lint(
            recipe_dir, conda_forge, feedstock_dir, timeout
        )

    def _conda_smithy_rerender_impl(
        self,
        feedstock_dir: str,
        commit: str = "none",
        no_check_uptodate: bool = False,
        timeout: int = 600,
        background: bool = False,
        output_file: str | None = None,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.conda_smithy_rerender(
            feedstock_dir, commit, no_check_uptodate, timeout, background, output_file
        )

    def _conda_smithy_rerender_result_impl(
        self, job_id: str, tail_lines: int = 30
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.conda_smithy_rerender_result(job_id, tail_lines)

    def _rattler_build_build_impl(
        self,
        recipe: str,
        variant_config: list[str] | None = None,
        target_platform: str | None = None,
        output_dir: str | None = None,
        channels: list[str] | None = None,
        skip_existing: str | None = None,
        test: str | None = None,
        extra_args: list[str] | None = None,
        working_dir: str = ".",
        background: bool = True,
        output_file: str | None = None,
        timeout: int = 3600,
        specs: list[str] | None = None,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.rattler_build_build(
            recipe,
            variant_config,
            target_platform,
            output_dir,
            channels,
            skip_existing,
            test,
            extra_args,
            working_dir,
            background,
            output_file,
            timeout,
            specs,
        )

    def _rattler_build_test_impl(
        self,
        package_file: str,
        channels: list[str] | None = None,
        extra_args: list[str] | None = None,
        working_dir: str = ".",
        background: bool = True,
        output_file: str | None = None,
        timeout: int = 1800,
        specs: list[str] | None = None,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.rattler_build_test(
            package_file,
            channels,
            extra_args,
            working_dir,
            background,
            output_file,
            timeout,
            specs,
        )

    def _rattler_build_result_impl(self, job_id: str, context_lines: int = 20) -> dict[str, Any]:
        return self.business_engine.pixi_service.rattler_build_result(job_id, context_lines)

    def _pixi_list_tasks_impl(
        self,
        working_dir: str | None = None,
        environment: str | None = None,
        manifest_path: str | None = None,
    ) -> dict[str, Any]:
        if manifest_path is None:
            return self.business_engine.pixi_service.list_tasks(
                working_dir, environment=environment
            )
        return self.business_engine.pixi_service.list_tasks(
            working_dir, environment=environment, manifest_path=manifest_path
        )

    def _pixi_task_exists_impl(
        self,
        task_name: str,
        working_dir: str | None = None,
        environment: str | None = None,
    ) -> dict[str, Any]:
        exists = self.business_engine.pixi_service.task_exists(
            task_name, working_dir, environment=environment
        )
        return {
            "exists": exists,
            "task_name": task_name,
            "working_dir": working_dir or "current",
            "environment": environment,
        }

    def _pixi_install_impl(
        self,
        working_dir: str | None = None,
        environment: str | None = None,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.install(working_dir, environment=environment)

    def _pixi_update_impl(
        self,
        working_dir: str | None = None,
        packages: list[str] | None = None,
        environment: str | None = None,
        dry_run: bool = False,
        no_install: bool = True,
        json: bool = False,
        timeout: int = 600,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.update(
            working_dir,
            packages=packages,
            environment=environment,
            dry_run=dry_run,
            no_install=no_install,
            json_output=json,
            timeout=timeout,
        )

    def _pixi_info_impl(self, working_dir: str | None = None) -> dict[str, Any]:
        return self.business_engine.pixi_service.get_info(working_dir)

    def _pixi_project_status_impl(self, working_dir: str | None = None) -> dict[str, Any]:
        return self.business_engine.pixi_service.get_project_status(working_dir)

    def _pixi_add_dependency_impl(
        self,
        packages: list[str],
        channel: str | None = None,
        feature: str | None = None,
        platform: list[str] | None = None,
        working_dir: str | None = None,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.add_dependency(
            packages, channel, feature, platform, working_dir
        )

    def _pixi_remove_dependency_impl(
        self,
        packages: list[str],
        feature: str | None = None,
        platform: list[str] | None = None,
        working_dir: str | None = None,
    ) -> dict[str, Any]:
        return self.business_engine.pixi_service.remove_dependency(
            packages, feature, platform, working_dir
        )

    def _pixi_list_dependencies_impl(self, working_dir: str | None = None) -> dict[str, Any]:
        return self.business_engine.pixi_service.list_dependencies(working_dir)

    def _pixi_init_impl(self, path: str, template: str | None = None) -> dict[str, Any]:
        return self.business_engine.pixi_service.init_project(path, template)

    def _server_info_impl(self) -> dict[str, Any]:
        """Build the server_info response payload.

        Surfaces enough metadata for clients to self-identify the server
        and route bug reports without external lookup.
        """
        try:
            from importlib.metadata import version as _pkg_version

            pkg_version = _pkg_version("pixi-task")
        except Exception:
            pkg_version = "0.1.0"

        hidden = self._hidden_tool_names()
        exposed = [name for name in self.tool_registry if name not in hidden]

        return {
            "name": "pixi-task",
            "version": pkg_version,
            "description": (
                "A secure MCP server providing controlled access to pixi tasks "
                "and commands, eliminating agent bash circumvention."
            ),
            "source_url": "https://github.com/Claire-s-Monster/pixi-task",
            "issues_url": "https://github.com/Claire-s-Monster/pixi-task/issues",
            "transport": self.transport,
            "tool_count": len(exposed),
            "registry_size": len(self.tool_registry),
            "hidden_tools": hidden,
            "protocol_version": "2024-11-05",
        }


def apply_token_limits(result: Any, tool_name: str) -> Any:
    """
    Apply intelligent token limits to tool responses.

    - Preserve critical information
    - Truncate verbose details
    - Add truncation indicators
    - Maintain JSON structure
    """
    MAX_TOKENS = 2000  # Conservative limit

    if isinstance(result, dict):
        serialized = json.dumps(result, indent=2)
        if len(serialized) <= MAX_TOKENS * 4:  # Rough token estimate (4 chars per token)
            return result

        # Intelligent truncation logic
        return truncate_intelligently(result, MAX_TOKENS, tool_name)

    return result


def truncate_intelligently(
    result: Dict[str, Any], max_tokens: int, tool_name: str
) -> Dict[str, Any]:
    """
    Intelligently truncate tool responses while preserving critical information.

    Priority order:
    1. Status/success indicators
    2. Error messages
    3. Core data (first few items)
    4. Metadata
    5. Verbose details (truncated)
    """
    # Always preserve these critical keys
    critical_keys = {
        "success",
        "error",
        "status",
        "exists",
        "is_pixi_project",
        "task_name",
        "tool",
    }
    preserved = {}

    # First pass: preserve critical information
    for key in critical_keys:
        if key in result:
            preserved[key] = result[key]

    # Second pass: add core data with limits

    for key, value in result.items():
        if key in critical_keys:
            continue

        if isinstance(value, dict) and len(value) > 10:
            # Truncate large dictionaries
            truncated = dict(list(value.items())[:5])
            truncated["_truncated"] = f"showing 5/{len(value)} items"
            preserved[key] = truncated
        elif isinstance(value, list) and len(value) > 10:
            # Truncate large lists
            preserved[key] = value[:5] + [f"_truncated: showing 5/{len(value)} items"]
        elif isinstance(value, str) and len(value) > 500:
            # Truncate long strings
            preserved[key] = value[:400] + f"... [truncated {len(value) - 400} chars]"
        else:
            preserved[key] = value

        # Check if we're approaching token limit
        current_size = len(json.dumps(preserved))
        if current_size > max_tokens * 3:  # Conservative check
            break

    preserved["_token_limited"] = f"Response optimized for context efficiency by {tool_name}"
    return preserved
