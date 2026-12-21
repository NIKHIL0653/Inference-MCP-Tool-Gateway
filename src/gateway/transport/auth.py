"""Bearer API-key authentication deriving caller identity server-side."""

import hashlib
import hmac

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from gateway.domain.exceptions import AuthenticationError

_bearer_scheme = HTTPBearer(auto_error=False)


def _derive_caller_id(api_key: str) -> str:
    """Stable non-reversible caller identifier derived from verified API key."""
    digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]
    return f"key:{digest}"


async def require_caller_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),  # noqa: B008
) -> str:
    """Verify bearer token with constant-time compare and return caller_id."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Missing or malformed Bearer Authorization header")

    expected: str = request.app.state.gateway.settings.gateway_api_key.get_secret_value().strip()
    provided = credentials.credentials.strip()
    if not expected or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise AuthenticationError("Invalid API key")

    return _derive_caller_id(provided)
