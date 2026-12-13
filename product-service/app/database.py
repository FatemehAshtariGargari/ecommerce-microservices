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


def products():
    return get_client()[config.MONGO_DB]["products"]


def init_db(retries: int = 30, delay: float = 2.0) -> None:
    for attempt in range(1, retries + 1):
        try:
            products().create_index("sku", unique=True)
            products().create_index("category")
            products().create_index("price")
            return
        except Exception as exc:  # pragma: no cover - only while MongoDB boots
            log.warning("mongodb not ready (attempt %s/%s): %s", attempt, retries, exc)
            time.sleep(delay)
    raise RuntimeError("mongodb never became available")


def ping_db() -> bool:
    get_client().admin.command("ping")
    return True
