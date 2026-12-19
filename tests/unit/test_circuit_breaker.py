"""Unit tests for CircuitBreaker state transitions and recovery semantics."""

import pytest

from gateway.domain import CircuitBreaker, CircuitState


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_breaker_invalid_args() -> None:
    with pytest.raises(ValueError, match="failure_threshold"):
        CircuitBreaker(failure_threshold=0)
    with pytest.raises(ValueError, match="recovery_timeout_s"):
        CircuitBreaker(recovery_timeout_s=0)


def test_closed_to_open_after_threshold() -> None:
    clock = FakeClock()
    cb = CircuitBreaker(failure_threshold=3, recovery_timeout_s=10.0, clock=clock)

    assert cb.state is CircuitState.CLOSED
    assert cb.allow_request() is True

    cb.record_failure()
    cb.record_failure()
    assert cb.state is CircuitState.CLOSED
    assert cb.consecutive_failures == 2

    cb.record_failure()
    assert cb.state is CircuitState.OPEN
    assert cb.allow_request() is False


def test_open_to_half_open_single_probe_then_closed() -> None:
    clock = FakeClock()
    cb = CircuitBreaker(failure_threshold=2, recovery_timeout_s=15.0, clock=clock)

    cb.record_failure()
    cb.record_failure()
    assert cb.state is CircuitState.OPEN

    clock.advance(14.9)
    assert cb.state is CircuitState.OPEN
    assert cb.allow_request() is False

    clock.advance(0.1)
    assert cb.state is CircuitState.HALF_OPEN
    # Only a single probe request is allowed while half-open
    assert cb.allow_request() is True
    assert cb.allow_request() is False

    cb.record_success()
    assert cb.state is CircuitState.CLOSED
    assert cb.consecutive_failures == 0
    assert cb.allow_request() is True


def test_half_open_failure_reopens_circuit() -> None:
    clock = FakeClock()
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout_s=5.0, clock=clock)

    cb.record_failure()
    assert cb.state is CircuitState.OPEN

    clock.advance(5.0)
    assert cb.allow_request() is True
    cb.record_failure()
    assert cb.state is CircuitState.OPEN
    assert cb.allow_request() is False


def test_reset_restores_closed_state() -> None:
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout_s=30.0)
    cb.record_failure()
    assert cb.state is CircuitState.OPEN

    cb.reset()
    assert cb.state is CircuitState.CLOSED
    assert cb.consecutive_failures == 0
    assert cb.allow_request() is True
