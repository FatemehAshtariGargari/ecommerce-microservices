import os
import sys
import time

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-123"
os.environ["INTERNAL_TOKEN"] = "internal-test-token"
os.environ["AMQP_URL"] = ""  # the relay is driven manually in tests
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import jwt
import pytest
from fastapi.testclient import TestClient

from app.clients import InsufficientStock, ProductNotFound
from app.database import Base, engine
from app.main import app, get_payment_client, get_product_client
from app.resilience import CircuitOpenError, TransientError


def token(sub="user-1", email="user1@example.com", role="customer"):
    claims = {"sub": sub, "email": email, "role": role, "exp": int(time.time()) + 600}
    return {"Authorization": "Bearer " + jwt.encode(claims, os.environ["JWT_SECRET"], algorithm="HS256")}


class FakeProducts:
    """In-memory stand-in for the product service client."""

    def __init__(self):
        self.catalog = {
            "p1": {"name": "Keyboard", "price": 50.0, "stock": 10},
            "p2": {"name": "Mouse", "price": 20.5, "stock": 3},
        }
        self.down = False

    def reserve(self, pid, qty):
        if self.down:
            raise TransientError("product-service down")
        item = self.catalog.get(pid)
        if item is None:
            raise ProductNotFound(pid)
        if item["stock"] < qty:
            raise InsufficientStock(pid)
        item["stock"] -= qty
        return {"id": pid, **item}

    def release(self, pid, qty):
        if self.down:
            raise TransientError("product-service down")
        self.catalog[pid]["stock"] += qty


class FakePayments:
    def __init__(self):
        self.mode = "ok"  # ok | decline | down | open
        self.calls = []
        self.results = {}

    def charge(self, order_id, user_id, amount, currency, card_number, idempotency_key):
        self.calls.append({"order_id": order_id, "amount": amount, "key": idempotency_key, "card": card_number})
        if self.mode == "down":
            raise TransientError("payment-service down")
        if self.mode == "open":
            raise CircuitOpenError("payment-service")
        if idempotency_key in self.results:  # idempotent replay
            return self.results[idempotency_key]
        if self.mode == "decline" or card_number.endswith("0000"):
            result = {"id": "pay-%d" % len(self.calls), "status": "FAILED", "failure_reason": "The card was declined"}
        else:
            result = {"id": "pay-%d" % len(self.calls), "status": "SUCCEEDED"}
        self.results[idempotency_key] = result
        return result


@pytest.fixture()
def fake_products():
    return FakeProducts()


@pytest.fixture()
def fake_payments():
    return FakePayments()


@pytest.fixture()
def client(fake_products, fake_payments):
    Base.metadata.drop_all(bind=engine)
    app.dependency_overrides[get_product_client] = lambda: fake_products
    app.dependency_overrides[get_payment_client] = lambda: fake_payments
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def alice():
    return token("user-1", "alice@example.com")


@pytest.fixture()
def bob():
    return token("user-2", "bob@example.com")


@pytest.fixture()
def admin():
    return token("admin-1", "admin@example.com", "admin")
