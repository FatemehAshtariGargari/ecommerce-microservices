import os
import sys
import time

os.environ["MONGO_URL"] = "mongomock://localhost"
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-123"
os.environ["INTERNAL_TOKEN"] = "internal-test-token"
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import jwt
import pytest
from fastapi.testclient import TestClient

from app.main import app


def make_token(role="customer", sub="u-1", email="u1@example.com"):
    claims = {"sub": sub, "email": email, "role": role, "exp": int(time.time()) + 600}
    return jwt.encode(claims, os.environ["JWT_SECRET"], algorithm="HS256")


@pytest.fixture()
def client():
    from app import database

    database.get_client().drop_database("products")
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def admin():
    return {"Authorization": "Bearer " + make_token("admin", "a-1", "admin@example.com")}


@pytest.fixture()
def customer():
    return {"Authorization": "Bearer " + make_token()}


@pytest.fixture()
def internal():
    return {"X-Internal-Token": "internal-test-token"}
