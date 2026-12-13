import os
import sys

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-123"
os.environ["INTERNAL_TOKEN"] = "internal-test-token"
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.simulator import chaos


@pytest.fixture()
def client():
    chaos.update("none", 0.3, 3000)
    with TestClient(app) as c:
        from app.database import SessionLocal
        from app.models import ChaosSetting

        with SessionLocal() as db:
            db.query(ChaosSetting).delete()
            db.commit()
        yield c


@pytest.fixture()
def internal():
    return {"X-Internal-Token": "internal-test-token"}
