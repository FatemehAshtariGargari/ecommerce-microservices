"""HTTP clients for the Product and Payment services, protected by retry + circuit breaker."""
from typing import Callable, Optional

import httpx

from . import config
from .resilience import CircuitBreaker, NotDelivered, TransientError, retry_call


class ProductNotFound(Exception):
    pass


class InsufficientStock(Exception):
    pass


class DownstreamRejected(Exception):
    """The dependency answered with an unexpected 4xx."""


class ResilientHttpClient:
    """Wraps httpx.Client: Retry( CircuitBreaker( request ) ) with failures mapped to TransientError."""

    def __init__(
        self,
        name: str,
        base_url: str,
        read_timeout: float,
        http: Optional[httpx.Client] = None,
        breaker: Optional[CircuitBreaker] = None,
        attempts: int = config.RETRY_ATTEMPTS,
        base_delay: float = config.RETRY_BASE_DELAY,
        sleep: Optional[Callable[[float], None]] = None,
    ):
        self.name = name
        self.http = http or httpx.Client(
            base_url=base_url,
            timeout=httpx.Timeout(read_timeout, connect=config.HTTP_CONNECT_TIMEOUT),
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
        )
        self.breaker = breaker or CircuitBreaker(
            name,
            failure_threshold=config.BREAKER_FAILURE_THRESHOLD,
            recovery_timeout=config.BREAKER_RECOVERY_TIMEOUT,
        )
        self.attempts = attempts
        self.base_delay = base_delay
        self._sleep = sleep

    def _once(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            resp = self.http.request(method, url, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise NotDelivered("%s unreachable: %s" % (self.name, exc))
        except httpx.TransportError as exc:  # read timeout, reset connection, ...
            raise TransientError("%s transport error: %s" % (self.name, exc))
        if resp.status_code >= 500:
            raise TransientError("%s returned HTTP %d" % (self.name, resp.status_code))
        return resp

    def request(self, method: str, url: str, idempotent: bool, **kwargs) -> httpx.Response:
        """idempotent=False restricts retries to errors where the request was provably not delivered."""
        retry_on = (TransientError,) if idempotent else (NotDelivered,)
        extra = {"sleep": self._sleep} if self._sleep else {}
        return retry_call(
            lambda: self.breaker.call(lambda: self._once(method, url, **kwargs)),
            target=self.name,
            attempts=self.attempts,
            base_delay=self.base_delay,
            retry_on=retry_on,
            **extra,
        )


class ProductClient:
    def __init__(self, rc: ResilientHttpClient, internal_token: str = config.INTERNAL_TOKEN):
        self.rc = rc
        self._headers = {"X-Internal-Token": internal_token}

    def reserve(self, product_id: str, quantity: int) -> dict:
        resp = self.rc.request(
            "POST", "/api/products/%s/reserve" % product_id, idempotent=False,
            json={"quantity": quantity}, headers=self._headers,
        )
        if resp.status_code == 404:
            raise ProductNotFound(product_id)
        if resp.status_code == 409:
            raise InsufficientStock(product_id)
        if resp.status_code != 200:
            raise DownstreamRejected("product-service answered %d" % resp.status_code)
        return resp.json()

    def release(self, product_id: str, quantity: int) -> None:
        resp = self.rc.request(
            "POST", "/api/products/%s/release" % product_id, idempotent=False,
            json={"quantity": quantity}, headers=self._headers,
        )
        if resp.status_code not in (200, 404):
            raise DownstreamRejected("product-service answered %d" % resp.status_code)


class PaymentClient:
    def __init__(self, rc: ResilientHttpClient, internal_token: str = config.INTERNAL_TOKEN):
        self.rc = rc
        self._headers = {"X-Internal-Token": internal_token}

    def charge(
        self, order_id: str, user_id: str, amount: float, currency: str, card_number: str, idempotency_key: str
    ) -> dict:
        # The Idempotency-Key makes the POST safe to retry: a replay returns the stored result.
        resp = self.rc.request(
            "POST", "/api/payments", idempotent=True,
            json={
                "order_id": order_id, "user_id": user_id, "amount": amount,
                "currency": currency, "card_number": card_number,
            },
            headers={**self._headers, "Idempotency-Key": idempotency_key},
        )
        if resp.status_code not in (200, 201):
            raise DownstreamRejected("payment-service answered %d" % resp.status_code)
        return resp.json()


def build_product_client() -> ProductClient:
    return ProductClient(ResilientHttpClient("product-service", config.PRODUCT_SERVICE_URL, config.PRODUCT_READ_TIMEOUT))


def build_payment_client() -> PaymentClient:
    return PaymentClient(ResilientHttpClient("payment-service", config.PAYMENT_SERVICE_URL, config.PAYMENT_READ_TIMEOUT))
