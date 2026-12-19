"""Allowlist and budget guardrails for MCP tool calls and output tokens."""

from collections.abc import Iterable

from gateway.domain.exceptions import BudgetExceededError, ToolPolicyError


class ToolCallPolicy:
    """Enforces read-only tool allowlist, iteration cap, and output token cap."""

    def __init__(
        self,
        *,
        allowed_tools: Iterable[str],
        max_tool_calls: int = 3,
        max_output_tokens: int = 1024,
    ) -> None:
        if max_tool_calls < 0:
            raise ValueError("max_tool_calls must be >= 0")
        if max_output_tokens < 1:
            raise ValueError("max_output_tokens must be >= 1")

        self._allowed_tools = frozenset(t.strip() for t in allowed_tools if t.strip())
        self._max_tool_calls = max_tool_calls
        self._max_output_tokens = max_output_tokens

    @property
    def allowed_tools(self) -> frozenset[str]:
        return self._allowed_tools

    def validate_tool_call(self, tool_name: str, *, calls_so_far: int = 0) -> None:
        """Raise ToolPolicyError or BudgetExceededError if call is disallowed."""
        if calls_so_far < 0:
            raise ValueError("calls_so_far must be >= 0")

        if tool_name not in self._allowed_tools:
            raise ToolPolicyError(
                f"Tool '{tool_name}' is not in the read-only allowlist",
                details={"tool_name": tool_name},
            )

        if calls_so_far >= self._max_tool_calls:
            raise BudgetExceededError(
                f"Tool call budget exceeded (max {self._max_tool_calls} per request)",
                details={
                    "tool_name": tool_name,
                    "calls_so_far": calls_so_far,
                    "max_tool_calls": self._max_tool_calls,
                },
            )

    def validate_output_tokens(self, requested_max_tokens: int) -> None:
        """Reject requests asking for more output tokens than the policy cap."""
        if requested_max_tokens > self._max_output_tokens:
            raise BudgetExceededError(
                f"Requested max_tokens ({requested_max_tokens}) exceeds cap "
                f"({self._max_output_tokens})",
                details={
                    "requested_max_tokens": requested_max_tokens,
                    "max_output_tokens": self._max_output_tokens,
                },
            )
