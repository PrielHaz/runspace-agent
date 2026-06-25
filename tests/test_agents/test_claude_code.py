"""Tests for ClaudeCodeAgent (mocked SDK)."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from unittest.mock import patch

import pytest

from runspace_agent.agents.base import FilesystemAgent, Workspace
from runspace_agent.agents.claude_code.agent import ClaudeCodeAgent
from runspace_agent.agents.claude_code.defaults import (
    DEFAULT_ALLOWED_TOOLS,
    DEFAULT_DISALLOWED_TOOLS,
    DEFAULT_MAX_TURNS,
    DEFAULT_SYSTEM_PROMPT,
)


# ---------------------------------------------------------------------------
# Lightweight stand-in for ClaudeCodeOptions so tests don't need the real SDK
# ---------------------------------------------------------------------------
@dataclass
class _FakeClaudeCodeOptions:
    allowed_tools: list[str] = dataclasses.field(default_factory=list)
    system_prompt: str | None = None
    append_system_prompt: str | None = None
    mcp_servers: dict = dataclasses.field(default_factory=dict)
    permission_mode: str | None = None
    max_turns: int | None = None
    model: str | None = None
    cwd: str | None = None
    env: dict[str, str] = dataclasses.field(default_factory=dict)
    hooks: dict | None = None
    disallowed_tools: list[str] = dataclasses.field(default_factory=list)
    continue_conversation: bool = False
    resume: str | None = None
    permission_prompt_tool_name: str | None = None
    settings: str | None = None
    add_dirs: list = dataclasses.field(default_factory=list)
    extra_args: dict = dataclasses.field(default_factory=dict)
    user: str | None = None
    include_partial_messages: bool = False
    debug_stderr: object = None


def test_claude_code_agent_satisfies_protocol() -> None:
    agent = ClaudeCodeAgent()
    assert isinstance(agent, FilesystemAgent)
    assert agent.skills_folder_name == ".claude/skills"


def test_default_options() -> None:
    agent = ClaudeCodeAgent()
    assert agent._user_options is None


def test_custom_options() -> None:
    opts = _FakeClaudeCodeOptions(model="claude-opus-4-8", max_turns=50)
    agent = ClaudeCodeAgent(options=opts)
    assert agent._user_options is opts
    assert agent._user_options.model == "claude-opus-4-8"
    assert agent._user_options.max_turns == 50


def test_enforced_fields_override(tmp_path) -> None:
    """User-provided permission_mode, cwd, system_prompt are overridden."""
    opts = _FakeClaudeCodeOptions(
        permission_mode="plan",
        cwd="/user/provided/path",
        system_prompt="user prompt",
        model="claude-sonnet-4-6",
    )
    agent = ClaudeCodeAgent(options=opts)
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )

    effective = agent._build_effective_options(_FakeClaudeCodeOptions, workspace)

    # Enforced fields
    assert effective.permission_mode == "bypassPermissions"
    assert effective.cwd == str(tmp_path)
    assert effective.system_prompt == DEFAULT_SYSTEM_PROMPT

    # User fields preserved
    assert effective.model == "claude-sonnet-4-6"


def test_defaults_applied_when_omitted(tmp_path) -> None:
    """Bare options get default allowed_tools and max_turns."""
    agent = ClaudeCodeAgent(options=_FakeClaudeCodeOptions())
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )

    effective = agent._build_effective_options(_FakeClaudeCodeOptions, workspace)

    assert effective.allowed_tools == list(DEFAULT_ALLOWED_TOOLS)
    assert effective.max_turns == DEFAULT_MAX_TURNS


def test_user_allowed_tools_preserved(tmp_path) -> None:
    """User-provided allowed_tools are NOT replaced by defaults."""
    custom_tools = ["Read", "Write", "CustomTool"]
    opts = _FakeClaudeCodeOptions(allowed_tools=custom_tools)
    agent = ClaudeCodeAgent(options=opts)
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )

    effective = agent._build_effective_options(_FakeClaudeCodeOptions, workspace)

    assert effective.allowed_tools == custom_tools


def test_user_max_turns_preserved(tmp_path) -> None:
    """User-provided max_turns is NOT replaced by default."""
    opts = _FakeClaudeCodeOptions(max_turns=50)
    agent = ClaudeCodeAgent(options=opts)
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )

    effective = agent._build_effective_options(_FakeClaudeCodeOptions, workspace)

    assert effective.max_turns == 50


def test_none_options_uses_defaults(tmp_path) -> None:
    """When no options are passed, a bare default is created."""
    agent = ClaudeCodeAgent()
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )

    effective = agent._build_effective_options(_FakeClaudeCodeOptions, workspace)

    assert effective.permission_mode == "bypassPermissions"
    assert effective.allowed_tools == list(DEFAULT_ALLOWED_TOOLS)
    assert effective.max_turns == DEFAULT_MAX_TURNS


@pytest.mark.asyncio
async def test_run_raises_without_sdk(tmp_path) -> None:
    """ClaudeCodeAgent.run raises ImportError when SDK is not installed."""
    agent = ClaudeCodeAgent()
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )
    with patch.dict("sys.modules", {"claude_code_sdk": None}):
        with pytest.raises(ImportError, match="claude-code-sdk"):
            await agent.run(workspace)


def test_allowed_tools_are_comprehensive() -> None:
    expected = {
        "Read",
        "Write",
        "Edit",
        "Bash",
        "Glob",
        "Grep",
        "Skill",
        "WebSearch",
        "WebFetch",
        "Agent",
        "LSP",
    }
    assert set(DEFAULT_ALLOWED_TOOLS) == expected


def test_disallowed_tools_always_enforced(tmp_path) -> None:
    """disallowed_tools is enforced even when user provides their own."""
    opts = _FakeClaudeCodeOptions(disallowed_tools=["OnlyThis"])
    agent = ClaudeCodeAgent(options=opts)
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )
    effective = agent._build_effective_options(_FakeClaudeCodeOptions, workspace)
    assert effective.disallowed_tools == list(DEFAULT_DISALLOWED_TOOLS)


def test_disallowed_tools_applied_by_default(tmp_path) -> None:
    """Bare options get the default disallowed_tools."""
    agent = ClaudeCodeAgent()
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )
    effective = agent._build_effective_options(_FakeClaudeCodeOptions, workspace)
    assert "AskUserQuestion" in effective.disallowed_tools
    assert "EnterPlanMode" in effective.disallowed_tools
    assert "Monitor" in effective.disallowed_tools


def test_disallowed_tools_list_is_complete() -> None:
    """Verify the disallowed tools list contains all expected entries."""
    expected = {
        "AskUserQuestion",
        "EnterPlanMode",
        "ExitPlanMode",
        "EnterWorktree",
        "ExitWorktree",
        "ScheduleWakeup",
        "CronCreate",
        "CronDelete",
        "CronList",
        "Monitor",
    }
    assert set(DEFAULT_DISALLOWED_TOOLS) == expected


# ---------------------------------------------------------------------------
# stderr capture / error surfacing
# ---------------------------------------------------------------------------
from runspace_agent.agents.claude_code.stderr_capture import StderrTail  # noqa: E402


def test_stderr_capture_wired_into_options(tmp_path) -> None:
    """When a capture is provided, debug-to-stderr + debug_stderr are set."""
    agent = ClaudeCodeAgent(options=_FakeClaudeCodeOptions())
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )
    capture = StderrTail()

    effective = agent._build_effective_options(_FakeClaudeCodeOptions, workspace, capture)

    assert "debug-to-stderr" in effective.extra_args
    assert effective.debug_stderr is capture


def test_stderr_capture_preserves_user_extra_args(tmp_path) -> None:
    """User-provided extra_args are kept alongside the injected debug flag."""
    opts = _FakeClaudeCodeOptions(extra_args={"some-flag": "value"})
    agent = ClaudeCodeAgent(options=opts)
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )

    effective = agent._build_effective_options(_FakeClaudeCodeOptions, workspace, StderrTail())

    assert effective.extra_args["some-flag"] == "value"
    assert "debug-to-stderr" in effective.extra_args


def test_stderr_tail_bounded_and_ordered() -> None:
    """StderrTail keeps the trailing lines in order, dropping the oldest."""
    tail = StderrTail(max_lines=3)
    for i in range(10):
        tail.write(f"line {i}\n")
    assert tail.tail() == "line 7\nline 8\nline 9"


def test_stderr_tail_handles_partial_lines() -> None:
    """Text written without a trailing newline is still captured."""
    tail = StderrTail()
    tail.write("partial ")
    tail.write("message")
    assert tail.tail() == "partial message"


def test_stderr_tail_forwards_to_stream() -> None:
    """Writes are forwarded to the wrapped stream (e.g. real stderr)."""
    import io

    sink = io.StringIO()
    tail = StderrTail(forward=sink)
    tail.write("hello\n")
    assert sink.getvalue() == "hello\n"
    assert tail.tail() == "hello"


def test_format_agent_error_appends_stderr_tail() -> None:
    """The real stderr tail is appended to the exception string."""
    tail = StderrTail()
    tail.write("FATAL: out of memory\nheap limit reached\n")
    err = ClaudeCodeAgent._format_agent_error(RuntimeError("Command failed"), tail)
    assert "RuntimeError: Command failed" in err
    assert "out of memory" in err
    assert "heap limit reached" in err


def test_format_agent_error_skips_sdk_placeholder() -> None:
    """The SDK's useless placeholder stderr is not appended."""
    tail = StderrTail()
    tail.write("Check stderr output for details")
    err = ClaudeCodeAgent._format_agent_error(RuntimeError("boom"), tail)
    assert err == "RuntimeError: boom"


@pytest.mark.asyncio
async def test_run_agent_surfaces_error_on_crash(tmp_path) -> None:
    """A crashing query loop yields a failed AgentResult with stderr tail."""
    agent = ClaudeCodeAgent()
    workspace = Workspace(
        editable_dir=tmp_path / "editable",
        context_dir=tmp_path / "context",
        prompt="test",
        skills_dir=None,
        cwd=tmp_path,
    )
    capture = StderrTail()
    capture.write("Error: Node heap OOM at 4096MB\n")

    async def _boom(prompt, options):  # noqa: ANN001
        raise RuntimeError("Command failed with exit code 1")
        yield  # pragma: no cover - makes this an async generator

    result = await agent._run_agent(
        _boom, options=None, workspace=workspace, stderr_capture=capture
    )

    assert result.success is False
    assert "Command failed with exit code 1" in result.error
    assert "Node heap OOM" in result.error
