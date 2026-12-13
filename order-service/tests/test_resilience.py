import pytest

from app.resilience import (
    CLOSED,
    HALF_OPEN,
    OPEN,
    CircuitBreaker,
    CircuitOpenError,
    NotDelivered,
    TransientError,
    retry_call,
)


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def failing():
    raise TransientError("boom")


def make_breaker(clock, threshold=3, recovery=10.0, name="t"):
    return CircuitBreaker(name, failure_threshold=threshold, recovery_timeout=recovery, clock=clock)


# ---------------- circuit breaker ----------------

def test_breaker_opens_after_threshold_and_rejects_fast():
    clock = FakeClock()
    cb = make_breaker(clock, name="opens")
    for _ in range(3):
        with pytest.raises(TransientError):
            cb.call(failing)
    assert cb.state == OPEN

    called = []
    with pytest.raises(CircuitOpenError):
        cb.call(lambda: called.append(1))
    assert called == []  # the protected function was not executed


def test_success_resets_failure_counter():
    cb = make_breaker(FakeClock(), name="reset")
    for _ in range(2):
        with pytest.raises(TransientError):
            cb.call(failing)
    assert cb.call(lambda: "ok") == "ok"
    for _ in range(2):
        with pytest.raises(TransientError):
            cb.call(failing)
    assert cb.state == CLOSED  # 2 + 2 failures, but never 3 in a row


def test_half_open_trial_success_closes_breaker():
    clock = FakeClock()
    cb = make_breaker(clock, name="half-ok")
    for _ in range(3):
        with pytest.raises(TransientError):
            cb.call(failing)
    clock.advance(9.9)
    assert cb.state == OPEN
    clock.advance(0.2)
    assert cb.state == HALF_OPEN
    assert cb.call(lambda: "pong") == "pong"
    assert cb.state == CLOSED


def test_half_open_trial_failure_reopens_breaker():
    clock = FakeClock()
    cb = make_breaker(clock, name="half-fail")
    for _ in range(3):
        with pytest.raises(TransientError):
            cb.call(failing)
    clock.advance(11)
    with pytest.raises(TransientError):
        cb.call(failing)
    assert cb.state == OPEN
    with pytest.raises(CircuitOpenError):
        cb.call(lambda: None)


def test_half_open_allows_only_one_trial_call():
    clock = FakeClock()
    cb = make_breaker(clock, name="half-one")
    for _ in range(3):
        with pytest.raises(TransientError):
            cb.call(failing)
    clock.advance(11)

    def trial():
        # while the trial is running, a second caller must be rejected
        with pytest.raises(CircuitOpenError):
            cb.call(lambda: None)
        return "done"

    assert cb.call(trial) == "done"
    assert cb.state == CLOSED


def test_business_errors_do_not_trip_the_breaker():
    cb = make_breaker(FakeClock(), threshold=2, name="business")

    def bad_request():
        raise ValueError("4xx style error")

    for _ in range(5):
        with pytest.raises(ValueError):
            cb.call(bad_request)
    assert cb.state == CLOSED


# ---------------- retry ----------------

def test_retry_succeeds_after_transient_failures():
    attempts = []
    delays = []

    def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise TransientError("again")
        return "finally"

    out = retry_call(flaky, "x", attempts=4, base_delay=0.2, sleep=delays.append, rand=lambda: 1.0)
    assert out == "finally" and len(attempts) == 3
    assert delays == [0.2, 0.4]  # exponential backoff (jitter pinned to its maximum)


def test_retry_gives_up_and_reraises_last_error():
    delays = []
    calls = []

    def always():
        calls.append(1)
        raise TransientError("down")

    with pytest.raises(TransientError):
        retry_call(always, "x", attempts=3, sleep=delays.append, rand=lambda: 0.5)
    assert len(calls) == 3 and len(delays) == 2


def test_retry_ignores_exceptions_it_was_not_asked_to_retry():
    calls = []

    def boom():
        calls.append(1)
        raise ValueError("not transient")

    with pytest.raises(ValueError):
        retry_call(boom, "x", attempts=5, sleep=lambda d: None)
    assert len(calls) == 1


def test_retry_does_not_retry_an_open_circuit():
    calls = []

    def rejected():
        calls.append(1)
        raise CircuitOpenError("dep")

    with pytest.raises(CircuitOpenError):
        retry_call(rejected, "x", attempts=5, sleep=lambda d: None)
    assert len(calls) == 1


def test_delay_is_capped_by_max_delay():
    delays = []

    def always():
        raise NotDelivered("x")

    with pytest.raises(NotDelivered):
        retry_call(always, "x", attempts=6, base_delay=1.0, max_delay=2.0, sleep=delays.append, rand=lambda: 1.0)
    assert delays == [1.0, 2.0, 2.0, 2.0, 2.0]
