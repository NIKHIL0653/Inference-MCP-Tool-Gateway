"""Unit tests for 12-Factor config validation and structured logging setup."""

import json
import logging

import pytest
from pydantic import SecretStr, ValidationError

from gateway.config import Settings, get_settings
from gateway.infra.logging import configure_logging, get_logger


def test_default_settings_load_in_local_mode() -> None:
    settings = Settings()
    assert settings.app_env == "local"
    assert settings.inference_backend == "mock"
    assert settings.vllm_connect_timeout_s == 2.5
    assert "get_model_health" in settings.allowed_tool_names


def test_invalid_log_level_rejected() -> None:
    with pytest.raises(ValidationError, match="LOG_LEVEL"):
        Settings(log_level="VERBOSE")


def test_prod_fails_fast_without_secrets() -> None:
    with pytest.raises(ValidationError, match="GATEWAY_API_KEY"):
        Settings(app_env="prod", gateway_api_key=SecretStr("dev-local-key"))

    with pytest.raises(ValidationError, match="FALLBACK_API_KEY"):
        Settings(
            app_env="prod",
            gateway_api_key=SecretStr("strong-key"),
            fallback_api_key=SecretStr(""),
        )

    with pytest.raises(ValidationError, match="GCP_PROJECT_ID"):
        Settings(
            app_env="prod",
            gateway_api_key=SecretStr("strong-key"),
            fallback_api_key=SecretStr("fallback-key"),
            metrics_backend="bigquery",
            gcp_project_id="",
        )


def test_prod_accepts_valid_config() -> None:
    settings = Settings(
        app_env="prod",
        gateway_api_key=SecretStr("strong-key"),
        fallback_api_key=SecretStr("fallback-key"),
        metrics_backend="bigquery",
        gcp_project_id="my-gcp-project",
    )
    assert settings.gcp_project_id == "my-gcp-project"


def test_prod_vertex_adc_skips_static_fallback_key() -> None:
    settings = Settings(
        app_env="prod",
        gateway_api_key=SecretStr("strong-key"),
        use_vertex_adc=True,
        fallback_api_key=SecretStr(""),
        metrics_backend="bigquery",
        gcp_project_id="project-f7dbacd9-8e41-418c-8f2",
    )
    assert settings.use_vertex_adc is True


def test_get_settings_is_cached() -> None:
    get_settings.cache_clear()
    first = get_settings()
    second = get_settings()
    assert first is second


def test_structured_json_logging_output(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(log_level="INFO", log_format="json")
    log = get_logger("test.slice1")
    log.info("gateway_started", request_id="req-123", latency_ms=4.2)

    captured = capsys.readouterr().out.strip()
    payload = json.loads(captured.splitlines()[-1])
    assert payload["event"] == "gateway_started"
    assert payload["request_id"] == "req-123"
    assert payload["latency_ms"] == 4.2
    assert payload["level"] == "info"
    assert logging.getLogger().level == logging.INFO
