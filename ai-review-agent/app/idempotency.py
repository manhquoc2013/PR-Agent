"""Redis SHA idempotency for review jobs."""

from __future__ import annotations

import json
from typing import Any

from redis import Redis

from app.settings import IDEMPOTENCY_TTL_SECONDS, SKIP_IDEMPOTENCY_STATUSES


def idempotency_key(provider: str, repo_key: str, mr_iid: int, head_sha: str) -> str:
    return f"{provider}:{repo_key}:{mr_iid}:{head_sha}"


class IdempotencyStore:
    def __init__(self, redis_client: Redis, ttl_seconds: int = IDEMPOTENCY_TTL_SECONDS):
        self.redis = redis_client
        self.ttl_seconds = ttl_seconds

    def get(self, key: str) -> dict[str, Any] | None:
        raw = self.redis.get(key)
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return json.loads(raw)

    def should_skip(self, key: str) -> bool:
        current = self.get(key)
        if not current:
            return False
        return current.get("status") in SKIP_IDEMPOTENCY_STATUSES

    def claim(self, key: str, status: str, extra: dict[str, Any] | None = None) -> bool:
        payload = {"status": status}
        if extra:
            payload.update(extra)
        created = self.redis.set(key, json.dumps(payload), ex=self.ttl_seconds, nx=True)
        if created:
            return True
        if self.should_skip(key):
            return False
        self.set_status(key, status, extra)
        return True

    def set_status(self, key: str, status: str, extra: dict[str, Any] | None = None) -> None:
        payload = {"status": status}
        if extra:
            payload.update(extra)
        self.redis.set(key, json.dumps(payload), ex=self.ttl_seconds)
