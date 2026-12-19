"""Deterministic circuit breaker (CLOSED -> OPEN -> HALF_OPEN) for backends."""

import time
from collections.abc import Callable
from threading import Lock

from gateway.domain.models import CircuitState


class CircuitBreaker:
    """Thread-safe circuit breaker with injectable monotonic clock."""

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        recovery_timeout_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if recovery_timeout_s <= 0:
            raise ValueError("recovery_timeout_s must be > 0")

        self._failure_threshold = failure_threshold
        self._recovery_timeout_s = recovery_timeout_s
        self._clock = clock
        self._lock = Lock()

        self._state: CircuitState = CircuitState.CLOSED
        self._consecutive_failures: int = 0
        self._opened_at: float | None = None
        self._half_open_probe_in_flight: bool = False

    @property
    def state(self) -> CircuitState:
        """Return current state, promoting OPEN -> HALF_OPEN after cooldown."""
        with self._lock:
            self._maybe_promote_locked()
            return self._state

    @property
    def consecutive_failures(self) -> int:
        with self._lock:
            return self._consecutive_failures

    def allow_request(self) -> bool:
        """Return True if a request may proceed to the protected backend."""
        with self._lock:
            self._maybe_promote_locked()
            if self._state is CircuitState.CLOSED:
                return True
            if self._state is CircuitState.HALF_OPEN and not self._half_open_probe_in_flight:
                self._half_open_probe_in_flight = True
                return True
            return False

    def record_success(self) -> None:
        """Reset breaker to CLOSED after a successful response."""
        with self._lock:
            self._state = CircuitState.CLOSED
            self._consecutive_failures = 0
            self._opened_at = None
            self._half_open_probe_in_flight = False

    def record_failure(self) -> None:
        """Track failure and open the circuit when threshold is reached or probe fails."""
        with self._lock:
            self._consecutive_failures += 1
            if (
                self._state is CircuitState.HALF_OPEN
                or self._consecutive_failures >= self._failure_threshold
            ):
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()
                self._half_open_probe_in_flight = False

    def reset(self) -> None:
        """Manually restore breaker to CLOSED state."""
        with self._lock:
            self._state = CircuitState.CLOSED
            self._consecutive_failures = 0
            self._opened_at = None
            self._half_open_probe_in_flight = False

    def _maybe_promote_locked(self) -> None:
        if (
            self._state is CircuitState.OPEN
            and self._opened_at is not None
            and (self._clock() - self._opened_at) >= self._recovery_timeout_s
        ):
            self._state = CircuitState.HALF_OPEN
            self._half_open_probe_in_flight = False
