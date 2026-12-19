"""Unit tests for ToolCallPolicy allowlist and budget guardrails."""

import pytest

from gateway.domain import BudgetExceededError, ToolCallPolicy, ToolPolicyError


def test_policy_invalid_limits() -> None:
    with pytest.raises(ValueError, match="max_tool_calls"):
        ToolCallPolicy(allowed_tools=["a"], max_tool_calls=-1)
    with pytest.raises(ValueError, match="max_output_tokens"):
        ToolCallPolicy(allowed_tools=["a"], max_output_tokens=0)


def test_allows_whitelisted_tool_within_budget() -> None:
    policy = ToolCallPolicy(
        allowed_tools=["get_model_health", "query_inference_metrics"],
        max_tool_calls=2,
        max_output_tokens=512,
    )
    assert policy.allowed_tools == frozenset({"get_model_health", "query_inference_metrics"})
    policy.validate_tool_call("get_model_health", calls_so_far=0)
    policy.validate_tool_call("query_inference_metrics", calls_so_far=1)
    policy.validate_output_tokens(512)


def test_denies_unknown_tool() -> None:
    policy = ToolCallPolicy(allowed_tools=["get_model_health"])
    with pytest.raises(ToolPolicyError, match="not in the read-only allowlist"):
        policy.validate_tool_call("drop_database")


def test_denies_exceeded_tool_budget() -> None:
    policy = ToolCallPolicy(allowed_tools=["get_model_health"], max_tool_calls=2)
    with pytest.raises(BudgetExceededError, match="budget exceeded"):
        policy.validate_tool_call("get_model_health", calls_so_far=2)


def test_denies_negative_calls_so_far() -> None:
    policy = ToolCallPolicy(allowed_tools=["get_model_health"])
    with pytest.raises(ValueError, match="calls_so_far"):
        policy.validate_tool_call("get_model_health", calls_so_far=-1)


def test_denies_excessive_output_tokens() -> None:
    policy = ToolCallPolicy(allowed_tools=["get_model_health"], max_output_tokens=256)
    with pytest.raises(BudgetExceededError, match="exceeds cap"):
        policy.validate_output_tokens(257)
