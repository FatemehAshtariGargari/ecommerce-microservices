import itertools

import pytest

from app import simulator
from app.simulator import Chaos, GatewayUnavailable

_counter = itertools.count(1)


def pay(client, headers, card="4242424242424242", amount=50.0, key=None, order_id=None):
    n = next(_counter)
    h = dict(headers)
    h["Idempotency-Key"] = key or "key-%d" % n
    body = {"order_id": order_id or "order-%d" % n, "user_id": "u-1", "amount": amount, "card_number": card}
    return client.post("/api/payments", json=body, headers=h)


# ---------- HTTP level ----------

def test_internal_token_required(client):
    r = client.post("/api/payments", json={"order_id": "o", "user_id": "u", "amount": 1, "card_number": "4242424242424242"})
    assert r.status_code == 403


def test_successful_payment_never_stores_full_card(client, internal):
    r = pay(client, internal)
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "SUCCEEDED" and body["card_last4"] == "4242"
    assert body["provider_ref"].startswith("sim_")
    assert "4242424242424242" not in r.text


@pytest.mark.parametrize(
    "card,code",
    [("4000000000000000", "card_declined"), ("4000000000001111", "insufficient_funds"), ("4000000000002222", "expired_card")],
)
def test_declined_cards(client, internal, card, code):
    r = pay(client, internal, card=card)
    assert r.status_code == 201
    assert r.json()["status"] == "FAILED" and r.json()["failure_code"] == code


def test_amount_over_limit_is_declined(client, internal):
    r = pay(client, internal, amount=10_000.01)
    assert r.json()["status"] == "FAILED" and r.json()["failure_code"] == "limit_exceeded"


def test_gateway_error_card_returns_503_and_stores_nothing(client, internal):
    r = pay(client, internal, card="4000000000009999", order_id="order-503")
    assert r.status_code == 503
    assert r.headers["retry-after"] == "1"
    assert client.get("/api/payments/order/order-503", headers=internal).json() == []


def test_idempotency_replay_returns_same_payment(client, internal):
    first = pay(client, internal, key="same-key", order_id="order-idem")
    second = pay(client, internal, key="same-key", order_id="order-idem")
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert len(client.get("/api/payments/order/order-idem", headers=internal).json()) == 1


def test_get_payment_and_404(client, internal):
    pid = pay(client, internal).json()["id"]
    assert client.get("/api/payments/" + pid, headers=internal).json()["id"] == pid
    assert client.get("/api/payments/missing", headers=internal).status_code == 404


def test_validation(client, internal):
    assert pay(client, internal, card="abcd").status_code == 422
    assert pay(client, internal, amount=-1).status_code == 422


def test_chaos_error_mode_then_recovery(client, internal):
    set_ = client.put("/api/payments/chaos", json={"mode": "error"}, headers=internal)
    assert set_.status_code == 200 and set_.json()["mode"] == "error"
    assert pay(client, internal).status_code == 503
    client.put("/api/payments/chaos", json={"mode": "none"}, headers=internal)
    assert pay(client, internal).status_code == 201


def test_chaos_rejects_unknown_mode(client, internal):
    assert client.put("/api/payments/chaos", json={"mode": "explode"}, headers=internal).status_code == 422


# ---------- simulator unit tests (no HTTP, no sleeping) ----------

def test_simulator_slow_card_sleeps_without_blocking_tests():
    slept = []
    out = simulator.charge("4000000000008888", 10, sleep=slept.append)
    assert out.approved and slept == [simulator.SLOW_CARD_DELAY_SECONDS]


def test_simulator_gateway_error_card():
    with pytest.raises(GatewayUnavailable):
        simulator.charge("4000000000009999", 10)


def test_chaos_flaky_mode_uses_failure_rate():
    c = Chaos()
    c.update("flaky", 0.5, 0)
    with pytest.raises(GatewayUnavailable):
        c.apply(rnd=lambda: 0.1)  # below the rate -> fails
    c.apply(rnd=lambda: 0.9)  # above the rate -> passes


def test_chaos_slow_mode_sleeps():
    c = Chaos()
    c.update("slow", 0, 1500)
    slept = []
    c.apply(sleep=slept.append)
    assert slept == [1.5]
