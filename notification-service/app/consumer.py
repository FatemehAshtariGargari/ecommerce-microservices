"""RabbitMQ consumer running in a background thread.

Topology
  exchange  orders      (topic, durable)  <- published to by the order service
  queue     notifications  bound with  order.*   (dead-letters to orders.dlx)
  exchange  orders.dlx  (direct)  ->  queue notifications.dlq   (poison / undeliverable messages)
"""
import json
import logging
import threading
import time
from typing import List, Optional

from prometheus_client import Gauge

from . import config
from .processor import DeliveryFailed, InvalidEvent, handle_event
from .senders import EmailSender, SmsSender, Sender

log = logging.getLogger(__name__)

CONSUMER_UP = Gauge("notification_consumer_connected", "1 when the AMQP consumer is connected")

state = {"connected": False}


def declare_topology(channel) -> None:
    channel.exchange_declare(exchange=config.EVENTS_EXCHANGE, exchange_type="topic", durable=True)
    channel.exchange_declare(exchange=config.DEAD_LETTER_EXCHANGE, exchange_type="direct", durable=True)
    channel.queue_declare(queue=config.DEAD_LETTER_QUEUE, durable=True)
    channel.queue_bind(queue=config.DEAD_LETTER_QUEUE, exchange=config.DEAD_LETTER_EXCHANGE, routing_key="dead")
    channel.queue_declare(
        queue=config.QUEUE,
        durable=True,
        arguments={"x-dead-letter-exchange": config.DEAD_LETTER_EXCHANGE, "x-dead-letter-routing-key": "dead"},
    )
    channel.queue_bind(queue=config.QUEUE, exchange=config.EVENTS_EXCHANGE, routing_key=config.BINDING_KEY)


def process_message(channel, method, body: bytes, senders: List[Sender]) -> None:
    """Ack on success; reject without requeue (-> DLQ) on poison messages and exhausted retries."""
    try:
        event = json.loads(body.decode("utf-8"))
        handle_event(event, senders)
    except (InvalidEvent, ValueError) as exc:
        log.error("rejecting malformed message: %s", exc)
        channel.basic_nack(method.delivery_tag, requeue=False)
    except DeliveryFailed as exc:
        log.error("giving up, dead-lettering message: %s", exc)
        channel.basic_nack(method.delivery_tag, requeue=False)
    except Exception:
        log.exception("unexpected error, message returned to the queue")
        channel.basic_nack(method.delivery_tag, requeue=True)
        time.sleep(1)
    else:
        channel.basic_ack(method.delivery_tag)


def run(stop: threading.Event, senders: Optional[List[Sender]] = None) -> None:
    import pika

    senders = senders or [EmailSender(), SmsSender()]
    while not stop.is_set():
        try:
            conn = pika.BlockingConnection(pika.URLParameters(config.AMQP_URL))
            channel = conn.channel()
            declare_topology(channel)
            channel.basic_qos(prefetch_count=config.PREFETCH)
            state["connected"] = True
            CONSUMER_UP.set(1)
            log.info("consumer connected, waiting for events on queue '%s'", config.QUEUE)
            for method, _props, body in channel.consume(config.QUEUE, inactivity_timeout=1):
                if stop.is_set():
                    break
                if method is None:
                    continue
                process_message(channel, method, body, senders)
            channel.cancel()
            conn.close()
        except Exception as exc:
            log.warning("AMQP connection problem (%s); reconnecting in 3s", exc)
        finally:
            state["connected"] = False
            CONSUMER_UP.set(0)
        if not stop.is_set():
            stop.wait(3)


def start(stop: threading.Event) -> Optional[threading.Thread]:
    if not config.AMQP_URL:
        log.warning("AMQP_URL not set: consumer disabled")
        return None
    thread = threading.Thread(target=run, args=(stop,), name="amqp-consumer", daemon=True)
    thread.start()
    return thread
