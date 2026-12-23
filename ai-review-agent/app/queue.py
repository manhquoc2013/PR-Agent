"""Redis connection, RQ queue, and optional Celery enqueue."""

from __future__ import annotations

from typing import Any

from redis import Redis
from rq import Queue

from app.settings import QUEUE_NAME, HubSettings, load_settings


def redis_client(settings: HubSettings | None = None) -> Redis:
    settings = settings or load_settings()
    return Redis.from_url(settings.redis_url)


def rq_queue(settings: HubSettings | None = None, connection: Redis | None = None) -> Queue:
    settings = settings or load_settings()
    return Queue(QUEUE_NAME, connection=connection or redis_client(settings), serializer="json")


def queue_job_id(job_id: str, attempts: int) -> str:
    if attempts <= 0:
        return job_id
    return f"{job_id}-a{attempts}"


def enqueue_job(payload: dict[str, Any], settings: HubSettings | None = None) -> str:
    settings = settings or load_settings()
    if settings.queue_backend == "celery":
        from app.celery_app import make_celery

        result = make_celery().send_task("app.queue_worker.process_job", args=[payload])
        return str(result.id)
    rq_id = queue_job_id(payload["job_id"], int(payload.get("attempts") or 0))
    job = rq_queue(settings).enqueue(
        "app.queue_worker.process_job",
        payload,
        job_id=rq_id,
        result_ttl=0,
        retry=None,
    )
    return str(job.id)


def cancel_rq_job(job_id: str, settings: HubSettings | None = None) -> None:
    settings = settings or load_settings()
    if settings.queue_backend == "celery":
        from app.celery_app import make_celery

        make_celery().control.revoke(job_id, terminate=False)
        return
    try:
        from rq.job import Job

        connection = redis_client(settings)
        for candidate in [job_id, *[queue_job_id(job_id, attempt) for attempt in range(1, 8)]]:
            try:
                job = Job.fetch(candidate, connection=connection, serializer="json")
                job.cancel()
            except Exception:
                continue
    except Exception:
        return
