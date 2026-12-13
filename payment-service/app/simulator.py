"""Fake payment gateway.

The simulator decides the outcome of a charge from the card number and amount, and can additionally
inject faults (errors / latency) so that the resilience features of the order service can be exercised.
"""
import random
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Optional

from . import config


class GatewayUnavailable(Exception):
    """Transient infrastructure failure (the caller is expected to retry)."""


@dataclass
class Outcome:
    approved: bool
    failure_code: Optional[str] = None
    failure_reason: Optional[str] = None
    provider_ref: Optional[str] = None


class Chaos:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.mode = config.CHAOS_MODE
        self.failure_rate = config.CHAOS_FAILURE_RATE
        self.latency_ms = config.CHAOS_LATENCY_MS

    def update(self, mode: str, failure_rate: float, latency_ms: int) -> None:
        with self._lock:
            self.mode, self.failure_rate, self.latency_ms = mode, failure_rate, latency_ms

    def snapshot(self) -> dict:
        with self._lock:
            return {"mode": self.mode, "failure_rate": self.failure_rate, "latency_ms": self.latency_ms}

    def apply(self, snap: Optional[dict] = None, sleep=time.sleep, rnd=random.random) -> None:
        """Called before every charge; may sleep or raise GatewayUnavailable.

        `snap` is the shared (database) setting; without it the in-process defaults are used.
        """
        snap = snap or self.snapshot()
        if snap["mode"] == "error":
            raise GatewayUnavailable("chaos: forced gateway failure")
        if snap["mode"] == "slow":
            sleep(snap["latency_ms"] / 1000.0)
        elif snap["mode"] == "flaky" and rnd() < snap["failure_rate"]:
            raise GatewayUnavailable("chaos: random gateway failure")


chaos = Chaos()

SLOW_CARD_DELAY_SECONDS = 5.0


def charge(card_number: str, amount: float, sleep=time.sleep) -> Outcome:
    """Deterministic outcome based on the last four digits of the card."""
    last4 = card_number[-4:]

    if last4 == "9999":
        raise GatewayUnavailable("gateway returned an internal error")
    if last4 == "8888":
        sleep(SLOW_CARD_DELAY_SECONDS)
    if last4 == "0000":
        return Outcome(False, "card_declined", "The card was declined by the issuer")
    if last4 == "1111":
        return Outcome(False, "insufficient_funds", "The card has insufficient funds")
    if last4 == "2222":
        return Outcome(False, "expired_card", "The card has expired")
    if amount > config.PAYMENT_LIMIT:
        return Outcome(False, "limit_exceeded", "Amount exceeds the allowed limit")
    return Outcome(True, provider_ref="sim_" + uuid.uuid4().hex[:16])
