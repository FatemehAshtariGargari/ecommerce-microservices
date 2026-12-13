import os
import sys
import time

os.environ["MONGO_URL"] = "mongomock://localhost"
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-123"
os.environ["AMQP_URL"] = ""
os.environ["SEND_RETRY_DELAY"] = "0"
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import jwt
import pytest
from fastapi.testclient import TestClient

from app.main import app


def token(sub="user-1", role="customer"):
    claims = {"sub": sub, "email": "%s@example.com" % sub, "role": role, "exp": int(time.time()) + 600}
    return {"Authorization": "Bearer " + jwt.encode(claims, os.environ["JWT_SECRET"], algorithm="HS256")}


class FakeSender:
    def __init__(self, channel="email", fail_times=0):
        self.channel = channel
        self.fail_times = fail_times
        self.sent = []

    def send(self, to, subject, body):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise ConnectionError("smtp down")
        self.sent.append((to, subject, body))


def make_event(event_id="evt-1", kind="order.placed", email="alice@example.com", phone=None, user_id="user-1"):
    return {
        "event_id": event_id,
        "type": kind,
        "occurred_at": "2026-01-01T00:00:00+00:00",
        "reason": "The card was declined",
        "order": {
            "id": "11111111-2222-3333-4444-555555555555",
            "user_id": user_id,
            "email": email,
            "phone": phone,
            "status": "PAID",
            "total_amount": 120.5,
            "currency": "USD",
            "items": [{"product_id": "p1", "name": "Keyboard", "unit_price": 50.0, "quantity": 2}],
        },
    }


@pytest.fixture()
def client():
    from app import database

    database.get_client().drop_database("notifications")
    with TestClient(app) as c:
        yield c
