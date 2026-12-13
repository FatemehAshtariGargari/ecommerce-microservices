"""Runtime configuration for the user service (12-factor: everything comes from the environment)."""
import os

SERVICE_NAME = "user-service"

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./user.db")

# The secret MUST be overridden in every real deployment (Kubernetes Secret / .env file).
JWT_SECRET = os.getenv("JWT_SECRET", "dev-only-secret-change-me-please-0123456789")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "60"))

# Optional bootstrap administrator (created on start-up when both values are present).
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
