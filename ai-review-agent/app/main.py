"""FastAPI webhook hub and admin API."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from app.auth import request_is_https
from app.db import Connection, Database, ensure_data_dirs
from app.guards import (
    GuardError,
    require_git_sha,
    require_http_url,
    require_provider,
    require_repo_key,
    require_url_for_connection,
)
from app.idempotency import IdempotencyStore, idempotency_key
from app.manual_review import ManualReviewError, submit_review_url
from app.queue import cancel_rq_job, enqueue_job, redis_client
from app.security import (
    SecretBox,
    hash_secret,
    new_connection_id,
    require_admin,
    verify_github_signature,
    verify_gitlab_token,
)
from app.settings import (
    DEFAULT_MAX_IMPACT_CALLERS,
    HSTS_MAX_AGE_SECONDS,
    IDEMPOTENCY_TTL_SECONDS,
    MAX_WEBHOOK_BODY_BYTES,
    load_settings,
)
from app.ui import router as ui_router
from app.webhook_parse import parse_github_event, parse_gitlab_event, trigger_allowed

WEBHOOK_REJECTED = "Webhook rejected"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    if not settings.token_enc_key:
        raise RuntimeError("TOKEN_ENC_KEY is required")
    yield


_BOOT = load_settings()
app = FastAPI(
    title="AI Review Agent",
    lifespan=lifespan,
    openapi_url="/openapi.json" if _BOOT.enable_openapi else None,
    docs_url="/docs" if _BOOT.enable_openapi else None,
    redoc_url="/redoc" if _BOOT.enable_openapi else None,
)
app.include_router(ui_router)
app.mount("/static", StaticFiles(directory=str(Path(__file__).resolve().parent / "static")), name="static")


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
        )
        if request_is_https(request):
            response.headers["Strict-Transport-Security"] = f"max-age={HSTS_MAX_AGE_SECONDS}; includeSubDomains"
        return response


app.add_middleware(SecurityHeaders)


class ConnectionIn(BaseModel):
    provider: str
    repo_key: str
    base_url: str
    webhook_secret: str = ""
    git_token: str = ""
    llm_profile: str = "default"
    triggers: list[str] = Field(default_factory=lambda: ["open", "push"])
    max_impact_callers: int = DEFAULT_MAX_IMPACT_CALLERS
    enabled: bool = True
    auto_approve: bool | None = None
    auto_merge: bool | None = None
    merge_method: str | None = None
    id: str | None = None


class SecretRotateIn(BaseModel):
    webhook_secret: str


class LlmProfileIn(BaseModel):
    api_key: str = ""
    api_base: str | None = None
    model: str
    provider: str = "deepseek"


class ReviewUrlIn(BaseModel):
    url: str


def _db() -> Database:
    settings = load_settings()
    ensure_data_dirs(settings)
    return Database(settings)


def _box() -> SecretBox:
    settings = load_settings()
    return SecretBox(settings.token_enc_key)


def require_admin_header(authorization: str | None = Header(default=None)) -> None:
    require_admin(authorization)


def _checked_connection_fields(provider: str, repo_key: str, base_url: str) -> tuple[str, str, str]:
    try:
        return require_provider(provider), require_repo_key(repo_key), require_http_url(base_url)
    except GuardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _checked_api_base(api_base: str | None) -> str | None:
    if not api_base:
        return None
    try:
        return require_http_url(api_base)
    except GuardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _reject_webhook() -> None:
    raise HTTPException(status_code=403, detail=WEBHOOK_REJECTED)


@app.get("/health")
def health() -> JSONResponse:
    sqlite_ok = True
    redis_ok = True
    try:
        db = _db()
        with db.connect() as conn:
            conn.execute("SELECT 1")
    except Exception:
        sqlite_ok = False
    try:
        client = redis_client()
        ping = getattr(client, "ping", None)
        if callable(ping):
            ping()
        else:
            client.get("ai-review-agent:health")
    except Exception:
        redis_ok = False
    ok = sqlite_ok and redis_ok
    return JSONResponse(
        status_code=200 if ok else 503,
        content={"status": "ok" if ok else "degraded"},
    )


@app.post("/webhooks/github/{connection_id}")
async def github_webhook(connection_id: str, request: Request) -> JSONResponse:
    return await _handle_webhook("github", connection_id, request)


@app.post("/webhooks/gitlab/{connection_id}")
async def gitlab_webhook(connection_id: str, request: Request) -> JSONResponse:
    return await _handle_webhook("gitlab", connection_id, request)


async def _handle_webhook(provider: str, connection_id: str, request: Request) -> JSONResponse:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_WEBHOOK_BODY_BYTES:
                raise HTTPException(status_code=413, detail="Webhook body too large")
        except ValueError:
            pass
    raw = await request.body()
    if len(raw) > MAX_WEBHOOK_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Webhook body too large")
    db = _db()
    connection = db.get_connection(connection_id)
    if connection is None or not connection.enabled or connection.provider != provider:
        _reject_webhook()
    try:
        secret = _box().decrypt(connection.webhook_secret_enc)
    except RuntimeError:
        _reject_webhook()
    if provider == "github":
        verify_github_signature(raw, secret, request.headers.get("x-hub-signature-256"))
    else:
        verify_gitlab_token(request.headers.get("x-gitlab-token"), secret)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc
    event_name = request.headers.get("x-github-event") or request.headers.get("x-gitlab-event") or ""
    try:
        parser = parse_github_event if provider == "github" else parse_gitlab_event
        event = parser(payload, event_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid merge request identity") from exc
    if event is None:
        return JSONResponse(status_code=202, content={"status": "ignored"})
    if event.repo_key != connection.repo_key:
        raise HTTPException(status_code=403, detail="repo_key does not match connection")
    if not trigger_allowed(connection.triggers, event):
        return JSONResponse(status_code=202, content={"status": "ignored"})
    if not event.mr_iid:
        raise HTTPException(status_code=400, detail="Missing merge request identity")
    try:
        if event.head_sha:
            event_head = require_git_sha(event.head_sha)
        else:
            event_head = ""
        event_base = require_git_sha(event.base_sha) if event.base_sha else ""
        require_repo_key(event.repo_key)
        require_url_for_connection(event.pr_url, connection.base_url)
    except GuardError as exc:
        status = 403 if "does not match" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    settings = load_settings()
    redis = redis_client(settings)
    if provider == "gitlab":
        event_uuid = (request.headers.get("x-gitlab-event-uuid") or "").strip()
        if event_uuid:
            claimed = redis.set(
                f"ai-review-agent:gitlab-event:{connection.id}:{event_uuid}",
                "1",
                ex=IDEMPOTENCY_TTL_SECONDS,
                nx=True,
            )
            if not claimed:
                return JSONResponse(status_code=202, content={"status": "duplicate"})
    store = IdempotencyStore(redis)
    sha_token = event_head or "pending"
    job_id = f"{connection.id}-{event.mr_iid}-{sha_token[:12]}"
    if event_head:
        key = idempotency_key(event.provider, event.repo_key, event.mr_iid, event_head)
        if not store.claim(key, "queued", {"job_id": job_id}):
            return JSONResponse(status_code=202, content={"status": "duplicate"})
        cancelled = db.cancel_jobs_for_mr(event.provider, event.repo_key, event.mr_iid, event_head)
        for old_id in cancelled:
            cancel_rq_job(old_id, settings)
    job_payload: dict[str, Any] = {
        "job_id": job_id,
        "connection_id": connection.id,
        "provider": event.provider,
        "repo_key": event.repo_key,
        "mr_iid": event.mr_iid,
        "head_sha": event_head,
        "base_sha": event_base,
        "pr_url": event.pr_url,
        "attempts": 0,
    }
    db.upsert_job(job_id, connection.id, event.provider, event.repo_key, event.mr_iid, event_head, "queued")
    db.append_job_log(job_id, f"Received {event.trigger} webhook for {event.repo_key}#{event.mr_iid}")
    enqueue_job(job_payload, settings)
    return JSONResponse(status_code=202, content={"status": "accepted", "job_id": job_id})


def _public_connection(connection: Connection) -> dict:
    return {
        "id": connection.id,
        "provider": connection.provider,
        "repo_key": connection.repo_key,
        "base_url": connection.base_url,
        "llm_profile": connection.llm_profile,
        "triggers": connection.triggers,
        "max_impact_callers": connection.max_impact_callers,
        "enabled": connection.enabled,
        "auto_approve": connection.auto_approve,
        "auto_merge": connection.auto_merge,
        "merge_method": connection.merge_method,
    }


@app.get("/admin/connections")
def list_connections(_: None = Depends(require_admin_header)) -> dict:
    return {"items": [_public_connection(item) for item in _db().list_connections()]}


@app.get("/admin/llm-profiles")
def list_profiles(_: None = Depends(require_admin_header)) -> dict:
    return {"items": _db().list_llm_profiles()}


@app.get("/admin/jobs")
def list_jobs(_: None = Depends(require_admin_header)) -> dict:
    return {"items": _db().list_jobs()}


@app.post("/admin/reviews")
def create_manual_review(body: ReviewUrlIn, _: None = Depends(require_admin_header)) -> JSONResponse:
    try:
        result = submit_review_url(body.url, _db())
    except ManualReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return JSONResponse(status_code=202, content=result)


@app.post("/admin/jobs/{job_id}/cancel")
def cancel_job(job_id: str, _: None = Depends(require_admin_header)) -> dict:
    db = _db()
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    db.set_job_status(job_id, "cancelled")
    cancel_rq_job(job_id, load_settings())
    return {"id": job_id, "status": "cancelled"}


@app.post("/admin/connections")
def create_connection(body: ConnectionIn, _: None = Depends(require_admin_header)) -> dict[str, str]:
    if not body.webhook_secret or not body.git_token:
        raise HTTPException(status_code=400, detail="webhook_secret and git_token are required")
    provider, repo_key, base_url = _checked_connection_fields(body.provider, body.repo_key, body.base_url)
    box = _box()
    connection_id = body.id or new_connection_id()
    connection = Connection(
        id=connection_id,
        provider=provider,
        repo_key=repo_key,
        base_url=base_url,
        webhook_secret_enc=box.encrypt(body.webhook_secret),
        webhook_secret_hash=hash_secret(body.webhook_secret) if provider == "gitlab" else None,
        git_token_enc=box.encrypt(body.git_token),
        llm_profile=body.llm_profile,
        triggers=body.triggers,
        max_impact_callers=body.max_impact_callers,
        enabled=body.enabled,
        auto_approve=body.auto_approve,
        auto_merge=body.auto_merge,
        merge_method=body.merge_method,
    )
    _db().upsert_connection(connection)
    return {"id": connection_id}


@app.patch("/admin/connections/{connection_id}")
def update_connection(connection_id: str, body: ConnectionIn, _: None = Depends(require_admin_header)) -> dict:
    db = _db()
    existing = db.get_connection(connection_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Unknown connection")
    provider, repo_key, base_url = _checked_connection_fields(body.provider, body.repo_key, body.base_url)
    box = _box()
    updated = Connection(
        id=connection_id,
        provider=provider,
        repo_key=repo_key,
        base_url=base_url,
        webhook_secret_enc=box.encrypt(body.webhook_secret) if body.webhook_secret else existing.webhook_secret_enc,
        webhook_secret_hash=hash_secret(body.webhook_secret) if body.webhook_secret else existing.webhook_secret_hash,
        git_token_enc=box.encrypt(body.git_token) if body.git_token else existing.git_token_enc,
        llm_profile=body.llm_profile,
        triggers=body.triggers,
        max_impact_callers=body.max_impact_callers,
        enabled=body.enabled,
        auto_approve=body.auto_approve,
        auto_merge=body.auto_merge,
        merge_method=body.merge_method,
    )
    db.upsert_connection(updated)
    return {"id": connection_id}


@app.post("/admin/connections/{connection_id}/rotate-secret")
def rotate_secret(connection_id: str, body: SecretRotateIn, _: None = Depends(require_admin_header)) -> dict:
    box = _box()
    db = _db()
    connection = db.get_connection(connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="Unknown connection")
    secret_hash = hash_secret(body.webhook_secret) if connection.provider == "gitlab" else None
    db.rotate_webhook_secret(connection_id, box.encrypt(body.webhook_secret), secret_hash)
    return {"id": connection_id, "rotated": True}


@app.post("/admin/llm-profiles/{name}")
def upsert_profile(name: str, body: LlmProfileIn, _: None = Depends(require_admin_header)) -> dict:
    from app.llm_catalog import LlmCatalogError, require_listed_model, require_llm_provider, resolve_api_base

    db = _db()
    existing = db.get_llm_profile(name)
    try:
        provider = require_llm_provider(body.provider)
        api_base = resolve_api_base(provider, body.api_base)
        api_key = body.api_key or (_box().decrypt(existing["api_key_enc"]) if existing else "")
        stored_model = require_listed_model(provider, api_key, api_base, body.model)
    except LlmCatalogError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    key_enc = _box().encrypt(api_key) if body.api_key or existing is None else existing["api_key_enc"]
    db.upsert_llm_profile(name, key_enc, api_base, stored_model, provider=provider)
    return {"name": name}


def run() -> None:
    import threading

    from app.supervisor import start_worker, stop_worker, watch_worker

    settings = load_settings()
    if not settings.token_enc_key:
        raise RuntimeError("TOKEN_ENC_KEY is required")
    worker = start_worker()
    stop_watch = threading.Event()
    watch_worker(worker, stop_watch)
    try:
        import uvicorn

        uvicorn.run("app.main:app", host=settings.listen_host, port=settings.listen_port, reload=False)
    finally:
        stop_watch.set()
        stop_worker(worker)


if __name__ == "__main__":
    run()
