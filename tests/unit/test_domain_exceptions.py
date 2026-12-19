"""Unit tests for domain exceptions and Clean Architecture import boundaries."""

import ast
from pathlib import Path

from gateway.domain import (
    AuthenticationError,
    BackendUnavailableError,
    BudgetExceededError,
    GatewayError,
    InferenceTimeoutError,
    ToolPolicyError,
)

FORBIDDEN_DOMAIN_IMPORTS = {
    "fastapi",
    "starlette",
    "sse_starlette",
    "httpx",
    "openai",
    "google",
    "duckdb",
    "langfuse",
    "opentelemetry",
    "mcp",
    "structlog",
}


def test_exception_status_codes_and_payload() -> None:
    assert AuthenticationError("bad key").status_code == 401
    assert ToolPolicyError("denied").status_code == 403
    assert BudgetExceededError("limit").status_code == 429
    assert BackendUnavailableError("down").status_code == 503
    assert InferenceTimeoutError("slow").status_code == 504

    err = GatewayError("boom", error_code="custom_code", status_code=502, details={"k": "v"})
    payload = err.to_payload(request_id="req-99")
    assert payload == {
        "error": {"code": "custom_code", "message": "boom", "details": {"k": "v"}},
        "request_id": "req-99",
    }

    payload_no_id = GatewayError("boom").to_payload()
    assert "request_id" not in payload_no_id


def test_domain_layer_has_no_infra_or_framework_imports() -> None:
    domain_dir = Path("src/gateway/domain")
    py_files = sorted(domain_dir.glob("*.py"))
    assert len(py_files) >= 6

    violations: list[str] = []
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in FORBIDDEN_DOMAIN_IMPORTS:
                        violations.append(f"{path}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in FORBIDDEN_DOMAIN_IMPORTS:
                    violations.append(f"{path}: from {node.module} import ...")

    assert violations == [], f"Forbidden domain imports found: {violations}"
