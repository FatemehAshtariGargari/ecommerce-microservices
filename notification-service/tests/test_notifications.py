import json

import pytest

from app import consumer
from app.database import notifications
from app.processor import DeliveryFailed, InvalidEvent, handle_event
from conftest import FakeSender, make_event, token

NO_SLEEP = lambda seconds: None  # noqa: E731


# ---------------- processor ----------------

def test_order_placed_sends_email_with_order_details(client):
    email = FakeSender("email")
    assert handle_event(make_event(), [email], NO_SLEEP) == 1
    to, subject, body = email.sent[0]
    assert to == "alice@example.com"
    assert "confirmed" in subject
    assert "Keyboard x2" in body and "120.50 USD" in body

    doc = notifications().find_one({"event_id": "evt-1"})
    assert doc["status"] == "SENT" and doc["attempts"] == 1


def test_duplicate_delivery_is_ignored(client):
    email = FakeSender("email")
    handle_event(make_event(), [email], NO_SLEEP)
    assert handle_event(make_event(), [email], NO_SLEEP) == 0  # RabbitMQ redelivered the same event
    assert len(email.sent) == 1
    assert notifications().count_documents({}) == 1


def test_sms_channel_only_when_phone_present(client):
    email, sms = FakeSender("email"), FakeSender("sms")
    handle_event(make_event("e1", phone=None), [email, sms], NO_SLEEP)
    assert len(email.sent) == 1 and sms.sent == []
    handle_event(make_event("e2", phone="+15551234567"), [email, sms], NO_SLEEP)
    assert len(sms.sent) == 1 and sms.sent[0][0] == "+15551234567"


@pytest.mark.parametrize(
    "kind,word",
    [("order.payment_failed", "declined"), ("order.cancelled", "cancelled"),
     ("order.shipped", "shipped"), ("order.delivered", "delivered")],
)
def test_other_event_types_have_templates(client, kind, word):
    email = FakeSender("email")
    handle_event(make_event("evt-" + kind, kind), [email], NO_SLEEP)
    assert word in (email.sent[0][1] + email.sent[0][2]).lower()


def test_unknown_event_type_is_acknowledged_silently(client):
    email = FakeSender("email")
    assert handle_event(make_event(kind="order.something_new"), [email], NO_SLEEP) == 0
    assert email.sent == []


def test_transient_smtp_failure_is_retried(client):
    email = FakeSender("email", fail_times=2)
    assert handle_event(make_event(), [email], NO_SLEEP) == 1
    assert notifications().find_one({"event_id": "evt-1"})["attempts"] == 3


def test_permanent_failure_is_recorded_and_raised_for_dead_lettering(client):
    email = FakeSender("email", fail_times=99)
    with pytest.raises(DeliveryFailed):
        handle_event(make_event(), [email], NO_SLEEP)
    assert notifications().find_one({"event_id": "evt-1"})["status"] == "FAILED"

    # when RabbitMQ (or an operator) redelivers it later and SMTP is healthy again, it is finally sent
    healthy = FakeSender("email")
    assert handle_event(make_event(), [healthy], NO_SLEEP) == 1
    assert notifications().find_one({"event_id": "evt-1"})["status"] == "SENT"
    assert notifications().count_documents({}) == 1


def test_malformed_events_are_rejected(client):
    with pytest.raises(InvalidEvent):
        handle_event({"type": "order.placed"}, [FakeSender()], NO_SLEEP)
    bad = make_event()
    del bad["order"]["items"]
    with pytest.raises(InvalidEvent):
        handle_event(bad, [FakeSender()], NO_SLEEP)


# ---------------- AMQP message handling (ack / nack decisions) ----------------

class FakeChannel:
    def __init__(self):
        self.calls = []

    def basic_ack(self, tag):
        self.calls.append(("ack", tag))

    def basic_nack(self, tag, requeue):
        self.calls.append(("nack", tag, requeue))


class Method:
    delivery_tag = 7


def test_valid_message_is_acked(client):
    ch = FakeChannel()
    consumer.process_message(ch, Method(), json.dumps(make_event()).encode(), [FakeSender()])
    assert ch.calls == [("ack", 7)]


def test_poison_message_is_dead_lettered_not_requeued(client):
    ch = FakeChannel()
    consumer.process_message(ch, Method(), b"{not json", [FakeSender()])
    consumer.process_message(ch, Method(), b'{"type":"order.placed"}', [FakeSender()])
    assert ch.calls == [("nack", 7, False), ("nack", 7, False)]


def test_undeliverable_message_goes_to_dlq(client, monkeypatch):
    monkeypatch.setattr("app.processor.time.sleep", NO_SLEEP)
    ch = FakeChannel()
    consumer.process_message(ch, Method(), json.dumps(make_event()).encode(), [FakeSender(fail_times=99)])
    assert ch.calls == [("nack", 7, False)]


# ---------------- REST API ----------------

def test_users_only_see_their_own_notifications(client):
    handle_event(make_event("e1", user_id="user-1"), [FakeSender()], NO_SLEEP)
    handle_event(make_event("e2", user_id="user-2"), [FakeSender()], NO_SLEEP)

    assert client.get("/api/notifications").status_code == 401
    mine = client.get("/api/notifications", headers=token("user-1")).json()
    assert mine["total"] == 1 and mine["items"][0]["event_id"] == "e1"
    assert client.get("/api/notifications", params={"all": True}, headers=token("user-1")).json()["total"] == 1
    assert client.get("/api/notifications", params={"all": True}, headers=token("root", "admin")).json()["total"] == 2


def test_filter_by_status(client):
    handle_event(make_event("e1"), [FakeSender()], NO_SLEEP)
    r = client.get("/api/notifications", params={"status": "FAILED"}, headers=token("user-1")).json()
    assert r["total"] == 0
    assert client.get("/api/notifications", params={"status": "bogus"}, headers=token("user-1")).status_code == 422


def test_health_ready_metrics(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/ready").status_code == 200
    assert "notifications_total" in client.get("/metrics").text
