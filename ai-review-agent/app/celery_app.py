"""Optional Celery app. Compose default stays on RQ."""

from __future__ import annotations

from app.settings import load_settings


def make_celery():
    from celery import Celery

    settings = load_settings()
    celery = Celery("ai_review_agent", broker=settings.redis_url, backend=settings.redis_url)
    celery.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        result_expires=0,
    )

    @celery.task(name="app.queue_worker.process_job")
    def process_job_task(payload: dict) -> None:
        from app.queue_worker import process_job

        process_job(payload)

    return celery


def _celery_or_stub():
    settings = load_settings()
    if settings.queue_backend == "celery":
        return make_celery()
    return None


celery_app = None
