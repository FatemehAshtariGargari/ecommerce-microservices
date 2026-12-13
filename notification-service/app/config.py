import os

SERVICE_NAME = "notification-service"

MONGO_URL = os.getenv("MONGO_URL", "mongodb://localhost:27017")  # "mongomock://" in unit tests
MONGO_DB = os.getenv("MONGO_DB", "notifications")

JWT_SECRET = os.getenv("JWT_SECRET", "dev-only-secret-change-me-please-0123456789")
JWT_ALGORITHM = "HS256"

# RabbitMQ topology
AMQP_URL = os.getenv("AMQP_URL", "")  # empty -> consumer disabled
EVENTS_EXCHANGE = os.getenv("EVENTS_EXCHANGE", "orders")
DEAD_LETTER_EXCHANGE = os.getenv("DEAD_LETTER_EXCHANGE", "orders.dlx")
QUEUE = os.getenv("NOTIFICATION_QUEUE", "notifications")
DEAD_LETTER_QUEUE = os.getenv("NOTIFICATION_DLQ", "notifications.dlq")
BINDING_KEY = os.getenv("BINDING_KEY", "order.*")
PREFETCH = int(os.getenv("PREFETCH", "10"))

# E-mail (MailHog in docker-compose). Empty host -> messages are only logged ("console" channel).
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "1025"))
SMTP_FROM = os.getenv("SMTP_FROM", "shop@example.com")

SEND_ATTEMPTS = int(os.getenv("SEND_ATTEMPTS", "3"))
SEND_RETRY_DELAY = float(os.getenv("SEND_RETRY_DELAY", "1.0"))
