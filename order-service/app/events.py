"""Transactional outbox + RabbitMQ publisher/relay.

Why an outbox? Writing to the database and publishing to the broker are two separate systems; doing both
in the request path can lose events (DB commit succeeds, broker is down). Instead the event is stored in the
same transaction as the order change and a background relay publishes it with retries -> at-least-once delivery.
"""
import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Optional, Protocol

from prometheus_client import Counter
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .database import SessionLocal
from .models import Order, Outbox

log = logging.getLogger(__name__)

EVENTS_PUBLISHED = Counter("order_events_published_total", "Events relayed to the broker", ["routing_key"])
EVENTS_FAILED = Counter("order_events_publish_failures_total", "Failed publish attempts")

wakeup = threading.Event()


class Publisher(Protocol):
    def publish(self, routing_key: str, body: str, message_id: str) -> None: ...


class RabbitPublisher:
    """Lazily connects, re-connects after errors, and uses publisher confirms."""

    def __init__(self, url: str, exchange: str):
        self.url, self.exchange = url, exchange
        self._conn = None
        self._channel = None
        self._lock = threading.Lock()

    def _connect(self):
        import pika

        self._conn = pika.BlockingConnection(pika.URLParameters(self.url))
        self._channel = self._conn.channel()
        self._channel.exchange_declare(exchange=self.exchange, exchange_type="topic", durable=True)
        self._channel.confirm_delivery()

    def publish(self, routing_key: str, body: str, message_id: str) -> None:
        import pika

        with self._lock:
            try:
                if self._conn is None or self._conn.is_closed:
                    self._connect()
                self._channel.basic_publish(
                    exchange=self.exchange,
                    routing_key=routing_key,
                    body=body.encode("utf-8"),
                    properties=pika.BasicProperties(
                        content_type="application/json", delivery_mode=2, message_id=message_id
                    ),
                    mandatory=False,
                )
            except Exception:
                self.close()
                raise

    def close(self):
        try:
            if self._conn is not None and self._conn.is_open:
                self._conn.close()
        except Exception:  # pragma: no cover
            pass
        self._conn = self._channel = None


def add_event(db: Session, routing_key: str, order: Order, extra: Optional[dict] = None) -> None:
    """Stage an event in the outbox (part of the caller's transaction)."""
    event_id = str(uuid.uuid4())
    payload = {
        "event_id": event_id,
        "type": routing_key,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "order": {
            "id": order.id,
            "user_id": order.user_id,
            "email": order.user_email,
            "phone": order.user_phone,
            "status": order.status,
            "total_amount": float(order.total_amount),
            "currency": order.currency,
            "items": [
                {"product_id": i.product_id, "name": i.name, "unit_price": float(i.unit_price), "quantity": i.quantity}
                for i in order.items
            ],
        },
    }
    if extra:
        payload.update(extra)
    db.add(Outbox(event_id=event_id, routing_key=routing_key, payload=json.dumps(payload)))


def relay_once(publisher: Publisher, batch: int = 50) -> int:
    """Publish pending outbox rows in order; stop at the first failure so ordering is preserved."""
    sent = 0
    with SessionLocal() as db:
        rows = db.scalars(
            select(Outbox)
            .where(Outbox.published_at.is_(None))
            .order_by(Outbox.id)
            .limit(batch)
            .with_for_update(skip_locked=True)  # several replicas can run the relay without clashing
        ).all()
        for row in rows:
            try:
                publisher.publish(row.routing_key, row.payload, row.event_id)
            except Exception as exc:
                EVENTS_FAILED.inc()
                log.warning("outbox publish failed (will retry): %s", exc)
                break
            row.published_at = datetime.now(timezone.utc)
            db.commit()
            EVENTS_PUBLISHED.labels(row.routing_key).inc()
            sent += 1
    return sent


def relay_loop(publisher: Publisher, stop: threading.Event, interval: float = 1.0) -> None:
    while not stop.is_set():
        try:
            relay_once(publisher)
        except Exception:  # pragma: no cover - never let the thread die
            log.exception("outbox relay iteration failed")
        wakeup.wait(timeout=interval)
        wakeup.clear()


def start_relay(stop: threading.Event) -> Optional[threading.Thread]:
    if not config.AMQP_URL:
        log.warning("AMQP_URL not set: outbox relay disabled")
        return None
    publisher = RabbitPublisher(config.AMQP_URL, config.EVENTS_EXCHANGE)
    thread = threading.Thread(target=relay_loop, args=(publisher, stop), name="outbox-relay", daemon=True)
    thread.start()
    return thread
