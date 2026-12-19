"""Typed domain exceptions mapped to structured HTTP error responses."""

from typing import Any


class GatewayError(Exception):
    """Base exception for all gateway domain errors."""

    error_code: str = "gateway_error"
    status_code: int = 500

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,  # Any: arbitrary JSON-serializable error metadata
    ) -> None:
        super().__init__(message)
        self.message = message
        if error_code is not None:
            self.error_code = error_code
        if status_code is not None:
            self.status_code = status_code
        self.details: dict[str, Any] = details or {}  # Any: arbitrary JSON-serializable metadata

    def to_payload(self, request_id: str | None = None) -> dict[str, Any]:  # Any: JSON payload
        """Serialize error into a consistent JSON response body."""
        payload: dict[str, Any] = {
            "error": {
                "code": self.error_code,
                "message": self.message,
                "details": self.details,
            }
        }
        if request_id is not None:
            payload["request_id"] = request_id
        return payload


class AuthenticationError(GatewayError):
    """Raised when caller credentials are missing or invalid."""

    error_code = "authentication_failed"
    status_code = 401


class ToolPolicyError(GatewayError):
    """Raised when a tool call violates the allowlist or read-only policy."""

    error_code = "tool_policy_violation"
    status_code = 403


class BudgetExceededError(GatewayError):
    """Raised when token or tool-call iteration limits are exceeded."""

    error_code = "budget_exceeded"
    status_code = 429


class BackendUnavailableError(GatewayError):
    """Raised when no inference backend can serve the request."""

    error_code = "backend_unavailable"
    status_code = 503


class InferenceTimeoutError(GatewayError):
    """Raised when an inference or tool call exceeds its timeout budget."""

    error_code = "inference_timeout"
    status_code = 504
