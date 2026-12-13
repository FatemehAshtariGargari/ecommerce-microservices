#!/usr/bin/env python3
"""Dependency-free load generator with the same traffic mix as k6-load-test.js (use it where k6 is not installed).

    python load-tests/load_test.py --base http://127.0.0.1:8080 --vus 20 --duration 60

Mix per iteration: 70% catalog browse/search, 20% list own orders, 10% place an order (reserve stock + payment).
Prints throughput, error rate and latency percentiles per request kind, and writes the same numbers as JSON.
"""
import argparse
import http.client
import json
import os
import random
import statistics
import threading
import time
import urllib.parse
import uuid


class Client:
    """One keep-alive connection per virtual user."""

    def __init__(self, base):
        u = urllib.parse.urlparse(base)
        self.host, self.port = u.hostname, u.port or 80
        self.conn = None

    def request(self, method, path, body=None, token=None):
        headers = {"Content-Type": "application/json"}
        if os.getenv("HOST_HEADER"):  # e.g. shop.local when going through an ingress controller
            headers["Host"] = os.getenv("HOST_HEADER")
        if token:
            headers["Authorization"] = "Bearer " + token
        data = json.dumps(body) if body is not None else None
        for attempt in (1, 2):
            try:
                if self.conn is None:
                    self.conn = http.client.HTTPConnection(self.host, self.port, timeout=30)
                self.conn.request(method, path, body=data, headers=headers)
                resp = self.conn.getresponse()
                raw = resp.read()
                try:
                    return resp.status, (json.loads(raw) if raw else None)
                except ValueError:  # e.g. an HTML 502/504 page from a proxy
                    return resp.status, None
            except (OSError, http.client.HTTPException):
                self.conn = None
                if attempt == 2:
                    return 0, None


def must(client, method, path, body=None, token=None, ok=(200, 201), tries=8):
    """Setup-phase request that tolerates transient 5xx / non-JSON answers (e.g. right after a rollout)."""
    status = None
    for _ in range(tries):
        status, payload = client.request(method, path, body, token)
        if status in ok and payload is not None:
            return payload
        time.sleep(2)
    raise SystemExit("setup request %s %s failed (last status %s)" % (method, path, status))


def percentile(sorted_values, p):
    if not sorted_values:
        return 0.0
    return sorted_values[min(len(sorted_values) - 1, int(round(p / 100.0 * (len(sorted_values) - 1))))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8080")
    ap.add_argument("--vus", type=int, default=20)
    ap.add_argument("--duration", type=int, default=60, help="seconds at full load")
    ap.add_argument("--ramp", type=int, default=10, help="seconds to ramp up")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    admin = Client(args.base)
    tok = must(admin, "POST", "/api/auth/login", {"email": "admin@example.com", "password": "Admin-pass-123"})
    admin_token = tok["access_token"]
    run = uuid.uuid4().hex[:8]
    products = []
    for i in range(10):
        p = must(admin, "POST", "/api/products", {"sku": "LT-%s-%d" % (run, i), "name": "Load test item %d" % i,
                                                        "price": 5 + i, "stock": 1_000_000}, admin_token)
        products.append(p["id"])
    tokens = [None] * args.vus

    gate = threading.Semaphore(8)  # bcrypt is CPU heavy: do not stampede the user service during setup

    def make_user(i):
        with gate:
            _make_user(i)

    def _make_user(i):
        """Register + log in one virtual user (retried: the user service hashes passwords with bcrypt, which is slow)."""
        c = Client(args.base)
        email = "lt-%s-%d@example.com" % (run, i)
        c.request("POST", "/api/auth/register", {"email": email, "password": "S3cure-pass!", "full_name": "LT %d" % i})
        for _ in range(5):
            status, body = c.request("POST", "/api/auth/login", {"email": email, "password": "S3cure-pass!"})
            if status == 200 and body:
                tokens[i] = body["access_token"]
                return
            time.sleep(1)
        raise SystemExit("could not log in virtual user %d (last status %s)" % (i, status))

    setup_threads = [threading.Thread(target=make_user, args=(i,)) for i in range(args.vus)]
    for t in setup_threads:
        t.start()
    for t in setup_threads:
        t.join()

    lock = threading.Lock()
    samples = {"browse": [], "orders_list": [], "order": []}
    errors = {"browse": 0, "orders_list": 0, "order": 0}
    start = time.time()
    stop_at = start + args.ramp + args.duration

    def record(kind, started, ok):
        elapsed = (time.time() - started) * 1000
        with lock:
            samples[kind].append(elapsed)
            if not ok:
                errors[kind] += 1

    def worker(idx):
        c = Client(args.base)
        token = tokens[idx]
        time.sleep(args.ramp * idx / max(1, args.vus))  # linear ramp-up
        while time.time() < stop_at:
            roll = random.random()
            if roll < 0.7:
                t = time.time()
                s, _ = c.request("GET", "/api/products?q=item&size=10")
                record("browse", t, s == 200)
                t = time.time()
                s, _ = c.request("GET", "/api/products/" + random.choice(products))
                record("browse", t, s == 200)
            elif roll < 0.9:
                t = time.time()
                s, _ = c.request("GET", "/api/orders?size=5", token=token)
                record("orders_list", t, s == 200)
            else:
                t = time.time()
                s, body = c.request("POST", "/api/orders", {
                    "items": [{"product_id": random.choice(products), "quantity": 1}],
                    "card_number": "4242424242424242", "shipping_address": "1 Load Test Street"}, token)
                record("order", t, s == 201 and body and body.get("status") == "PAID")
            time.sleep(random.uniform(0.1, 0.6))

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(args.vus)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.time() - start

    total = sum(len(v) for v in samples.values())
    result = {"vus": args.vus, "duration_s": round(wall, 1), "requests": total,
              "throughput_rps": round(total / wall, 1), "kinds": {}}
    print("VUs=%d  wall=%.0fs  requests=%d  throughput=%.1f req/s" % (args.vus, wall, total, total / wall))
    print("%-12s %8s %8s %8s %8s %8s %8s" % ("kind", "count", "errors", "avg ms", "p50 ms", "p95 ms", "p99 ms"))
    for kind, values in samples.items():
        values.sort()
        row = {"count": len(values), "errors": errors[kind],
               "avg_ms": round(statistics.mean(values), 1) if values else 0,
               "p50_ms": round(percentile(values, 50), 1), "p95_ms": round(percentile(values, 95), 1),
               "p99_ms": round(percentile(values, 99), 1)}
        result["kinds"][kind] = row
        print("%-12s %8d %8d %8.1f %8.1f %8.1f %8.1f" % (kind, row["count"], row["errors"], row["avg_ms"],
                                                           row["p50_ms"], row["p95_ms"], row["p99_ms"]))
    if args.out:
        with open(args.out, "w") as fh:
            json.dump(result, fh, indent=2)


if __name__ == "__main__":
    main()
