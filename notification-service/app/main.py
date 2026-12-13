import logging
import threading
from contextlib import asynccontextmanager
from typing import List, Optional

import jwt
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from . import config, consumer
from .database import init_db, notifications, ping_db
from .observability import setup_observability

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

_stop = threading.Event()
bearer_scheme = HTTPBearer(auto_error=False)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    _stop.clear()
    thread = consumer.start(_stop)
    yield
    _stop.set()
    if thread:
        thread.join(timeout=5)


app = FastAPI(
    title="Notification Service",
    version="1.0.0",
    description="Consumes order events from RabbitMQ and sends e-mail / SMS notifications. "
    "The REST API only lets customers read their own notification history.",
    docs_url="/api/notifications/docs",
    openapi_url="/api/notifications/openapi.json",
    lifespan=lifespan,
)
setup_observability(app)


class NotificationOut(BaseModel):
    id: str
    event_id: str
    channel: str
    type: str
    order_id: str
    to: str
    subject: str
    status: str
    attempts: int
    created_at: str
    sent_at: Optional[str] = None


class NotificationPage(BaseModel):
    items: List[NotificationOut]
    total: int


def get_claims(creds: HTTPAuthorizationCredentials = Depends(bearer_scheme)) -> dict:
    if creds is None:
        raise HTTPException(401, "Missing bearer token", {"WWW-Authenticate": "Bearer"})
    try:
        return jwt.decode(creds.credentials, config.JWT_SECRET, algorithms=[config.JWT_ALGORITHM])
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid token", {"WWW-Authenticate": "Bearer"})


def _out(doc: dict) -> NotificationOut:
    return NotificationOut(
        id=str(doc["_id"]),
        event_id=doc["event_id"],
        channel=doc["channel"],
        type=doc["type"],
        order_id=doc["order_id"],
        to=doc["to"],
        subject=doc["subject"],
        status=doc["status"],
        attempts=doc.get("attempts", 0),
        created_at=doc["created_at"].isoformat(),
        sent_at=doc["sent_at"].isoformat() if doc.get("sent_at") else None,
    )


@app.get("/health", tags=["ops"])
def health():
    return {"status": "ok", "service": config.SERVICE_NAME, "consumer_connected": consumer.state["connected"]}


@app.get("/ready", tags=["ops"])
def ready():
    try:
        ping_db()
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")
    return {"status": "ready"}


@app.get("/api/notifications", response_model=NotificationPage, tags=["notifications"])
def list_notifications(
    order_id: Optional[str] = None,
    status: Optional[str] = Query(default=None, pattern="^(PENDING|SENT|FAILED)$"),
    all: bool = Query(default=False, description="Administrators only: include other users' notifications"),
    limit: int = Query(default=50, ge=1, le=200),
    claims: dict = Depends(get_claims),
):
    flt: dict = {}
    if not (all and claims.get("role") == "admin"):
        flt["user_id"] = claims["sub"]
    if order_id:
        flt["order_id"] = order_id
    if status:
        flt["status"] = status
    col = notifications()
    docs = col.find(flt).sort("created_at", -1).limit(limit)
    return NotificationPage(items=[_out(d) for d in docs], total=col.count_documents(flt))
