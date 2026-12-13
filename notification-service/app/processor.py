"""Business logic of the consumer: idempotent, retried delivery of one order event."""
import logging
import time
from datetime import datetime, timezone
from typing import Callable, List

from prometheus_client import Counter
from pymongo.errors import DuplicateKeyError

from . import config
from .database import notifications
from .senders import Sender
from .templates import render, sms_text

log = logging.getLogger(__name__)

PROCESSED = Counter("notifications_total", "Notifications by channel and outcome", ["channel", "status"])


class DeliveryFailed(Exception):
    """Raised when a notification could not be delivered after all retries (message goes to the DLQ)."""


class InvalidEvent(Exception):
    """Malformed message: retrying cannot help (message goes to the DLQ)."""


def _validate(event: dict) -> None:
    try:
        assert isinstance(event["event_id"], str) and event["event_id"]
        assert isinstance(event["type"], str)
        order = event["order"]
        assert order["id"] and order["user_id"] and isinstance(order["items"], list)
        float(order["total_amount"])
    except (AssertionError, KeyError, TypeError, ValueError):
        raise InvalidEvent("event is missing required fields")


def _deliver_with_retry(sender: Sender, to: str, subject: str, body: str, sleep: Callable[[float], None]) -> int:
    last = None
    for attempt in range(1, config.SEND_ATTEMPTS + 1):
        try:
            sender.send(to, subject, body)
            return attempt
        except Exception as exc:  # network / SMTP errors
            last = exc
            log.warning("%s delivery failed (attempt %d/%d): %s", sender.channel, attempt, config.SEND_ATTEMPTS, exc)
            if attempt < config.SEND_ATTEMPTS:
                sleep(config.SEND_RETRY_DELAY * attempt)
    raise DeliveryFailed("%s delivery failed: %s" % (sender.channel, last))


def handle_event(event: dict, senders: List[Sender], sleep: Callable[[float], None] = time.sleep) -> int:
    """Process one event. Returns the number of notifications newly delivered.

    Idempotent: RabbitMQ gives at-least-once delivery, so the same event may arrive twice. A unique index on
    (event_id, channel) guarantees that the customer is never notified twice for the same event.
    """
    _validate(event)
    message = render(event)
    if message is None:
        log.info("event type %s needs no notification", event["type"])
        return 0
    subject, body = message
    order = event["order"]
    delivered, failures = 0, []

    for sender in senders:
        destination = order.get("email") if sender.channel == "email" else order.get("phone")
        if not destination:
            continue  # e.g. no phone number on file -> skip the SMS channel
        text = body if sender.channel == "email" else sms_text(subject)

        record = {
            "event_id": event["event_id"],
            "channel": sender.channel,
            "type": event["type"],
            "order_id": order["id"],
            "user_id": order["user_id"],
            "to": destination,
            "subject": subject,
            "body": text,
            "status": "PENDING",
            "attempts": 0,
            "created_at": datetime.now(timezone.utc),
        }
        key = {"event_id": event["event_id"], "channel": sender.channel}
        try:
            notifications().insert_one(record)
        except DuplicateKeyError:
            existing = notifications().find_one(key)
            if existing and existing["status"] == "SENT":
                log.info("duplicate event %s/%s ignored", event["event_id"], sender.channel)
                PROCESSED.labels(sender.channel, "duplicate").inc()
                continue  # already delivered: redelivery of the same message

        try:
            attempts = _deliver_with_retry(sender, destination, subject, text, sleep)
        except DeliveryFailed as exc:
            notifications().update_one(key, {"$set": {"status": "FAILED", "error": str(exc)},
                                             "$inc": {"attempts": config.SEND_ATTEMPTS}})
            PROCESSED.labels(sender.channel, "failed").inc()
            failures.append(str(exc))
            continue
        notifications().update_one(key, {"$set": {"status": "SENT", "sent_at": datetime.now(timezone.utc),
                                                  "error": None}, "$inc": {"attempts": attempts}})
        PROCESSED.labels(sender.channel, "sent").inc()
        delivered += 1

    if failures:
        raise DeliveryFailed("; ".join(failures))
    return delivered
