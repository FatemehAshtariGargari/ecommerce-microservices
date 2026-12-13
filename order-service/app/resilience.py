"""Fault-tolerance primitives: retry with exponential backoff + jitter, and a circuit breaker.

They are implemented in pure Python (no external library) so that their behaviour is explicit and fully
unit-testable with an injected clock. They mirror the semantics of Resilience4j:

    Retry( CircuitBreaker( remote_call ) )

* Every attempt goes through the breaker, so repeated failures open it.
* While the breaker is OPEN, calls fail immediately with CircuitOpenError and are NOT retried.
"""
import logging
import random
import threading
import time
from typing import Callable, Optional, Tuple, Type, TypeVar

from prometheus_client import Counter, Gauge

log = logging.getLogger(__name__)

T = TypeVar("T")

CLOSED, HALF_OPEN, OPEN = "closed", "half_open", "open"
_STATE_VALUE = {CLOSED: 0, HALF_OPEN: 1, OPEN: 2}

BREAKER_STATE = Gauge("circuit_breaker_state", "0=closed 1=half_open 2=open", ["name"])
BREAKER_REJECTED = Counter("circuit_breaker_rejected_total", "Calls rejected while the breaker is open", ["name"])
RETRIES = Counter("outbound_retries_total", "Retry attempts made against a dependency", ["target"])


class TransientError(Exception):
    """A failure that might disappear on its own (timeout, connection error, HTTP 5xx)."""


class NotDelivered(TransientError):
    """The request never reached the server (connection refused / connect timeout).

    Safe to retry even for non-idempotent operations such as 'reserve stock'.
    """


class CircuitOpenError(Exception):
    """Raised instead of calling a dependency whose breaker is open."""

    def __init__(self, name: str):
        super().__init__("circuit breaker '%s' is open" % name)
        self.name = name


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
        half_open_max_calls: int = 1,
        failure_types: Tuple[Type[BaseException], ...] = (TransientError,),
        clock: Callable[[], float] = time.monotonic,
    ):
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_max_calls = half_open_max_calls
        self.failure_types = failure_types
        self._clock = clock
        self._lock = threading.Lock()
        self._state = CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._half_open_inflight = 0
        BREAKER_STATE.labels(name).set(0)

    # -- state handling ------------------------------------------------------------------------
    @property
    def state(self) -> str:
        with self._lock:
            self._maybe_half_open()
            return self._state

    def _set(self, state: str) -> None:
        if state != self._state:
            log.warning("circuit breaker '%s': %s -> %s", self.name, self._state, state)
        self._state = state
        BREAKER_STATE.labels(self.name).set(_STATE_VALUE[state])

    def _maybe_half_open(self) -> None:
        if self._state == OPEN and self._clock() - self._opened_at >= self.recovery_timeout:
            self._half_open_inflight = 0
            self._set(HALF_OPEN)

    def _before_call(self) -> bool:
        """Returns True when the call is a half-open trial call."""
        with self._lock:
            self._maybe_half_open()
            if self._state == OPEN:
                BREAKER_REJECTED.labels(self.name).inc()
                raise CircuitOpenError(self.name)
            if self._state == HALF_OPEN:
                if self._half_open_inflight >= self.half_open_max_calls:
                    BREAKER_REJECTED.labels(self.name).inc()
                    raise CircuitOpenError(self.name)
                self._half_open_inflight += 1
                return True
            return False

    def _on_success(self, trial: bool) -> None:
        with self._lock:
            if trial:
                self._half_open_inflight -= 1
            self._failures = 0
            self._set(CLOSED)

    def _on_failure(self, trial: bool) -> None:
        with self._lock:
            if trial:
                self._half_open_inflight -= 1
                self._trip()
                return
            self._failures += 1
            if self._failures >= self.failure_threshold:
                self._trip()

    def _trip(self) -> None:
        self._opened_at = self._clock()
        self._failures = 0
        self._set(OPEN)

    # -- public API ----------------------------------------------------------------------------
    def call(self, fn: Callable[[], T]) -> T:
        trial = self._before_call()
        try:
            result = fn()
        except self.failure_types:
            self._on_failure(trial)
            raise
        except BaseException:
            # Business errors (4xx etc.) prove the dependency is alive: they count as successes.
            self._on_success(trial)
            raise
        self._on_success(trial)
        return result


def retry_call(
    fn: Callable[[], T],
    target: str,
    attempts: int = 3,
    base_delay: float = 0.2,
    max_delay: float = 2.0,
    retry_on: Tuple[Type[BaseException], ...] = (TransientError,),
    sleep: Callable[[float], None] = time.sleep,
    rand: Callable[[], float] = random.random,
) -> T:
    """Run fn(), retrying on `retry_on` with exponential backoff and full jitter."""
    last: Optional[BaseException] = None
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except retry_on as exc:
            last = exc
            if attempt == attempts:
                break
            RETRIES.labels(target).inc()
            delay = rand() * min(max_delay, base_delay * (2 ** (attempt - 1)))
            log.warning("retrying %s (attempt %d/%d) in %.2fs after: %s", target, attempt, attempts, delay, exc)
            sleep(delay)
    assert last is not None
    raise last
