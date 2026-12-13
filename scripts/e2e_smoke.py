#!/usr/bin/env python3
"""End-to-end smoke test against a running stack (docker compose or Kubernetes). Standard library only.

    BASE_URL=http://localhost:8080 PAYMENT_URL=http://localhost:8004 python scripts/e2e_smoke.py

PAYMENT_URL (the internal payment service) is only needed for the fault-injection scenario; leave it empty to skip.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = os.getenv("BASE_URL", "http://localhost:8080").rstrip("/")
PAYMENT_URL = os.getenv("PAYMENT_URL", "").rstrip("/")
INTERNAL_TOKEN = os.getenv("INTERNAL_TOKEN", "dev-internal-token")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@example.com")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Admin-pass-123")

GOOD_CARD, DECLINED_CARD = "4242424242424242", "4000000000000000"


def call(method, url, body=None, token=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if os.getenv("HOST_HEADER"):  # e.g. shop.local when going through an ingress controller on localhost
        req.add_header("Host", os.getenv("HOST_HEADER"))
    if token:
        req.add_header("Authorization", "Bearer " + token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            return err.code, json.loads(raw)
        except ValueError:
            return err.code, raw.decode(errors="replace")


def api(method, path, body=None, token=None, expect=None):
    status, payload = call(method, BASE + path, body, token)
    if expect is not None and status != expect:
        raise AssertionError("%s %s -> %s (expected %s): %s" % (method, path, status, expect, payload))
    return status, payload


def step(text):
    print("  - " + text, flush=True)


def wait_for(fn, what, timeout=60, interval=1.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = fn()
            if last:
                return last
        except Exception as exc:  # noqa: BLE001 - keep polling while the stack boots
            last = exc
        time.sleep(interval)
    raise AssertionError("timed out waiting for %s (last: %r)" % (what, last))


def main():
    print("E2E smoke test against", BASE)

    step("waiting for the stack to accept logins")
    admin_token = wait_for(
        lambda: api("POST", "/api/auth/login", {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})[1].get("access_token"),
        "admin login", timeout=180, interval=3,
    )

    step("admin creates a product")
    sku = "E2E-" + uuid.uuid4().hex[:8]
    _, product = api("POST", "/api/products", {"sku": sku, "name": "E2E Keyboard", "price": 49.5, "stock": 5,
                                                "category": "e2e"}, admin_token, 201)
    pid = product["id"]

    step("product search finds it")
    _, found = api("GET", "/api/products?q=" + sku.lower(), expect=200)
    assert found["total"] == 1, found

    step("customer registers, logs in and reads the profile")
    email = "e2e-%s@example.com" % uuid.uuid4().hex[:8]
    api("POST", "/api/auth/register", {"email": email, "password": "S3cure-pass!", "full_name": "E2E User",
                                       "phone": "+15551230000"}, expect=201)
    token = api("POST", "/api/auth/login", {"email": email, "password": "S3cure-pass!"}, expect=200)[1]["access_token"]
    assert api("GET", "/api/users/me", token=token, expect=200)[1]["email"] == email

    step("order is placed and paid (price comes from the catalog)")
    _, order = api("POST", "/api/orders", {"items": [{"product_id": pid, "quantity": 2}], "card_number": GOOD_CARD,
                                           "shipping_address": "1 Test Street"}, token, 201)
    assert order["status"] == "PAID" and order["total_amount"] == 99.0, order
    assert api("GET", "/api/products/" + pid, expect=200)[1]["stock"] == 3

    if os.getenv("SKIP_NOTIFICATIONS"):
        step("(skipped) notification delivery - no RabbitMQ in this environment")
    else:
        step("notification service delivered the confirmation (RabbitMQ -> e-mail)")

        def notified():
            items = api("GET", "/api/notifications?order_id=" + order["id"], token=token, expect=200)[1]["items"]
            return [n for n in items if n["status"] == "SENT"]
        sent = wait_for(notified, "order confirmation", timeout=45)
        assert any(n["channel"] == "email" and n["type"] == "order.placed" for n in sent), sent

    step("declined card keeps the order open, a second card completes it")
    _, bad = api("POST", "/api/orders", {"items": [{"product_id": pid, "quantity": 1}], "card_number": DECLINED_CARD},
                 token, 201)
    assert bad["status"] == "PAYMENT_FAILED", bad
    _, fixed = api("POST", "/api/orders/%s/pay" % bad["id"], {"card_number": GOOD_CARD}, token, 200)
    assert fixed["status"] == "PAID", fixed

    step("ordering more than the remaining stock is rejected without side effects")
    api("POST", "/api/orders", {"items": [{"product_id": pid, "quantity": 50}], "card_number": GOOD_CARD}, token, 409)
    assert api("GET", "/api/products/" + pid, expect=200)[1]["stock"] == 2

    step("order history shows every transition")
    history = [h["status"] for h in api("GET", "/api/orders/%s/history" % bad["id"], token=token, expect=200)[1]]
    assert history == ["PENDING", "PAYMENT_FAILED", "PAID"], history

    step("another customer cannot see the order")
    other = "e2e-%s@example.com" % uuid.uuid4().hex[:8]
    api("POST", "/api/auth/register", {"email": other, "password": "S3cure-pass!", "full_name": "Other"}, expect=201)
    other_token = api("POST", "/api/auth/login", {"email": other, "password": "S3cure-pass!"}, expect=200)[1]["access_token"]
    api("GET", "/api/orders/" + order["id"], token=other_token, expect=404)

    step("payment service is not reachable through the gateway")
    assert api("GET", "/api/payments/chaos")[0] == 404

    if PAYMENT_URL:
        chaos_url = PAYMENT_URL + "/api/payments/chaos"
        auth = {"X-Internal-Token": INTERNAL_TOKEN}
        step("fault injection: payment gateway down -> order is accepted as PAYMENT_PENDING (HTTP 202)")
        call("PUT", chaos_url, {"mode": "error"}, headers=auth)
        try:
            status, pending = api("POST", "/api/orders", {"items": [{"product_id": pid, "quantity": 1}],
                                                          "card_number": GOOD_CARD}, token)
            assert status == 202 and pending["status"] == "PAYMENT_PENDING", (status, pending)
        finally:
            call("PUT", chaos_url, {"mode": "none"}, headers=auth)

        step("gateway recovered -> retrying the payment completes the order (circuit closes again)")
        def retried():
            s, o = api("POST", "/api/orders/%s/pay" % pending["id"], {"card_number": GOOD_CARD}, token)
            return o if s == 200 and o["status"] == "PAID" else None
        wait_for(retried, "payment retry", timeout=60, interval=3)

    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as exc:
        print("FAILED:", exc)
        sys.exit(1)
