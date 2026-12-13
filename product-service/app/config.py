import os

SERVICE_NAME = "product-service"

# "mongomock://" selects an in-memory fake used by the unit tests.
MONGO_URL = os.getenv("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB = os.getenv("MONGO_DB", "products")

JWT_SECRET = os.getenv("JWT_SECRET", "dev-only-secret-change-me-please-0123456789")
JWT_ALGORITHM = "HS256"

# Shared secret used by trusted internal callers (e.g. the order service) for stock reservation.
INTERNAL_TOKEN = os.getenv("INTERNAL_TOKEN", "dev-internal-token")
