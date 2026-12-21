"""Google Cloud Application Default Credentials (ADC) token providers for GCP services."""

from collections.abc import Callable
from threading import Lock
from typing import Any


def create_vertex_token_provider() -> Callable[[], str]:
    """Return a thread-safe callable yielding a fresh GCP OAuth bearer token."""
    import google.auth
    from google.auth.transport.requests import Request

    credentials: Any
    credentials, _ = google.auth.default(  # Any: google-auth Credentials union
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    lock = Lock()
    request = Request()

    def _get_token() -> str:
        with lock:
            if not credentials.valid or credentials.expired or not credentials.token:
                credentials.refresh(request)
            token = credentials.token
            if not isinstance(token, str) or not token:
                raise RuntimeError("Failed to obtain Vertex AI OAuth access token from ADC")
            return token

    return _get_token


def create_cloud_run_id_token_provider(audience: str) -> Callable[[], str]:
    """Return a callable minting an IAM OIDC ID token for private Cloud Run services."""
    from google.auth.transport.requests import Request
    from google.oauth2 import id_token

    request = Request()

    def _get_id_token() -> str:
        token = id_token.fetch_id_token(request, audience)
        if not isinstance(token, str) or not token:
            raise RuntimeError(f"Failed to fetch Cloud Run ID token for audience {audience}")
        return token

    return _get_id_token
