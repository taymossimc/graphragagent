import os
import time
import schedule
import redis
from rq import Queue


def enqueue_demo_job() -> None:
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    conn = redis.from_url(redis_url)
    q = Queue("ingestion", connection=conn)
    q.enqueue("app.worker.demo_ingest_task", {"tenant_id": "tnt_demo", "bot_id": "bot_demo"})


if __name__ == "__main__":
    schedule.every(60).seconds.do(enqueue_demo_job)
    while True:
        schedule.run_pending()
        time.sleep(1)
