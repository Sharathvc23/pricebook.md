"""Error type shared by every stage. Each error carries a registered reason code (SPEC.md §14)."""

from __future__ import annotations


class PricebookError(ValueError):
    """A document, request or key set was refused. ``reason`` is a registered reason code."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


class ToolError(ValueError):
    """A problem in something the tooling was given, outside the reason codes of the standard.

    ``hint`` says what to change. The command line prints both.
    """

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
