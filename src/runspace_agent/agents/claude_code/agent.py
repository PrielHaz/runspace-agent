"""ClaudeCodeAgent -- FilesystemAgent implementation using the Claude Agent SDK.

Requires the optional ``claude-code-sdk`` dependency::

    uv pip install runspace-agent[claude]
"""

from __future__ import annotations

import dataclasses
import logging
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from runspace_agent.agents.base import AgentResult, Workspace
from runspace_agent.agents.claude_code.defaults import (
    DEFAULT_ALLOWED_TOOLS,
    DEFAULT_DISALLOWED_TOOLS,
    DEFAULT_MAX_TURNS,
    DEFAULT_SYSTEM_PROMPT,
)
from runspace_agent.agents.claude_code.stderr_capture import StderrTail

if TYPE_CHECKING:
    from claude_code_sdk import ClaudeCodeOptions

logger = logging.getLogger(__name__)


class ClaudeCodeAgent:
    """Run a Claude Code agent inside a :class:`Workspace`.

    This is the built-in :class:`~runspace_agent.agents.base.FilesystemAgent`
    implementation backed by the Claude Agent SDK.

    Users pass a :class:`~claude_code_sdk.ClaudeCodeOptions` object to
    configure the agent.  The agent **enforces** the following fields
    regardless of what the user sets:

    * ``permission_mode`` → ``"bypassPermissions"`` (headless container)
    * ``cwd`` → from the workspace (sandbox boundary)
    * ``system_prompt`` → headless system prompt (no interactive prompts)
    * ``disallowed_tools`` → interactive/scheduling tools disabled for headless
    * ``hooks`` → from the workspace (sandbox enforcement)

    If the user does not set ``allowed_tools`` or ``max_turns``, sensible
    defaults are applied.

    Parameters:
        options: A :class:`~claude_code_sdk.ClaudeCodeOptions` instance.
            When ``None``, a bare default is created at run time.
    """

    skills_folder_name: str = ".claude/skills"

    # The "-a" value for `npx skills add`, used to install per-run remote_skills.
    npx_agent_name: str = "claude-code"

    # Repo-root-relative path to bundled skills.  Computed once at module load.
    _DEFAULT_SKILLS_DIR: Path = (
        Path(__file__).resolve().parent.parent.parent.parent.parent / ".claude" / "skills"
    )

    def __init__(self, options: ClaudeCodeOptions | None = None) -> None:
        self._user_options = options
        self.default_skills_dir: Path | None = self._DEFAULT_SKILLS_DIR

    async def run(self, workspace: Workspace) -> AgentResult:
        """Execute the Claude Code agent inside *workspace*."""
        query, ClaudeCodeOptions = self._import_sdk()
        # Capture the agent process's stderr so we can surface the real error
        # in AgentResult.error if the CLI crashes (see _build_effective_options).
        stderr_capture = StderrTail(forward=sys.stderr)
        options = self._build_effective_options(ClaudeCodeOptions, workspace, stderr_capture)
        return await self._run_agent(query, options, workspace, stderr_capture)

    def _build_effective_options(
        self,
        ClaudeCodeOptions: type,
        workspace: Workspace,
        stderr_capture: StderrTail | None = None,
    ) -> Any:
        """Merge user options with enforced sandbox overrides.

        Priority (highest to lowest):
        1. Enforced fields (always override, non-negotiable)
        2. User-provided fields (from self._user_options)
        3. Sensible defaults (only if user left field at dataclass default)
        """
        base = self._user_options if self._user_options is not None else ClaudeCodeOptions()

        overrides: dict[str, Any] = {}

        # Defaults: fill in only if user did not set them
        if not base.allowed_tools:
            overrides["allowed_tools"] = list(DEFAULT_ALLOWED_TOOLS)

        if base.max_turns is None:
            overrides["max_turns"] = DEFAULT_MAX_TURNS

        # Enforced fields: always override regardless of user input
        overrides["permission_mode"] = "bypassPermissions"
        overrides["cwd"] = str(workspace.cwd)
        overrides["system_prompt"] = DEFAULT_SYSTEM_PROMPT
        overrides["disallowed_tools"] = list(DEFAULT_DISALLOWED_TOOLS)

        if workspace.hooks:
            overrides["hooks"] = self._build_sdk_hooks(workspace.hooks)

        # Route the CLI's stderr into our bounded capture.  The SDK only pipes
        # stderr to ``debug_stderr`` when the ``debug-to-stderr`` flag is
        # present in ``extra_args``; otherwise the child's stderr is inherited
        # and unreachable, and ProcessError carries only a useless placeholder.
        if stderr_capture is not None:
            extra_args = dict(getattr(base, "extra_args", None) or {})
            extra_args.setdefault("debug-to-stderr", None)
            overrides["extra_args"] = extra_args
            overrides["debug_stderr"] = stderr_capture

        return dataclasses.replace(base, **overrides)

    async def _run_agent(
        self,
        query: Any,
        options: Any,
        workspace: Workspace,
        stderr_capture: StderrTail | None = None,
    ) -> AgentResult:
        """Iterate the agent loop with pre-built options.

        If the underlying CLI process crashes, the SDK raises (e.g.
        ``ProcessError``).  Rather than letting that propagate as a bare
        exception, we return a failed :class:`AgentResult` whose ``error``
        includes the tail of the agent's actual stderr, so API clients can
        diagnose without access to the server host.
        """
        from runspace_agent.agents.claude_code.serializer import serialize_messages

        messages: list[Any] = []
        total_tokens = 0
        total_cost_usd: float | None = None
        start_ms = int(time.time() * 1000)

        try:
            async for message in query(
                prompt=workspace.prompt,
                options=options,
            ):
                messages.append(message)

                if type(message).__name__ == "ResultMessage":
                    usage = getattr(message, "usage", None)
                    if isinstance(usage, dict):
                        total_tokens += usage.get("input_tokens", 0)
                        total_tokens += usage.get("output_tokens", 0)
                    cost = getattr(message, "total_cost_usd", None)
                    if cost is not None:
                        total_cost_usd = cost
        except Exception as exc:
            duration_ms = int(time.time() * 1000) - start_ms
            error = self._format_agent_error(exc, stderr_capture)
            logger.error("Claude Code agent failed: %s", error)
            return AgentResult(
                success=False,
                messages=messages,
                conversation=serialize_messages(messages),
                total_tokens=total_tokens,
                total_cost_usd=total_cost_usd,
                duration_ms=duration_ms,
                error=error,
            )

        duration_ms = int(time.time() * 1000) - start_ms
        return AgentResult(
            success=True,
            messages=messages,
            conversation=serialize_messages(messages),
            total_tokens=total_tokens,
            total_cost_usd=total_cost_usd,
            duration_ms=duration_ms,
        )

    _SDK_STDERR_PLACEHOLDER = "Check stderr output for details"

    @classmethod
    def _format_agent_error(cls, exc: Exception, stderr_capture: StderrTail | None) -> str:
        """Build a diagnostic error string from *exc* plus captured stderr.

        The SDK's ``ProcessError`` bakes a ``stderr`` blob into its message —
        which in the crash case is only the ``"Check stderr output for
        details"`` placeholder.  We strip that baked-in block and append the
        tail of the agent's *real* stderr, which is the actionable output.
        """
        msg = str(exc)
        tail = stderr_capture.tail() if stderr_capture is not None else ""

        # ProcessError formats its `stderr` attr into the message as
        # "\nError output: <stderr>".  Drop it when it's the useless
        # placeholder, or when we have the real captured tail to show instead.
        exc_stderr = getattr(exc, "stderr", None)
        if exc_stderr and (exc_stderr == cls._SDK_STDERR_PLACEHOLDER or tail):
            msg = msg.replace(f"\nError output: {exc_stderr}", "").rstrip()

        parts = [f"{type(exc).__name__}: {msg}"]
        if tail and tail != cls._SDK_STDERR_PLACEHOLDER:
            parts.append(f"\n--- agent stderr (tail) ---\n{tail}")

        return "".join(parts)

    @staticmethod
    def _build_sdk_hooks(hooks: dict[str, list[Any]]) -> dict[str, list[Any]]:
        """Convert intermediate hooks format to SDK HookMatcher objects."""
        from claude_code_sdk.types import HookMatcher

        sdk_hooks: dict[str, list[Any]] = {}
        for event_name, matchers in hooks.items():
            sdk_hooks[event_name] = [
                HookMatcher(
                    matcher=m["matcher"],
                    hooks=[m["hook_fn"]],
                )
                for m in matchers
            ]
        return sdk_hooks

    @staticmethod
    def _import_sdk() -> tuple[Any, Any]:
        """Lazily import the Claude Agent SDK.

        Raises :class:`ImportError` with a helpful message when the
        optional dependency is missing.
        """
        try:
            from claude_code_sdk import ClaudeCodeOptions, query
        except ImportError:
            raise ImportError(
                "ClaudeCodeAgent requires the 'claude-code-sdk' package. "
                "Install it with:  uv pip install claude-code-sdk"
            ) from None
        return query, ClaudeCodeOptions
