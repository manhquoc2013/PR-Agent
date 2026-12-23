"""SQLite storage for webhook connections, LLM profiles, and job metadata."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.settings import SQLITE_BUSY_TIMEOUT_MS, SQLITE_TIMEOUT_SECONDS, HubSettings, load_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS webhook_connections (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    repo_key TEXT NOT NULL,
    base_url TEXT NOT NULL,
    webhook_secret_enc TEXT NOT NULL,
    webhook_secret_hash TEXT,
    git_token_enc TEXT NOT NULL,
    llm_profile TEXT NOT NULL,
    triggers_json TEXT NOT NULL,
    max_impact_callers INTEGER NOT NULL,
    enabled INTEGER NOT NULL,
    auto_approve INTEGER,
    auto_merge INTEGER,
    merge_method TEXT
);
CREATE TABLE IF NOT EXISTS llm_profiles (
    name TEXT PRIMARY KEY,
    api_key_enc TEXT NOT NULL,
    api_base TEXT,
    model TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'deepseek'
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    connection_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    repo_key TEXT NOT NULL,
    mr_iid INTEGER NOT NULL,
    head_sha TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS llm_metrics (
    llm_profile TEXT PRIMARY KEY,
    jobs_ok INTEGER NOT NULL DEFAULT 0,
    jobs_failed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'admin',
    enabled INTEGER NOT NULL DEFAULT 1,
    permissions_json TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    csrf_token TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS hub_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL
);
"""


@dataclass
class Connection:
    id: str
    provider: str
    repo_key: str
    base_url: str
    webhook_secret_enc: str
    webhook_secret_hash: str | None
    git_token_enc: str
    llm_profile: str
    triggers: list[str]
    max_impact_callers: int
    enabled: bool
    auto_approve: bool | None
    auto_merge: bool | None
    merge_method: str | None


def _as_bool_or_none(value: Any) -> bool | None:
    if value is None:
        return None
    return bool(value)


def _row_to_connection(row: sqlite3.Row) -> Connection:
    return Connection(
        id=row["id"],
        provider=row["provider"],
        repo_key=row["repo_key"],
        base_url=row["base_url"],
        webhook_secret_enc=row["webhook_secret_enc"],
        webhook_secret_hash=row["webhook_secret_hash"],
        git_token_enc=row["git_token_enc"],
        llm_profile=row["llm_profile"],
        triggers=json.loads(row["triggers_json"]),
        max_impact_callers=int(row["max_impact_callers"]),
        enabled=bool(row["enabled"]),
        auto_approve=_as_bool_or_none(row["auto_approve"]),
        auto_merge=_as_bool_or_none(row["auto_merge"]),
        merge_method=row["merge_method"],
    )


class Database:
    def __init__(self, settings: HubSettings | None = None):
        self.settings = settings or load_settings()
        self.path = self.settings.sqlite_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            self._ensure_job_columns(conn)
            self._ensure_llm_columns(conn)
            self._ensure_user_columns(conn)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=SQLITE_TIMEOUT_SECONDS)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(f"PRAGMA busy_timeout={int(SQLITE_BUSY_TIMEOUT_MS)}")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def get_connection(self, connection_id: str) -> Connection | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM webhook_connections WHERE id = ?", (connection_id,)).fetchone()
        return _row_to_connection(row) if row else None

    def upsert_connection(self, connection: Connection) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO webhook_connections (
                    id, provider, repo_key, base_url, webhook_secret_enc, webhook_secret_hash,
                    git_token_enc, llm_profile, triggers_json, max_impact_callers, enabled,
                    auto_approve, auto_merge, merge_method
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    provider=excluded.provider,
                    repo_key=excluded.repo_key,
                    base_url=excluded.base_url,
                    webhook_secret_enc=excluded.webhook_secret_enc,
                    webhook_secret_hash=excluded.webhook_secret_hash,
                    git_token_enc=excluded.git_token_enc,
                    llm_profile=excluded.llm_profile,
                    triggers_json=excluded.triggers_json,
                    max_impact_callers=excluded.max_impact_callers,
                    enabled=excluded.enabled,
                    auto_approve=excluded.auto_approve,
                    auto_merge=excluded.auto_merge,
                    merge_method=excluded.merge_method
                """,
                (
                    connection.id,
                    connection.provider,
                    connection.repo_key,
                    connection.base_url,
                    connection.webhook_secret_enc,
                    connection.webhook_secret_hash,
                    connection.git_token_enc,
                    connection.llm_profile,
                    json.dumps(connection.triggers),
                    connection.max_impact_callers,
                    int(connection.enabled),
                    None if connection.auto_approve is None else int(connection.auto_approve),
                    None if connection.auto_merge is None else int(connection.auto_merge),
                    connection.merge_method,
                ),
            )

    def rotate_webhook_secret(self, connection_id: str, secret_enc: str, secret_hash: str | None) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE webhook_connections SET webhook_secret_enc = ?, webhook_secret_hash = ? WHERE id = ?",
                (secret_enc, secret_hash, connection_id),
            )
            return cur.rowcount > 0

    def upsert_llm_profile(
        self, name: str, api_key_enc: str, api_base: str | None, model: str, provider: str = "deepseek"
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO llm_profiles (name, api_key_enc, api_base, model, provider)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    api_key_enc=excluded.api_key_enc,
                    api_base=excluded.api_base,
                    model=excluded.model,
                    provider=excluded.provider
                """,
                (name, api_key_enc, api_base, model, provider),
            )

    def get_llm_profile(self, name: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM llm_profiles WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None

    def upsert_job(self, job_id: str, connection_id: str, provider: str, repo_key: str, mr_iid: int,
                   head_sha: str, status: str, attempts: int = 0) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (id, connection_id, provider, repo_key, mr_iid, head_sha, status, attempts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET status=excluded.status, attempts=excluded.attempts
                """,
                (job_id, connection_id, provider, repo_key, mr_iid, head_sha, status, attempts),
            )

    def set_job_status(self, job_id: str, status: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job_id))

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def find_active_job(self, provider: str, repo_key: str, mr_iid: int, head_sha: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM jobs
                WHERE provider = ? AND repo_key = ? AND mr_iid = ? AND head_sha = ?
                  AND status IN ('queued', 'running')
                ORDER BY rowid DESC LIMIT 1
                """,
                (provider, repo_key, mr_iid, head_sha),
            ).fetchone()
        return dict(row) if row else None

    def cancel_jobs_for_mr(self, provider: str, repo_key: str, mr_iid: int, keep_sha: str) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id FROM jobs
                WHERE provider = ? AND repo_key = ? AND mr_iid = ? AND head_sha != ?
                  AND status IN ('queued', 'running')
                """,
                (provider, repo_key, mr_iid, keep_sha),
            ).fetchall()
            ids = [row["id"] for row in rows]
            if ids:
                conn.execute(
                    f"UPDATE jobs SET status = 'cancelled' WHERE id IN ({','.join('?' * len(ids))})",
                    ids,
                )
            return ids

    def _ensure_job_columns(self, conn: sqlite3.Connection) -> None:
        existing = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        for name, decl in (
            ("error_message", "TEXT"),
            ("pr_url", "TEXT"),
            ("updated_at", "TEXT"),
        ):
            if name not in existing:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {decl}")

    def _ensure_llm_columns(self, conn: sqlite3.Connection) -> None:
        existing = {row[1] for row in conn.execute("PRAGMA table_info(llm_profiles)").fetchall()}
        if "provider" not in existing:
            conn.execute("ALTER TABLE llm_profiles ADD COLUMN provider TEXT NOT NULL DEFAULT 'deepseek'")
        rows = conn.execute("SELECT name, model, provider FROM llm_profiles").fetchall()
        from app.llm_catalog import infer_provider

        for row in rows:
            inferred = infer_provider(row["model"], row["provider"])
            if inferred != row["provider"]:
                conn.execute("UPDATE llm_profiles SET provider = ? WHERE name = ?", (inferred, row["name"]))

    def _ensure_user_columns(self, conn: sqlite3.Connection) -> None:
        existing = {row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "role" not in existing:
            conn.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'admin'")
        if "enabled" not in existing:
            conn.execute("ALTER TABLE users ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1")
        if "permissions_json" not in existing:
            conn.execute("ALTER TABLE users ADD COLUMN permissions_json TEXT")
        conn.execute("UPDATE users SET role = 'admin' WHERE role IS NULL OR role = ''")
        conn.execute("UPDATE users SET enabled = 1 WHERE enabled IS NULL")

    def list_connections(self) -> list[Connection]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM webhook_connections ORDER BY repo_key, id").fetchall()
        return [_row_to_connection(row) for row in rows]

    def set_connection_enabled(self, connection_id: str, enabled: bool) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE webhook_connections SET enabled = ? WHERE id = ?",
                (int(enabled), connection_id),
            )
            return cur.rowcount > 0

    def list_llm_profiles(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT name, api_base, model, provider FROM llm_profiles ORDER BY name").fetchall()
        return [dict(row) for row in rows]

    def list_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def append_job_log(self, job_id: str, message: str, level: str = "info") -> None:
        from datetime import UTC, datetime

        with self.connect() as conn:
            now = datetime.now(UTC).isoformat()
            conn.execute(
                "INSERT INTO job_logs (job_id, created_at, level, message) VALUES (?, ?, ?, ?)",
                (job_id, now, level, message),
            )
            if level == "error":
                conn.execute(
                    "UPDATE jobs SET error_message = ?, updated_at = ? WHERE id = ?",
                    (message, now, job_id),
                )
            else:
                conn.execute("UPDATE jobs SET updated_at = ? WHERE id = ?", (now, job_id))

    def list_job_logs(self, job_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT created_at, level, message FROM job_logs WHERE job_id = ? ORDER BY id",
                (job_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def user_count(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
        return int(row["n"] if row else 0)

    def create_first_user(self, user_id: str, username: str, password_hash: str) -> bool:
        from datetime import UTC, datetime

        conn = sqlite3.connect(self.path, timeout=SQLITE_TIMEOUT_SECONDS)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(f"PRAGMA busy_timeout={int(SQLITE_BUSY_TIMEOUT_MS)}")
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
            if int(row["n"] if row else 0) > 0:
                conn.rollback()
                return False
            conn.execute(
                """
                INSERT INTO users (id, username, password_hash, created_at, role, enabled, permissions_json)
                VALUES (?, ?, ?, ?, 'admin', 1, NULL)
                """,
                (user_id, username, password_hash, datetime.now(UTC).isoformat()),
            )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def update_password(self, user_id: str, password_hash: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))

    def list_users(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, username, role, enabled, permissions_json, created_at
                FROM users ORDER BY username
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def create_user(
        self, user_id: str, username: str, password_hash: str, role: str, permissions_json: str | None
    ) -> bool:
        from datetime import UTC, datetime

        try:
            with self.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO users (id, username, password_hash, created_at, role, enabled, permissions_json)
                    VALUES (?, ?, ?, ?, ?, 1, ?)
                    """,
                    (user_id, username, password_hash, datetime.now(UTC).isoformat(), role, permissions_json),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def update_user_access(self, user_id: str, role: str, permissions_json: str | None) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE users SET role = ?, permissions_json = ? WHERE id = ?",
                (role, permissions_json, user_id),
            )
            return cur.rowcount > 0

    def set_user_enabled(self, user_id: str, enabled: bool) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE users SET enabled = ? WHERE id = ?",
                (int(enabled), user_id),
            )
            return cur.rowcount > 0

    def count_enabled_admins(self) -> int:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND enabled = 1"
            ).fetchone()
        return int(row["n"] if row else 0)

    def delete_sessions_for_user(self, user_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    def create_session(self, session_id: str, user_id: str, csrf_token: str, expires_at: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO sessions (id, user_id, csrf_token, expires_at) VALUES (?, ?, ?, ?)",
                (session_id, user_id, csrf_token, expires_at),
            )

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def delete_session(self, session_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

    def delete_other_sessions(self, user_id: str, keep_session_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND id != ?",
                (user_id, keep_session_id),
            )

    def prune_job_logs(self, retention_days: int) -> None:
        from datetime import UTC, datetime, timedelta

        if retention_days <= 0:
            return
        cutoff = (datetime.now(UTC) - timedelta(days=retention_days)).isoformat()
        with self.connect() as conn:
            conn.execute("DELETE FROM job_logs WHERE created_at < ?", (cutoff,))

    def set_hub_setting(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO hub_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """,
                (key, value),
            )

    def get_hub_settings(self) -> dict[str, str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value FROM hub_settings").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def bump_metric(self, llm_profile: str, ok: bool) -> None:
        column = "jobs_ok" if ok else "jobs_failed"
        with self.connect() as conn:
            conn.execute(
                f"""
                INSERT INTO llm_metrics (llm_profile, {column}) VALUES (?, 1)
                ON CONFLICT(llm_profile) DO UPDATE SET {column} = {column} + 1
                """,
                (llm_profile,),
            )


def ensure_data_dirs(settings: HubSettings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    Path(settings.sqlite_path).parent.mkdir(parents=True, exist_ok=True)
