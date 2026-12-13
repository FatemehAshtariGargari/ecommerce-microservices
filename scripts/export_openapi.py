#!/usr/bin/env python3
"""Writes the OpenAPI contract of every service to docs/openapi/<service>.json (no running stack needed).

    python scripts/export_openapi.py
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVICES = ["user-service", "product-service", "order-service", "payment-service", "notification-service"]

CHILD = """
import json, os, sys
sys.path.insert(0, os.getcwd())
from app.main import app
json.dump(app.openapi(), open(sys.argv[1], "w"), indent=2)
"""

ENV = {
    "DATABASE_URL": "sqlite:///:memory:",
    "MONGO_URL": "mongomock://localhost",
    "AMQP_URL": "",
}


def main():
    out_dir = os.path.join(ROOT, "docs", "openapi")
    os.makedirs(out_dir, exist_ok=True)
    for svc in SERVICES:
        target = os.path.join(out_dir, svc.replace("-service", "") + ".openapi.json")
        env = dict(os.environ, **ENV)
        subprocess.run([sys.executable, "-c", CHILD, target], cwd=os.path.join(ROOT, svc), env=env, check=True)
        with open(target, encoding="utf-8") as fh:
            spec = json.load(fh)
        print("%-22s %2d paths  -> %s" % (svc, len(spec["paths"]), os.path.relpath(target, ROOT)))


if __name__ == "__main__":
    main()
