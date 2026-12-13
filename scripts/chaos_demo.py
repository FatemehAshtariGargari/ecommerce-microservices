#!/usr/bin/env python3
"""Fault-tolerance demo: breaks the payment gateway and shows retries, the circuit breaker and recovery.

    python scripts/chaos_demo.py          (stack from docker compose must be running)

Watch it live in Grafana (circuit breaker panel) and Prometheus (alert CircuitBreakerOpen).
Standard library only.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from e2e_smoke import ADMIN_EMAIL, ADMIN_PASSWORD, BASE, GOOD_CARD, INTERNAL_TOKEN, api, call  # noqa: E402

PAYMENT_URL = os.getenv("PAYMENT_URL", "http://localhost:8004").rstrip("/")
AUTH = {"X-Internal-Token": INTERNAL_TOKEN}


def set_mode(mode, **extra):
    status, body = call("PUT", PAYMENT_URL + "/api/payments/chaos", dict(mode=mode, **extra), headers=AUTH)
    print("payment chaos mode ->", body)
    return status


def order(token, pid):
    started = time.time()
    status, body = api("POST", "/api/orders", {"items": [{"product_id": pid, "quantity": 1}], "card_number": GOOD_CARD}, token)
    return status, body.get("status"), time.time() - started


def main():
    admin = api("POST", "/api/auth/login", {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, expect=200)[1]["access_token"]
    pid = api("POST", "/api/products", {"sku": "CHAOS-%d" % int(time.time()), "name": "Chaos item", "price": 10, "stock": 1000},
              admin, 201)[1]["id"]

    print("\n1) healthy system")
    set_mode("none")
    print("   order ->", order(admin, pid))

    print("\n2) payment gateway fails: every call is retried 3x, then the order degrades to PAYMENT_PENDING")
    set_mode("error")
    for i in range(1, 6):
        status, st, took = order(admin, pid)
        print("   order %d -> HTTP %s %s (%.2fs)" % (i, status, st, took))

    print("\n3) the circuit breaker is now open: orders fail FAST (no waiting, no calls to the dead service)")
    for i in range(1, 4):
        status, st, took = order(admin, pid)
        print("   order %d -> HTTP %s %s (%.3fs)" % (i, status, st, took))

    print("\n4) gateway recovers; after the recovery timeout a half-open trial call closes the breaker")
    set_mode("none")
    for _ in range(30):
        status, st, took = order(admin, pid)
        print("   order -> HTTP %s %s (%.2fs)" % (status, st, took))
        if status == 201:
            print("   breaker closed again, normal operation restored")
            break
        time.sleep(2)


if __name__ == "__main__":
    main()
