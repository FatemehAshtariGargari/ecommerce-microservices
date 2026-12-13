import json

from sqlalchemy import select

from app import events
from app.database import SessionLocal
from app.models import Outbox

GOOD_CARD = "4242424242424242"
DECLINED_CARD = "4000000000000000"


def place(client, headers, items=None, card=GOOD_CARD, address="1 Main St"):
    items = items or [{"product_id": "p1", "quantity": 2}]
    return client.post("/api/orders", headers=headers,
                       json={"items": items, "card_number": card, "shipping_address": address})


def outbox_types():
    with SessionLocal() as db:
        return [r.routing_key for r in db.scalars(select(Outbox).order_by(Outbox.id))]


# ---------------- creation ----------------

def test_authentication_required(client):
    assert client.post("/api/orders", json={"items": [], "card_number": GOOD_CARD}).status_code == 401
    assert client.get("/api/orders").status_code == 401


def test_happy_path_prices_come_from_the_product_service(client, alice, fake_products, fake_payments):
    r = place(client, alice, [{"product_id": "p1", "quantity": 2}, {"product_id": "p2", "quantity": 1}])
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "PAID"
    assert body["total_amount"] == 120.5  # 2*50 + 20.5
    assert {i["name"] for i in body["items"]} == {"Keyboard", "Mouse"}
    assert body["payment_id"] == "pay-1"
    assert fake_products.catalog["p1"]["stock"] == 8
    assert fake_payments.calls[0]["amount"] == 120.5
    assert outbox_types() == ["order.placed"]


def test_duplicate_lines_are_merged(client, alice, fake_products):
    r = place(client, alice, [{"product_id": "p1", "quantity": 1}, {"product_id": "p1", "quantity": 2}])
    assert r.status_code == 201 and len(r.json()["items"]) == 1
    assert fake_products.catalog["p1"]["stock"] == 7


def test_validation_errors(client, alice):
    assert place(client, alice, items=[{"product_id": "p1", "quantity": 0}]).status_code == 422
    assert place(client, alice, card="not-a-card").status_code == 422


def test_unknown_product_returns_404_and_rolls_back_previous_reservations(client, alice, fake_products):
    r = place(client, alice, [{"product_id": "p1", "quantity": 2}, {"product_id": "nope", "quantity": 1}])
    assert r.status_code == 404
    assert fake_products.catalog["p1"]["stock"] == 10  # first reservation was released


def test_insufficient_stock_returns_409_and_releases_other_lines(client, alice, fake_products):
    r = place(client, alice, [{"product_id": "p1", "quantity": 4}, {"product_id": "p2", "quantity": 99}])
    assert r.status_code == 409
    assert fake_products.catalog["p1"]["stock"] == 10
    assert client.get("/api/orders", headers=alice).json()["total"] == 0


def test_product_service_down_returns_503(client, alice, fake_products):
    fake_products.down = True
    r = place(client, alice)
    assert r.status_code == 503 and r.headers["retry-after"] == "5"


# ---------------- payment outcomes ----------------

def test_declined_card_keeps_order_open_and_emits_failure_event(client, alice, fake_products):
    r = place(client, alice, card=DECLINED_CARD)
    assert r.status_code == 201
    assert r.json()["status"] == "PAYMENT_FAILED"
    assert r.json()["failure_reason"] == "The card was declined"
    assert fake_products.catalog["p1"]["stock"] == 8  # still reserved for a retry
    assert outbox_types() == ["order.payment_failed"]


def test_retry_with_another_card_uses_a_new_idempotency_key(client, alice, fake_payments):
    oid = place(client, alice, card=DECLINED_CARD).json()["id"]
    r = client.post("/api/orders/%s/pay" % oid, headers=alice, json={"card_number": GOOD_CARD})
    assert r.status_code == 200 and r.json()["status"] == "PAID"
    assert [c["key"] for c in fake_payments.calls] == [oid + ":1", oid + ":2"]
    assert outbox_types() == ["order.payment_failed", "order.placed"]


def test_payment_service_down_degrades_gracefully(client, alice, fake_payments):
    fake_payments.mode = "down"
    r = place(client, alice)
    assert r.status_code == 202  # accepted, not failed
    assert r.json()["status"] == "PAYMENT_PENDING"
    assert outbox_types() == []  # no notification until the money is actually taken

    fake_payments.mode = "ok"
    oid = r.json()["id"]
    paid = client.post("/api/orders/%s/pay" % oid, headers=alice, json={"card_number": GOOD_CARD})
    assert paid.status_code == 200 and paid.json()["status"] == "PAID"
    # same idempotency key as the first (timed out) attempt -> the payment service can de-duplicate
    assert fake_payments.calls[0]["key"] == fake_payments.calls[1]["key"]


def test_open_circuit_also_yields_payment_pending(client, alice, fake_payments):
    fake_payments.mode = "open"
    r = place(client, alice)
    assert r.status_code == 202 and r.json()["status"] == "PAYMENT_PENDING"


def test_pending_payment_orders_cannot_be_cancelled(client, alice, fake_payments):
    fake_payments.mode = "down"
    oid = place(client, alice).json()["id"]
    assert client.post("/api/orders/%s/cancel" % oid, headers=alice).status_code == 409


def test_pay_is_rejected_for_orders_that_are_already_paid(client, alice):
    oid = place(client, alice).json()["id"]
    r = client.post("/api/orders/%s/pay" % oid, headers=alice, json={"card_number": GOOD_CARD})
    assert r.status_code == 409


# ---------------- reading / updating ----------------

def test_orders_are_private_to_their_owner(client, alice, bob, admin):
    oid = place(client, alice).json()["id"]
    assert client.get("/api/orders/" + oid, headers=bob).status_code == 404
    assert client.get("/api/orders/" + oid, headers=admin).status_code == 200
    assert client.get("/api/orders", headers=bob).json()["total"] == 0
    assert client.get("/api/orders", headers=alice).json()["total"] == 1
    assert client.get("/api/orders", params={"all": True}, headers=bob).json()["total"] == 0
    assert client.get("/api/orders", params={"all": True}, headers=admin).json()["total"] == 1


def test_list_filter_by_status_and_paging(client, alice):
    place(client, alice)
    place(client, alice, card=DECLINED_CARD)
    assert client.get("/api/orders", params={"status": "paid"}, headers=alice).json()["total"] == 1
    page = client.get("/api/orders", params={"size": 1, "page": 2}, headers=alice).json()
    assert page["total"] == 2 and len(page["items"]) == 1


def test_update_shipping_address(client, alice):
    oid = place(client, alice).json()["id"]
    r = client.put("/api/orders/" + oid, headers=alice, json={"shipping_address": "9 New Road"})
    assert r.status_code == 200 and r.json()["shipping_address"] == "9 New Road"


def test_history_tracks_every_transition(client, alice):
    oid = place(client, alice, card=DECLINED_CARD).json()["id"]
    client.post("/api/orders/%s/pay" % oid, headers=alice, json={"card_number": GOOD_CARD})
    statuses = [h["status"] for h in client.get("/api/orders/%s/history" % oid, headers=alice).json()]
    assert statuses == ["PENDING", "PAYMENT_FAILED", "PAID"]


def test_cancel_releases_stock_and_emits_event(client, alice, fake_products):
    oid = place(client, alice, card=DECLINED_CARD).json()["id"]
    assert fake_products.catalog["p1"]["stock"] == 8
    r = client.post("/api/orders/%s/cancel" % oid, headers=alice)
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    assert fake_products.catalog["p1"]["stock"] == 10
    assert outbox_types()[-1] == "order.cancelled"
    assert client.put("/api/orders/" + oid, headers=alice, json={"shipping_address": "x"}).status_code == 409


def test_paid_orders_cannot_be_cancelled(client, alice):
    oid = place(client, alice).json()["id"]
    assert client.post("/api/orders/%s/cancel" % oid, headers=alice).status_code == 409


def test_admin_shipping_flow(client, alice, admin):
    oid = place(client, alice).json()["id"]
    url = "/api/orders/%s/status" % oid
    assert client.put(url, headers=alice, json={"status": "SHIPPED"}).status_code == 403
    assert client.put(url, headers=admin, json={"status": "DELIVERED"}).status_code == 409  # must ship first
    assert client.put(url, headers=admin, json={"status": "SHIPPED"}).json()["status"] == "SHIPPED"
    assert client.put(url, headers=admin, json={"status": "DELIVERED"}).json()["status"] == "DELIVERED"
    assert outbox_types() == ["order.placed", "order.shipped", "order.delivered"]


# ---------------- outbox relay ----------------

class RecordingPublisher:
    def __init__(self, fail_after=None):
        self.sent = []
        self.fail_after = fail_after

    def publish(self, routing_key, body, message_id):
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            raise ConnectionError("broker down")
        self.sent.append((routing_key, json.loads(body), message_id))


def test_outbox_relay_publishes_in_order_and_only_once(client, alice):
    place(client, alice)
    place(client, alice, card=DECLINED_CARD)

    pub = RecordingPublisher()
    assert events.relay_once(pub) == 2
    assert [s[0] for s in pub.sent] == ["order.placed", "order.payment_failed"]
    first = pub.sent[0][1]
    assert first["order"]["email"] == "alice@example.com" and first["order"]["total_amount"] == 100.0
    assert first["event_id"] == pub.sent[0][2]

    assert events.relay_once(pub) == 0  # nothing is published twice


def test_outbox_survives_a_broker_outage(client, alice):
    place(client, alice)
    place(client, alice)
    down = RecordingPublisher(fail_after=0)
    assert events.relay_once(down) == 0  # broker down: nothing lost, rows stay pending

    pub = RecordingPublisher()
    assert events.relay_once(pub) == 2  # broker back: everything is delivered


def test_health_ready_metrics(client):
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    text = client.get("/metrics").text
    assert "http_requests_total" in text and "circuit_breaker_state" in text
