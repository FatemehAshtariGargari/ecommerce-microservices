import logging
import time

from . import config

log = logging.getLogger(__name__)

_client = None


def get_client():
    global _client
    if _client is None:
        if config.MONGO_URL.startswith("mongomock://"):
            import mongomock

            _client = mongomock.MongoClient()
        else:
            from pymongo import MongoClient

            _client = MongoClient(config.MONGO_URL, serverSelectionTimeoutMS=3000)
    return _client


def notifications():
    return get_client()[config.MONGO_DB]["notifications"]


def init_db(retries: int = 30, delay: float = 2.0) -> None:
    for attempt in range(1, retries + 1):
        try:
            # One record per (event, channel): this is what makes the consumer idempotent.
            notifications().create_index([("event_id", 1), ("channel", 1)], unique=True)
            notifications().create_index("user_id")
            notifications().create_index("created_at")
            return
        except Exception as exc:  # pragma: no cover - only while MongoDB boots
            log.warning("mongodb not ready (attempt %s/%s): %s", attempt, retries, exc)
            time.sleep(delay)
    raise RuntimeError("mongodb never became available")


def ping_db() -> bool:
    get_client().admin.command("ping")
    return True
