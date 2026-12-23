"""Runtime configuration for the review hub. Process environment wins over `.env`."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def _apply_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        name = key.strip()
        if name and name not in os.environ:
            os.environ[name] = value.strip()


def _env(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


SUMMARY_MARKER = "<!-- ai-review-agent:summary -->"
MIN_FINDING_CONFIDENCE = 8.5
IDEMPOTENCY_TTL_SECONDS = 86400
DEFAULT_IMPACT_MAX_CHARS = 9000
DEFAULT_MAX_IMPACT_CALLERS = 15
DEFAULT_IMPACT_TOKEN_MIN = 1500
DEFAULT_IMPACT_TOKEN_MAX = 3000
DEFAULT_CHANGED_FILE_MEDIUM = 20
DEFAULT_CI_WAIT_SECONDS = 600
DEFAULT_CI_POLL_SECONDS = 10
DEFAULT_MERGE_POLL_SECONDS = 5
DEFAULT_MERGE_TIMEOUT_SECONDS = 120
DEFAULT_JOB_RETRY_LIMIT = 3
DEFAULT_GRAPH_CACHE_TTL_SECONDS = 3600
DEFAULT_KODUS_TIMEOUT_SECONDS = 180
DEFAULT_KODUS_MAX_MEMORY_MB = 512
DEFAULT_HTTP_PORT = 8080
MAX_WEBHOOK_BODY_BYTES = 2 * 1024 * 1024
MAX_FORM_BODY_BYTES = 64 * 1024
DEFAULT_JOB_LOG_RETENTION_DAYS = 30
HSTS_MAX_AGE_SECONDS = 31536000
SQLITE_TIMEOUT_SECONDS = 30
SQLITE_BUSY_TIMEOUT_MS = 30000
MIN_PASSWORD_LENGTH = 12
SESSION_TTL_SECONDS = 24 * 3600
SESSION_COOKIE_NAME = "hub_session"
CSRF_COOKIE_NAME = "hub_csrf"
EDITABLE_SETTING_KEYS = (
    "AUTO_APPROVE_CLEAN_REVIEW",
    "AUTO_MERGE_CLEAN_REVIEW",
    "AUTO_MERGE_METHOD",
    "REQUIRE_CI_FOR_AUTO_MERGE",
    "AUTO_MERGE_CI_WAIT_SECONDS",
    "MAX_IMPACT_CALLERS",
    "IMPACT_MAX_CHARS",
    "JOB_RETRY_LIMIT",
    "PR_AGENT_MODEL",
)
QUEUE_NAME = "ai-review"
MERGE_METHODS = frozenset({"merge", "squash", "rebase"})
SKIP_IDEMPOTENCY_STATUSES = frozenset({"queued", "running", "done"})
SECRET_FILE_NAMES = (
    ".env",
    "secrets.toml",
    ".secrets.toml",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "credentials",
)
SECRET_FILE_SUFFIXES = (".pem", ".key", ".p12", ".pfx")


@dataclass(frozen=True)
class HubSettings:
    redis_url: str
    database_url: str
    token_enc_key: str
    admin_token: str
    queue_backend: str
    data_dir: Path
    cache_dir: Path
    auto_approve_clean_review: bool
    auto_merge_clean_review: bool
    auto_merge_method: str
    require_ci_for_auto_merge: bool
    auto_merge_ci_wait_seconds: int
    impact_max_chars: int
    max_impact_callers: int
    graph_cache_ttl_seconds: int
    job_retry_limit: int
    kodus_graph_bin: str
    ripgrep_bin: str
    tree_sitter_python: str
    grammar_cache: str
    listen_host: str
    listen_port: int
    deepseek_api_key: str
    openai_api_key: str
    openai_api_base: str
    ollama_api_base: str
    ollama_api_key: str
    anthropic_api_key: str
    openrouter_api_key: str
    pr_agent_model: str
    public_base_url: str
    enable_openapi: bool
    job_log_retention_days: int

    @property
    def sqlite_path(self) -> Path:
        url = self.database_url
        prefix = "sqlite:///"
        if not url.startswith(prefix):
            return self.data_dir / "agent.db"
        raw = url[len(prefix):]
        path = Path(raw)
        if path.is_absolute() or raw.startswith("/"):
            return path
        parts = path.parts
        if parts and parts[0] == "data":
            rest = Path(*parts[1:]) if len(parts) > 1 else Path("agent.db")
            return self.data_dir / rest
        return self.data_dir / path


def load_settings() -> HubSettings:
    _apply_env_file(ENV_FILE)
    data_dir = Path(_env("DATA_DIR", "data"))
    cache_dir = Path(_env("REPO_CACHE_DIR", str(data_dir / "cache")))
    method = _env("AUTO_MERGE_METHOD", "merge").lower()
    if method not in MERGE_METHODS:
        method = "merge"
    return HubSettings(
        redis_url=_env("REDIS_URL", "redis://127.0.0.1:6379/0"),
        database_url=_env("DATABASE_URL", "sqlite:///data/agent.db"),
        token_enc_key=_env("TOKEN_ENC_KEY"),
        admin_token=_env("ADMIN_TOKEN"),
        queue_backend=_env("QUEUE_BACKEND", "rq").lower() or "rq",
        data_dir=data_dir,
        cache_dir=cache_dir,
        auto_approve_clean_review=_env_bool("AUTO_APPROVE_CLEAN_REVIEW", True),
        auto_merge_clean_review=_env_bool("AUTO_MERGE_CLEAN_REVIEW", False),
        auto_merge_method=method,
        require_ci_for_auto_merge=_env_bool("REQUIRE_CI_FOR_AUTO_MERGE", True),
        auto_merge_ci_wait_seconds=_env_int("AUTO_MERGE_CI_WAIT_SECONDS", DEFAULT_CI_WAIT_SECONDS),
        impact_max_chars=_env_int("IMPACT_MAX_CHARS", DEFAULT_IMPACT_MAX_CHARS),
        max_impact_callers=_env_int("MAX_IMPACT_CALLERS", DEFAULT_MAX_IMPACT_CALLERS),
        graph_cache_ttl_seconds=_env_int("GRAPH_CACHE_TTL_SECONDS", DEFAULT_GRAPH_CACHE_TTL_SECONDS),
        job_retry_limit=_env_int("JOB_RETRY_LIMIT", DEFAULT_JOB_RETRY_LIMIT),
        kodus_graph_bin=_env("KODUS_GRAPH_BIN", "kodus-graph"),
        ripgrep_bin=_env("RIPGREP_BIN", "rg"),
        tree_sitter_python=_env("TREE_SITTER_PYTHON", ""),
        grammar_cache=_env("GRAMMAR_CACHE", ""),
        listen_host=_env("LISTEN_HOST", "0.0.0.0"),
        listen_port=_env_int("LISTEN_PORT", DEFAULT_HTTP_PORT),
        deepseek_api_key=_env("DEEPSEEK_API_KEY"),
        openai_api_key=_env("OPENAI_API_KEY"),
        openai_api_base=_env("OPENAI_API_BASE"),
        ollama_api_base=_env("OLLAMA_API_BASE"),
        ollama_api_key=_env("OLLAMA_API_KEY"),
        anthropic_api_key=_env("ANTHROPIC_API_KEY"),
        openrouter_api_key=_env("OPENROUTER_API_KEY"),
        pr_agent_model=_env("PR_AGENT_MODEL", "deepseek/deepseek-v4-pro"),
        public_base_url=_env("PUBLIC_BASE_URL").rstrip("/"),
        enable_openapi=_env_bool("HUB_ENABLE_OPENAPI", False),
        job_log_retention_days=_env_int("JOB_LOG_RETENTION_DAYS", DEFAULT_JOB_LOG_RETENTION_DAYS),
    )


def _overlay_bool(raw: str, current: bool) -> bool:
    if not raw:
        return current
    return raw.lower() in {"1", "true", "yes", "on"}


def _overlay_int(raw: str, current: int) -> int:
    if not raw:
        return current
    try:
        return int(raw)
    except ValueError:
        return current


def effective_settings(db) -> HubSettings:
    settings = load_settings()
    overlay = db.get_hub_settings()
    if not overlay:
        return settings
    method = overlay.get("AUTO_MERGE_METHOD", settings.auto_merge_method).lower()
    if method not in MERGE_METHODS:
        method = settings.auto_merge_method
    return replace(
        settings,
        auto_approve_clean_review=_overlay_bool(
            overlay.get("AUTO_APPROVE_CLEAN_REVIEW", ""), settings.auto_approve_clean_review
        ),
        auto_merge_clean_review=_overlay_bool(
            overlay.get("AUTO_MERGE_CLEAN_REVIEW", ""), settings.auto_merge_clean_review
        ),
        auto_merge_method=method,
        require_ci_for_auto_merge=_overlay_bool(
            overlay.get("REQUIRE_CI_FOR_AUTO_MERGE", ""), settings.require_ci_for_auto_merge
        ),
        auto_merge_ci_wait_seconds=_overlay_int(
            overlay.get("AUTO_MERGE_CI_WAIT_SECONDS", ""), settings.auto_merge_ci_wait_seconds
        ),
        max_impact_callers=_overlay_int(overlay.get("MAX_IMPACT_CALLERS", ""), settings.max_impact_callers),
        impact_max_chars=_overlay_int(overlay.get("IMPACT_MAX_CHARS", ""), settings.impact_max_chars),
        job_retry_limit=_overlay_int(overlay.get("JOB_RETRY_LIMIT", ""), settings.job_retry_limit),
        pr_agent_model=overlay.get("PR_AGENT_MODEL") or settings.pr_agent_model,
    )
