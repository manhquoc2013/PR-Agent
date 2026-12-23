"""RQ/Celery worker entrypoint."""

from __future__ import annotations

from redis import Redis
from rq import Worker

from app.job_runner import process_review_job
from app.queue import redis_client, rq_queue
from app.settings import load_settings


def process_job(payload: dict) -> None:
    process_review_job(payload)


def run() -> None:
    settings = load_settings()
    if settings.queue_backend == "celery":
        from app.celery_app import make_celery

        make_celery().worker_main(["worker", "--loglevel=INFO", "--concurrency=1"])
        return
    connection: Redis = redis_client(settings)
    worker = Worker([rq_queue(settings, connection)], connection=connection, serializer="json")
    worker.work()


if __name__ == "__main__":
    run()
