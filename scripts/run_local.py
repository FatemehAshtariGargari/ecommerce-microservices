#!/usr/bin/env python3
"""Run the five services + a path router natively (NO Docker, NO RabbitMQ) for quick local experiments.

    pip install -r <each service>/requirements-dev.txt     (or one shared virtualenv with all of them)
    python scripts/run_local.py

Data stores are replaced by SQLite files / an in-memory MongoDB fake, and the AMQP relay/consumer are disabled, so
this mode exercises the HTTP APIs and the service-to-service calls (retry, circuit breaker, idempotency) but NOT
the RabbitMQ notification path. Use docker compose for the complete system.

Gateway: http://localhost:8080     (same routes as the real gateway)
"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN_DIR = os.getenv("LOCAL_RUN_DIR") or tempfile.mkdtemp(prefix="shop-local-")

COMMON = {
    "JWT_SECRET": "dev-only-secret-change-me-please-0123456789",
    "INTERNAL_TOKEN": "dev-internal-token",
    "AMQP_URL": "",
}

SERVICES = [
    ("user-service", 8001, {"DATABASE_URL": "sqlite:///%s/user.db" % RUN_DIR.replace("\\", "/"),
                            "ADMIN_EMAIL": "admin@example.com", "ADMIN_PASSWORD": "Admin-pass-123"}),
    ("product-service", 8002, {"MONGO_URL": "mongomock://localhost"}),
    ("payment-service", 8004, {"DATABASE_URL": "sqlite:///%s/payment.db" % RUN_DIR.replace("\\", "/")}),
    ("order-service", 8003, {"DATABASE_URL": "sqlite:///%s/order.db" % RUN_DIR.replace("\\", "/"),
                             "PRODUCT_SERVICE_URL": "http://127.0.0.1:8002",
                             "PAYMENT_SERVICE_URL": "http://127.0.0.1:8004"}),
    ("notification-service", 8005, {"MONGO_URL": "mongomock://localhost"}),
]


def wait_healthy(port, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/ready" % port, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except OSError:
            time.sleep(0.5)
    return False


def main():
    procs = []
    print("data/logs in", RUN_DIR)
    try:
        for name, port, extra in SERVICES:
            env = dict(os.environ, **COMMON, **extra)
            log = open(os.path.join(RUN_DIR, name + ".log"), "w")
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
                 "--log-level", "warning"],
                cwd=os.path.join(ROOT, name), env=env, stdout=log, stderr=subprocess.STDOUT))
        procs.append(subprocess.Popen([sys.executable, os.path.join(ROOT, "scripts", "local_router.py")]))
        for name, port, _ in SERVICES:
            print("%-22s %s" % (name, "ready" if wait_healthy(port) else "NOT READY (see log)"), flush=True)
        print("gateway on http://localhost:8080 - Ctrl+C to stop", flush=True)
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    main()
