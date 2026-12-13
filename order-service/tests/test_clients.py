"""The real HTTP clients exercised against httpx.MockTransport (no network)."""
import httpx
import pytest

from app.clients import (
    InsufficientStock,
    PaymentClient,
    ProductClient,
    ProductNotFound,
    ResilientHttpClient,
)
from app.resilience import CircuitBreaker, CircuitOpenError, TransientError


def build(handler, cls, name, threshold=5, attempts=3):
    transport = httpx.MockTransport(handler)
    http = httpx.Client(base_url="http://dep.test", transport=transport)
    breaker = CircuitBreaker(name, failure_threshold=threshold, recovery_timeout=60)
    rc = ResilientHttpClient(name, "http://dep.test", 1.0, http=http, breaker=breaker, attempts=attempts,
                             base_delay=0, sleep=lambda d: None)
    return cls(rc, "internal-token"), breaker


CHARGE = dict(order_id="o1", user_id="u1", amount=10.0, currency="USD", card_number="4242424242424242",
              idempotency_key="o1:1")


def test_payment_retries_503_then_succeeds_and_reuses_idempotency_key():
    seen = []

    def handler(request):
        seen.append(request.headers["idempotency-key"])
        if len(seen) < 3:
            return httpx.Response(503, json={"detail": "gateway"})
        return httpx.Response(201, json={"id": "p1", "status": "SUCCEEDED"})

    client, _ = build(handler, PaymentClient, "pay-retry")
    assert client.charge(**CHARGE)["status"] == "SUCCEEDED"
    assert seen == ["o1:1"] * 3  # every retry carries the same key -> never charged twice


def test_payment_exhausts_retries_then_raises():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503)

    client, _ = build(handler, PaymentClient, "pay-exhaust")
    with pytest.raises(TransientError):
        client.charge(**CHARGE)
    assert len(calls) == 3


def test_breaker_opens_and_stops_calling_the_dependency():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503)

    client, breaker = build(handler, PaymentClient, "pay-breaker", threshold=4)
    with pytest.raises(TransientError):
        client.charge(**CHARGE)  # 3 failures
    with pytest.raises(CircuitOpenError):
        client.charge(**CHARGE)  # 4th failure opens the breaker, so the next retry is rejected immediately
    assert breaker.state == "open"
    assert len(calls) == 4  # the rejected retry never touched the network

    before = len(calls)
    with pytest.raises(CircuitOpenError):
        client.charge(**CHARGE)
    assert len(calls) == before  # fail fast: no network traffic while open


def test_4xx_is_not_retried_and_does_not_trip_the_breaker():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(404, json={"detail": "Product not found"})

    client, breaker = build(handler, ProductClient, "prod-404", threshold=1)
    with pytest.raises(ProductNotFound):
        client.reserve("p1", 1)
    assert len(calls) == 1 and breaker.state == "closed"


def test_insufficient_stock_maps_to_domain_error():
    client, _ = build(lambda r: httpx.Response(409, json={"detail": "Insufficient stock"}), ProductClient, "prod-409")
    with pytest.raises(InsufficientStock):
        client.reserve("p1", 99)


def test_non_idempotent_reserve_is_not_retried_after_read_timeout():
    """A timeout after the request was sent may mean the stock WAS decremented: retrying could double-reserve."""
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ReadTimeout("slow", request=request)

    client, _ = build(handler, ProductClient, "prod-timeout")
    with pytest.raises(TransientError):
        client.reserve("p1", 1)
    assert len(calls) == 1


def test_non_idempotent_reserve_is_retried_when_connection_was_refused():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, json={"id": "p1", "name": "x", "price": 1.0, "stock": 1})

    client, _ = build(handler, ProductClient, "prod-connect")
    assert client.reserve("p1", 1)["price"] == 1.0
    assert len(calls) == 3  # the request never reached the server, so retrying is safe


def test_release_treats_404_as_done():
    client, _ = build(lambda r: httpx.Response(404), ProductClient, "prod-release")
    client.release("gone", 1)  # must not raise
