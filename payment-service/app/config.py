import os

SERVICE_NAME = "payment-service"

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./payment.db")
JWT_SECRET = os.getenv("JWT_SECRET", "dev-only-secret-change-me-please-0123456789")
JWT_ALGORITHM = "HS256"
INTERNAL_TOKEN = os.getenv("INTERNAL_TOKEN", "dev-internal-token")

# Payments above this amount are always declined by the simulator.
PAYMENT_LIMIT = float(os.getenv("PAYMENT_LIMIT", "10000"))

# Initial chaos settings (can be changed at run time through PUT /api/payments/chaos).
CHAOS_MODE = os.getenv("CHAOS_MODE", "none")  # none | error | slow | flaky
CHAOS_FAILURE_RATE = float(os.getenv("CHAOS_FAILURE_RATE", "0.3"))
CHAOS_LATENCY_MS = int(os.getenv("CHAOS_LATENCY_MS", "3000"))
