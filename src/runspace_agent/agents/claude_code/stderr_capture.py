"""Bounded stderr capture for the Claude Code agent subprocess.

The Claude Agent SDK only pipes the CLI's stderr to a caller-provided
file-like object when ``--debug-to-stderr`` is set (otherwise stderr is
inherited and unreachable from Python).  When the CLI crashes, the SDK
raises ``ProcessError`` with a hardcoded ``stderr="Check stderr output for
details"`` placeholder, so API clients never see the real failure.

:class:`StderrTail` is the file-like object we hand to the SDK.  It keeps a
bounded tail of everything written so we can attach the last N lines to
``AgentResult.error``, and optionally forwards writes to a real stream so
existing server-side log visibility is preserved.
"""

from __future__ import annotations

from collections import deque
from typing import Any

from runspace_agent.agents.claude_code.defaults import (
    STDERR_TAIL_MAX_CHARS,
    STDERR_TAIL_MAX_LINES,
)


class StderrTail:
    """A minimal write-only stream that retains a bounded tail in memory.

    Parameters:
        forward: Optional file-like object to also write to (e.g. the real
            ``sys.stderr``), preserving live log visibility.  Failures while
            forwarding are swallowed so capture never breaks the agent run.
        max_lines: Maximum number of trailing lines to retain.
        max_chars: Maximum number of trailing characters returned by
            :meth:`tail`.
    """

    def __init__(
        self,
        forward: Any | None = None,
        max_lines: int = STDERR_TAIL_MAX_LINES,
        max_chars: int = STDERR_TAIL_MAX_CHARS,
    ) -> None:
        self._forward = forward
        self._lines: deque[str] = deque(maxlen=max_lines)
        self._max_chars = max_chars
        # Accumulates a partial trailing line until its newline arrives.
        self._pending = ""

    def write(self, text: str) -> int:
        """Forward *text* (best-effort) and append it to the bounded tail."""
        if self._forward is not None:
            try:
                self._forward.write(text)
            except Exception:
                # Capturing the tail must never crash the agent run.
                pass

        self._pending += text
        if "\n" in self._pending:
            *complete, self._pending = self._pending.split("\n")
            for line in complete:
                self._lines.append(line)
        return len(text)

    def flush(self) -> None:
        if self._forward is not None:
            try:
                self._forward.flush()
            except Exception:
                pass

    def tail(self) -> str:
        """Return the captured stderr tail, bounded by ``max_chars``."""
        lines = list(self._lines)
        if self._pending:
            lines.append(self._pending)
        text = "\n".join(lines).strip()
        if len(text) > self._max_chars:
            text = text[-self._max_chars :]
        return text
