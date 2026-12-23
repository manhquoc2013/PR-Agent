from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(REPO_ROOT))


class FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}

    def get(self, key: str):
        return self.store.get(key)

    def set(self, key: str, value, ex: int | None = None, nx: bool = False):
        if nx and key in self.store:
            return False
        self.store[key] = value if isinstance(value, str) else value.decode("utf-8")
        return True

    def ping(self):
        return True

    def incr(self, key: str):
        current = int(self.store.get(key, "0"))
        current += 1
        self.store[key] = str(current)
        return current

    def expire(self, key: str, seconds: int):
        return True

    def delete(self, *keys: str):
        removed = 0
        for key in keys:
            if key in self.store:
                del self.store[key]
                removed += 1
        return removed


@pytest.fixture
def hub_env(tmp_path, monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("TOKEN_ENC_KEY", key)
    monkeypatch.setenv("ADMIN_TOKEN", "admin-secret")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'agent.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REPO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    monkeypatch.setenv("AUTO_APPROVE_CLEAN_REVIEW", "true")
    monkeypatch.setenv("AUTO_MERGE_CLEAN_REVIEW", "false")
    monkeypatch.setenv("AUTO_MERGE_METHOD", "merge")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-deepseek-key-value-123456")
    os.environ.setdefault("PYTHONPATH", str(REPO_ROOT))
    return {"tmp_path": tmp_path, "key": key}


@pytest.fixture
def fake_redis():
    return FakeRedis()
