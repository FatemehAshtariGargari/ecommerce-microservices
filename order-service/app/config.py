import os

SERVICE_NAME = "order-service"

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./order.db")
JWT_SECRET = os.getenv("JWT_SECRET", "dev-only-secret-change-me-please-0123456789")
JWT_ALGORITHM = "HS256"
INTERNAL_TOKEN = os.getenv("INTERNAL_TOKEN", "dev-internal-token")

PRODUCT_SERVICE_URL = os.getenv("PRODUCT_SERVICE_URL", "http://localhost:8002")
PAYMENT_SERVICE_URL = os.getenv("PAYMENT_SERVICE_URL", "http://localhost:8004")

# RabbitMQ. Leave empty to disable the outbox relay (events then simply accumulate in the outbox table).
AMQP_URL = os.getenv("AMQP_URL", "")
EVENTS_EXCHANGE = os.getenv("EVENTS_EXCHANGE", "orders")

# Timeouts (seconds)
HTTP_CONNECT_TIMEOUT = float(os.getenv("HTTP_CONNECT_TIMEOUT", "1.0"))
PRODUCT_READ_TIMEOUT = float(os.getenv("PRODUCT_READ_TIMEOUT", "2.0"))
PAYMENT_READ_TIMEOUT = float(os.getenv("PAYMENT_READ_TIMEOUT", "3.0"))

# Retry / circuit breaker tuning
RETRY_ATTEMPTS = int(os.getenv("RETRY_ATTEMPTS", "3"))
RETRY_BASE_DELAY = float(os.getenv("RETRY_BASE_DELAY", "0.2"))
BREAKER_FAILURE_THRESHOLD = int(os.getenv("BREAKER_FAILURE_THRESHOLD", "5"))
BREAKER_RECOVERY_TIMEOUT = float(os.getenv("BREAKER_RECOVERY_TIMEOUT", "20"))
