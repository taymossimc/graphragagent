import os
import time
from typing import Dict, Any

import redis
from rq import Worker, Queue, Connection


def get_redis_connection() -> redis.Redis:
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    return redis.from_url(redis_url)


def demo_ingest_task(payload: Dict[str, Any]) -> str:
    tenant_id = payload.get("tenant_id", "unknown")
    bot_id = payload.get("bot_id", "unknown")
    time.sleep(1)
    return f"ingested for tenant={tenant_id} bot={bot_id}"


if __name__ == "__main__":
    redis_conn = get_redis_connection()
    with Connection(redis_conn):
        q = Queue("ingestion")
        worker = Worker([q])
        worker.work(with_scheduler=True)
