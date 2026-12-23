"""English HTMX admin screens."""

from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.auth import (
    clear_auth_cookies,
    clear_login_failures,
    create_login_session,
    csrf_ok,
    hash_password,
    load_session,
    login_allowed,
    new_csrf_token,
    password_meets_policy,
    record_login_failure,
    set_csrf_cookie,
    set_session_cookie,
    verify_password,
)
from app.db import Connection, Database, ensure_data_dirs
from app.forms import form_list, read_form, read_form_multi
from app.guards import GuardError, require_http_url, require_provider, require_repo_key
from app.llm_catalog import (
    KEY_OPTIONAL_PROVIDERS,
    LLM_PROVIDERS,
    LlmCatalogError,
    list_models,
    require_listed_model,
    require_llm_provider,
    resolve_api_base,
)
from app.manual_review import ManualReviewError, submit_review_url
from app.permissions import (
    ALL_PERMISSIONS,
    PERM_MANAGE_CONNECTIONS,
    PERM_MANAGE_LLM,
    PERM_MANAGE_SETTINGS,
    PERM_MANAGE_USERS,
    PERM_RUN_REVIEW,
    PERM_VIEW_JOBS,
    PERMISSION_LABELS,
    ROLE_ADMIN,
    ROLE_LABELS,
    ROLE_VIEWER,
    encode_permissions,
    generate_password,
    has_permission,
    permission_flags,
    public_user,
    role_is_valid,
    user_is_enabled,
    username_is_valid,
)
from app.queue import cancel_rq_job, enqueue_job
from app.security import SecretBox, hash_secret, new_connection_id
from app.settings import CSRF_COOKIE_NAME, EDITABLE_SETTING_KEYS, effective_settings, load_settings
from app.setup_wizard import SETUP_WEBHOOK_ACK, STEP_CONNECTION, STEP_LLM, can_run_setup, current_setup_step

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))
router = APIRouter()


def _db() -> Database:
    settings = load_settings()
    ensure_data_dirs(settings)
    return Database(settings)


def _box() -> SecretBox:
    return SecretBox(load_settings().token_enc_key)


def _html(request: Request, name: str, context: dict, status_code: int = 200) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(request, name, context, status_code=status_code)


def _csrf_page(request: Request, name: str, extra: dict | None = None, status_code: int = 200) -> HTMLResponse:
    token = request.cookies.get(CSRF_COOKIE_NAME) or new_csrf_token()
    context = {"user": None, "csrf_token": token, "flash": None, **(extra or {})}
    response = _html(request, name, context, status_code=status_code)
    set_csrf_cookie(response, token, request)
    return response


def _require_user(request: Request, db: Database):
    loaded = load_session(request, db)
    if loaded is None:
        return None
    return loaded


def _ui_context(request: Request, db: Database, extra: dict | None = None) -> dict | RedirectResponse:
    loaded = _require_user(request, db)
    if loaded is None:
        target = "/setup" if db.user_count() == 0 else "/login"
        return RedirectResponse(target, status_code=303)
    context = {
        "user": loaded["user"],
        "csrf_token": loaded["session"]["csrf_token"],
        "flash": request.query_params.get("flash"),
        "current_path": request.url.path,
        "can": permission_flags(loaded["user"]),
    }
    if extra:
        context.update(extra)
    return context


def _forbidden(request: Request, context: dict) -> HTMLResponse:
    return _html(request, "forbidden.html", context, status_code=403)


def _page(request: Request, db: Database, permission: str | None = None, extra: dict | None = None):
    context = _ui_context(request, db, extra)
    if isinstance(context, RedirectResponse):
        return context
    if permission and not has_permission(context["user"], permission):
        return _forbidden(request, context)
    return context


def _require_permission(request: Request, loaded: dict, permission: str):
    if has_permission(loaded["user"], permission):
        return None
    context = {
        "user": loaded["user"],
        "csrf_token": loaded["session"]["csrf_token"],
        "flash": None,
        "current_path": request.url.path,
        "can": permission_flags(loaded["user"]),
    }
    return _forbidden(request, context)


def _check_csrf(request: Request, form: dict, session_csrf: str | None) -> None:
    if not csrf_ok(request, form.get("csrf_token", ""), session_csrf):
        raise HTTPException(status_code=403, detail="CSRF token mismatch")


@router.get("/")
def root(request: Request):
    db = _db()
    if db.user_count() == 0:
        return RedirectResponse("/setup", status_code=303)
    if load_session(request, db) is None:
        return RedirectResponse("/login", status_code=303)
    return RedirectResponse("/ui", status_code=303)


@router.get("/setup")
def setup_form(request: Request):
    db = _db()
    if db.user_count() > 0:
        if load_session(request, db) is not None:
            return RedirectResponse("/ui", status_code=303)
        return RedirectResponse("/login", status_code=303)
    return _csrf_page(request, "setup.html")


@router.post("/setup")
async def setup_submit(request: Request):
    db = _db()
    if db.user_count() > 0:
        return RedirectResponse("/login", status_code=303)
    form = await read_form(request)
    _check_csrf(request, form, None)
    username = form.get("username", "").strip()
    password = form.get("password", "")
    confirm = form.get("password_confirm", "")
    if not username or password != confirm or not password_meets_policy(password):
        return _csrf_page(
            request,
            "setup.html",
            {"error": "Username is required. Password must be at least 12 characters and match."},
            status_code=400,
        )
    user_id = secrets.token_urlsafe(12)
    if not db.create_first_user(user_id, username, hash_password(password)):
        return RedirectResponse("/login", status_code=303)
    session_id, csrf = create_login_session(db, user_id)
    response = RedirectResponse("/ui", status_code=303)
    set_session_cookie(response, session_id, request)
    set_csrf_cookie(response, csrf, request)
    return response


@router.get("/login")
def login_form(request: Request):
    db = _db()
    if db.user_count() == 0:
        return RedirectResponse("/setup", status_code=303)
    if load_session(request, db) is not None:
        return RedirectResponse("/ui", status_code=303)
    return _csrf_page(request, "login.html")


@router.post("/login")
async def login_submit(request: Request):
    db = _db()
    form = await read_form(request)
    _check_csrf(request, form, None)
    client_key = request.client.host if request.client else "unknown"
    if not login_allowed(client_key):
        return _csrf_page(request, "login.html", {"error": "Too many failed sign-in attempts."}, status_code=429)
    user = db.get_user_by_username(form.get("username", "").strip())
    if user is None or not verify_password(form.get("password", ""), user["password_hash"]):
        record_login_failure(client_key)
        return _csrf_page(request, "login.html", {"error": "Invalid username or password."}, status_code=401)
    if not user_is_enabled(user):
        return _csrf_page(request, "login.html", {"error": "This account is locked."}, status_code=401)
    clear_login_failures(client_key)
    session_id, csrf = create_login_session(db, user["id"])
    response = RedirectResponse("/ui", status_code=303)
    set_session_cookie(response, session_id, request)
    set_csrf_cookie(response, csrf, request)
    return response


@router.post("/logout")
async def logout(request: Request):
    db = _db()
    loaded = load_session(request, db)
    form = await read_form(request)
    if loaded:
        _check_csrf(request, form, loaded["session"]["csrf_token"])
        db.delete_session(loaded["session"]["id"])
    response = RedirectResponse("/login", status_code=303)
    clear_auth_cookies(response)
    return response


@router.get("/ui")
def dashboard(request: Request):
    db = _db()
    connections = db.list_connections()
    jobs = db.list_jobs()
    context = _page(
        request,
        db,
        extra={
            "connection_count": len(connections),
            "enabled_count": sum(1 for item in connections if item.enabled),
            "active_job_count": sum(1 for job in jobs if job["status"] in {"queued", "running"}),
            "failed_job_count": sum(1 for job in jobs if job["status"] == "failed"),
            "llm_count": len(db.list_llm_profiles()),
            "recent_jobs": jobs[:8],
        },
    )
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "dashboard.html", context)


@router.get("/ui/connections")
def connections_page(request: Request):
    db = _db()
    context = _page(request, db, PERM_MANAGE_CONNECTIONS, {"connections": db.list_connections()})
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "connections.html", context)


@router.get("/ui/connections/new")
def connection_new(request: Request):
    db = _db()
    context = _page(
        request,
        db,
        PERM_MANAGE_CONNECTIONS,
        {"heading": "Add connection", "action": "/ui/connections", "connection": None, "error": None},
    )
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "connection_form.html", context)


def _connection_from_form(form: dict[str, str], existing: Connection | None) -> Connection:
    box = _box()
    try:
        provider = require_provider(form.get("provider") or (existing.provider if existing else "github"))
        repo_key = require_repo_key(form.get("repo_key") or (existing.repo_key if existing else ""))
        base_url = require_http_url(form.get("base_url") or (existing.base_url if existing else ""))
    except GuardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    secret = form.get("webhook_secret") or ""
    token = form.get("git_token") or ""
    if existing is None and (not secret or not token):
        raise HTTPException(status_code=400, detail="webhook_secret and git_token are required")
    triggers = form_list(form, "triggers") or ["open", "push"]
    try:
        max_callers = int(form.get("max_impact_callers") or 15)
    except ValueError:
        max_callers = 15
    return Connection(
        id=existing.id if existing else new_connection_id(),
        provider=provider,
        repo_key=repo_key,
        base_url=base_url,
        webhook_secret_enc=box.encrypt(secret) if secret else existing.webhook_secret_enc,
        webhook_secret_hash=hash_secret(secret) if secret and provider == "gitlab" else (
            existing.webhook_secret_hash if existing else None
        ),
        git_token_enc=box.encrypt(token) if token else existing.git_token_enc,
        llm_profile=form.get("llm_profile") or "default",
        triggers=triggers,
        max_impact_callers=max_callers,
        enabled=form.get("enabled") == "1",
        auto_approve=existing.auto_approve if existing else None,
        auto_merge=existing.auto_merge if existing else None,
        merge_method=existing.merge_method if existing else None,
    )


@router.post("/ui/connections")
async def connection_create(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_CONNECTIONS)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    db.upsert_connection(_connection_from_form(form, None))
    return RedirectResponse("/ui/connections?flash=Connection saved", status_code=303)


@router.get("/ui/connections/{connection_id}")
def connection_edit(request: Request, connection_id: str):
    db = _db()
    connection = db.get_connection(connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="Unknown connection")
    context = _page(
        request,
        db,
        PERM_MANAGE_CONNECTIONS,
        {
            "heading": "Edit connection",
            "action": f"/ui/connections/{connection_id}",
            "connection": connection,
            "error": None,
        },
    )
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "connection_form.html", context)


@router.post("/ui/connections/{connection_id}")
async def connection_update(request: Request, connection_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_CONNECTIONS)
    if denied is not None:
        return denied
    existing = db.get_connection(connection_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Unknown connection")
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    db.upsert_connection(_connection_from_form(form, existing))
    return RedirectResponse("/ui/connections?flash=Connection updated", status_code=303)


@router.post("/ui/connections/{connection_id}/toggle")
async def connection_toggle(request: Request, connection_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_CONNECTIONS)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    connection = db.get_connection(connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="Unknown connection")
    db.set_connection_enabled(connection_id, not connection.enabled)
    return RedirectResponse("/ui/connections?flash=Connection status updated", status_code=303)


def _public_base(request: Request) -> str:
    configured = load_settings().public_base_url
    if configured:
        return configured
    return str(request.base_url).rstrip("/")


@router.get("/ui/webhooks")
def webhooks_page(request: Request):
    db = _db()
    base = _public_base(request)
    items = [
        {
            "id": connection.id,
            "repo_key": connection.repo_key,
            "provider": connection.provider,
            "webhook_url": f"{base}/webhooks/{connection.provider}/{connection.id}",
        }
        for connection in db.list_connections()
    ]
    context = _page(request, db, PERM_MANAGE_CONNECTIONS, {"connections": items, "revealed_secret": None})
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "webhooks.html", context)


@router.post("/ui/webhooks/{connection_id}/rotate")
async def webhook_rotate(request: Request, connection_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_CONNECTIONS)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    connection = db.get_connection(connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="Unknown connection")
    secret = form.get("webhook_secret") or ""
    if not secret:
        raise HTTPException(status_code=400, detail="webhook_secret is required")
    secret_hash = hash_secret(secret) if connection.provider == "gitlab" else None
    db.rotate_webhook_secret(connection_id, _box().encrypt(secret), secret_hash)
    base = _public_base(request)
    items = [
        {
            "id": item.id,
            "repo_key": item.repo_key,
            "provider": item.provider,
            "webhook_url": f"{base}/webhooks/{item.provider}/{item.id}",
        }
        for item in db.list_connections()
    ]
    return _html(
        request,
        "webhooks.html",
        {
            "user": loaded["user"],
            "csrf_token": loaded["session"]["csrf_token"],
            "flash": "Secret rotated",
            "current_path": request.url.path,
            "can": permission_flags(loaded["user"]),
            "connections": items,
            "revealed_secret": secret,
        },
    )


def _llm_page(request: Request, db: Database, extra: dict | None = None, status_code: int = 200):
    payload = {
        "profiles": db.list_llm_profiles(),
        "providers": sorted(LLM_PROVIDERS),
        "models": [],
        "error": None,
    }
    if extra:
        payload.update(extra)
    context = _page(request, db, PERM_MANAGE_LLM, payload)
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "llm.html", context, status_code=status_code)


def _llm_form_values(form: dict[str, str], existing: dict | None) -> tuple[str, str, str, str, str]:
    try:
        provider = require_llm_provider(form.get("provider") or (existing or {}).get("provider") or "deepseek")
        api_base = resolve_api_base(provider, form.get("api_base") or (existing or {}).get("api_base"))
    except LlmCatalogError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    api_key = form.get("api_key") or ""
    if not api_key and existing:
        api_key = _box().decrypt(existing["api_key_enc"])
    if provider not in KEY_OPTIONAL_PROVIDERS and not api_key:
        raise HTTPException(status_code=400, detail="API key is required")
    model = (form.get("model") or "").strip()
    if not model:
        raise HTTPException(status_code=400, detail="model is required")
    return provider, api_key, api_base, model, form.get("name", "").strip()


@router.get("/ui/llm")
def llm_page(request: Request):
    db = _db()
    return _llm_page(request, db)


@router.post("/ui/llm/models")
async def llm_models(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_LLM)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    name = form.get("name", "").strip()
    existing = db.get_llm_profile(name) if name else None
    try:
        fetch_form = {**form, "model": form.get("model") or "pending"}
        provider, api_key, api_base, _, _ = _llm_form_values(fetch_form, existing)
        try:
            models = list_models(provider, api_key, api_base)
        except LlmCatalogError:
            raise
        except Exception as exc:
            raise LlmCatalogError("Unable to fetch models from the provider") from exc
    except (HTTPException, LlmCatalogError) as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        return _llm_page(request, db, {"error": detail}, status_code=400)
    return _llm_page(
        request,
        db,
        {
            "models": models,
            "selected_provider": provider,
            "selected_name": name or "default",
            "selected_base": form.get("api_base") or "",
        },
    )


@router.post("/ui/llm")
async def llm_save(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_LLM)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    name = form.get("name", "").strip()
    existing = db.get_llm_profile(name) if name else None
    try:
        if not name:
            raise HTTPException(status_code=400, detail="name is required")
        provider, api_key, api_base, model, _ = _llm_form_values(form, existing)
        stored_model = require_listed_model(provider, api_key, api_base, model)
    except (HTTPException, LlmCatalogError) as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        return _llm_page(
            request,
            db,
            {
                "error": detail,
                "selected_provider": form.get("provider") or "deepseek",
                "selected_name": name or "default",
                "selected_base": form.get("api_base") or "",
            },
            status_code=400,
        )
    key_enc = _box().encrypt(api_key) if form.get("api_key") or existing is None else existing["api_key_enc"]
    db.upsert_llm_profile(name, key_enc, api_base, stored_model, provider=provider)
    return RedirectResponse("/ui/llm?flash=LLM profile saved", status_code=303)


@router.get("/ui/jobs")
def jobs_page(request: Request):
    db = _db()
    context = _page(request, db, PERM_VIEW_JOBS, {"jobs": db.list_jobs(), "error": None, "review_url": ""})
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "jobs.html", context)


@router.get("/ui/manual-review")
def manual_review_get():
    return RedirectResponse("/ui/jobs", status_code=303)


@router.post("/ui/manual-review")
async def jobs_manual_review(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_RUN_REVIEW)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    review_url = (form.get("url") or "").strip()
    try:
        result = submit_review_url(review_url, db)
    except ManualReviewError as exc:
        context = _page(
            request,
            db,
            PERM_VIEW_JOBS,
            {"jobs": db.list_jobs(), "error": str(exc), "review_url": review_url},
        )
        if isinstance(context, (RedirectResponse, HTMLResponse)):
            return context
        return _html(request, "jobs.html", context, status_code=exc.status_code)
    return RedirectResponse(f"/ui/jobs/{result['job_id']}", status_code=303)


@router.get("/ui/jobs/table")
def jobs_table(request: Request):
    db = _db()
    context = _page(request, db, PERM_VIEW_JOBS, {"jobs": db.list_jobs()})
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "jobs_table.html", context)


@router.get("/ui/jobs/{job_id}")
def job_detail(request: Request, job_id: str):
    db = _db()
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    context = _page(request, db, PERM_VIEW_JOBS, {"job": job, "logs": db.list_job_logs(job_id)})
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "job_detail.html", context)


@router.post("/ui/jobs/{job_id}/cancel")
async def job_cancel(request: Request, job_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_RUN_REVIEW)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    db.set_job_status(job_id, "cancelled")
    db.append_job_log(job_id, "Cancelled from the admin UI")
    cancel_rq_job(job_id, load_settings())
    return RedirectResponse("/ui/jobs?flash=Job cancelled", status_code=303)


@router.post("/ui/jobs/{job_id}/retry")
async def job_retry(request: Request, job_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_RUN_REVIEW)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    attempts = int(job.get("attempts") or 0) + 1
    db.upsert_job(
        job_id,
        job["connection_id"],
        job["provider"],
        job["repo_key"],
        int(job["mr_iid"]),
        job["head_sha"],
        "queued",
        attempts,
    )
    db.append_job_log(job_id, "Queued for retry")
    enqueue_job(
        {
            "job_id": job_id,
            "connection_id": job["connection_id"],
            "provider": job["provider"],
            "repo_key": job["repo_key"],
            "mr_iid": job["mr_iid"],
            "head_sha": job["head_sha"],
            "base_sha": job["head_sha"],
            "pr_url": job.get("pr_url") or "",
            "attempts": attempts,
        },
        load_settings(),
    )
    return RedirectResponse("/ui/jobs?flash=Job retried", status_code=303)


@router.get("/ui/settings")
def settings_page(request: Request):
    db = _db()
    context = _page(request, db, PERM_MANAGE_SETTINGS, {"settings": effective_settings(db)})
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "settings.html", context)


@router.post("/ui/settings")
async def settings_save(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_SETTINGS)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    bool_keys = {"AUTO_APPROVE_CLEAN_REVIEW", "AUTO_MERGE_CLEAN_REVIEW", "REQUIRE_CI_FOR_AUTO_MERGE"}
    for key in EDITABLE_SETTING_KEYS:
        if key in bool_keys:
            db.set_hub_setting(key, "true" if form.get(key) == "true" else "false")
        elif form.get(key):
            db.set_hub_setting(key, form.get(key, ""))
    return RedirectResponse("/ui/settings?flash=Settings saved", status_code=303)


@router.get("/ui/password")
def password_page(request: Request):
    db = _db()
    context = _ui_context(request, db, {"error": None})
    if isinstance(context, RedirectResponse):
        return context
    return _html(request, "password.html", context)


@router.post("/ui/password")
async def password_save(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    user = loaded["user"]
    if not verify_password(form.get("current_password", ""), user["password_hash"]):
        context = _ui_context(request, db, {"error": "Current password is incorrect."})
        return _html(request, "password.html", context, status_code=400)
    password = form.get("password", "")
    if password != form.get("password_confirm", "") or not password_meets_policy(password):
        context = _ui_context(request, db, {"error": "New password must be at least 12 characters and match."})
        return _html(request, "password.html", context, status_code=400)
    db.update_password(user["id"], hash_password(password))
    db.delete_other_sessions(user["id"], loaded["session"]["id"])
    return RedirectResponse("/ui/password?flash=Password updated", status_code=303)


def _users_payload(db: Database, extra: dict | None = None) -> dict:
    payload = {
        "users": [public_user(row) for row in db.list_users()],
        "role_labels": ROLE_LABELS,
        "permission_labels": PERMISSION_LABELS,
        "selected_role": ROLE_VIEWER,
        "generated_password": None,
        "generated_username": None,
        "error": None,
    }
    if extra:
        payload.update(extra)
    return payload


def _users_page(request: Request, db: Database, extra: dict | None = None, status_code: int = 200):
    context = _page(request, db, PERM_MANAGE_USERS, _users_payload(db, extra))
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "users.html", context, status_code=status_code)


def _last_enabled_admin(db: Database, user: dict) -> bool:
    return user.get("role") == ROLE_ADMIN and user_is_enabled(user) and db.count_enabled_admins() <= 1


def _user_form_page(
    request: Request, db: Database, account: dict, extra: dict | None = None, status_code: int = 200
):
    payload = {
        "account": public_user(account),
        "role_labels": ROLE_LABELS,
        "permission_labels": PERMISSION_LABELS,
        "lock_admin": _last_enabled_admin(db, account),
        "generated_password": None,
        "error": None,
    }
    if extra:
        payload.update(extra)
    context = _page(request, db, PERM_MANAGE_USERS, payload)
    if isinstance(context, (RedirectResponse, HTMLResponse)):
        return context
    return _html(request, "user_form.html", context, status_code=status_code)


@router.get("/ui/users")
def users_page(request: Request):
    db = _db()
    return _users_page(request, db)


@router.post("/ui/users")
async def users_create(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_USERS)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    username = form.get("username", "").strip()
    role = form.get("role") or ROLE_VIEWER
    if not username_is_valid(username) or not role_is_valid(role):
        return _users_page(
            request,
            db,
            {"error": "Username is invalid or the role is not supported.", "selected_role": role},
            status_code=400,
        )
    password = generate_password()
    user_id = secrets.token_urlsafe(12)
    if not db.create_user(user_id, username, hash_password(password), role, None):
        return _users_page(
            request,
            db,
            {"error": "That username already exists.", "selected_role": role},
            status_code=400,
        )
    return _users_page(
        request,
        db,
        {"generated_password": password, "generated_username": username},
    )


@router.get("/ui/users/{user_id}")
def user_edit(request: Request, user_id: str):
    db = _db()
    account = db.get_user(user_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Unknown user")
    return _user_form_page(request, db, account)


@router.post("/ui/users/{user_id}")
async def user_update(request: Request, user_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_USERS)
    if denied is not None:
        return denied
    account = db.get_user(user_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Unknown user")
    form_multi = await read_form_multi(request)
    form = {key: values[-1] if values else "" for key, values in form_multi.items()}
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    role = form.get("role") or account.get("role") or ROLE_VIEWER
    if not role_is_valid(role):
        return _user_form_page(request, db, account, {"error": "That role is not supported."}, status_code=400)
    if _last_enabled_admin(db, account) and role != ROLE_ADMIN:
        return _user_form_page(
            request,
            db,
            account,
            {"error": "At least one enabled admin account must remain."},
            status_code=400,
        )
    posted = [item for item in ALL_PERMISSIONS if item in (form_multi.get("permissions") or [])]
    if role == ROLE_ADMIN:
        permissions_json = None
    elif posted:
        permissions_json = encode_permissions(posted)
    else:
        permissions_json = None
    db.update_user_access(user_id, role, permissions_json)
    return RedirectResponse("/ui/users?flash=Account updated", status_code=303)


@router.post("/ui/users/{user_id}/reset")
async def user_reset_password(request: Request, user_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_USERS)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    account = db.get_user(user_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Unknown user")
    password = generate_password()
    db.update_password(user_id, hash_password(password))
    db.delete_sessions_for_user(user_id)
    return _users_page(
        request,
        db,
        {"generated_password": password, "generated_username": account["username"]},
    )


@router.post("/ui/users/{user_id}/lock")
async def user_lock(request: Request, user_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_USERS)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    account = db.get_user(user_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Unknown user")
    if _last_enabled_admin(db, account):
        return _users_page(
            request,
            db,
            {"error": "The last enabled admin account cannot be locked."},
            status_code=400,
        )
    db.set_user_enabled(user_id, False)
    db.delete_sessions_for_user(user_id)
    return RedirectResponse("/ui/users?flash=Account locked", status_code=303)


@router.post("/ui/users/{user_id}/unlock")
async def user_unlock(request: Request, user_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_permission(request, loaded, PERM_MANAGE_USERS)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    account = db.get_user(user_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Unknown user")
    db.set_user_enabled(user_id, True)
    return RedirectResponse("/ui/users?flash=Account unlocked", status_code=303)


def _require_setup(request: Request, loaded: dict):
    if can_run_setup(loaded["user"]):
        return None
    context = {
        "user": loaded["user"],
        "csrf_token": loaded["session"]["csrf_token"],
        "flash": None,
        "current_path": request.url.path,
        "can": permission_flags(loaded["user"]),
    }
    return _forbidden(request, context)


def _setup_payload(request: Request, db: Database, extra: dict | None = None) -> dict:
    step = current_setup_step(db)
    overlay = db.get_hub_settings()
    base = _public_base(request)
    payload = {
        "step": step,
        "llm_done": bool(db.list_llm_profiles()),
        "connection_done": bool(db.list_connections()),
        "webhook_done": overlay.get(SETUP_WEBHOOK_ACK) == "true",
        "settings_done": any(key in overlay for key in EDITABLE_SETTING_KEYS),
        "providers": sorted(LLM_PROVIDERS),
        "models": [],
        "settings": effective_settings(db),
        "connections": [
            {
                "id": item.id,
                "repo_key": item.repo_key,
                "provider": item.provider,
                "webhook_url": f"{base}/webhooks/{item.provider}/{item.id}",
            }
            for item in db.list_connections()
        ],
        "error": None,
    }
    if extra:
        payload.update(extra)
    return payload


def _setup_page(request: Request, db: Database, extra: dict | None = None, status_code: int = 200):
    loaded = _require_user(request, db)
    if loaded is None:
        target = "/setup" if db.user_count() == 0 else "/login"
        return RedirectResponse(target, status_code=303)
    denied = _require_setup(request, loaded)
    if denied is not None:
        return denied
    context = _ui_context(request, db, _setup_payload(request, db, extra))
    if isinstance(context, RedirectResponse):
        return context
    return _html(request, "setup_wizard.html", context, status_code=status_code)


def _save_settings_form(db: Database, form: dict[str, str], keep_defaults: bool) -> None:
    settings = effective_settings(db)
    bool_keys = {"AUTO_APPROVE_CLEAN_REVIEW", "AUTO_MERGE_CLEAN_REVIEW", "REQUIRE_CI_FOR_AUTO_MERGE"}
    defaults = {
        "AUTO_APPROVE_CLEAN_REVIEW": "true" if settings.auto_approve_clean_review else "false",
        "AUTO_MERGE_CLEAN_REVIEW": "true" if settings.auto_merge_clean_review else "false",
        "REQUIRE_CI_FOR_AUTO_MERGE": "true" if settings.require_ci_for_auto_merge else "false",
        "AUTO_MERGE_METHOD": settings.auto_merge_method,
        "AUTO_MERGE_CI_WAIT_SECONDS": str(settings.auto_merge_ci_wait_seconds),
        "MAX_IMPACT_CALLERS": str(settings.max_impact_callers),
        "IMPACT_MAX_CHARS": str(settings.impact_max_chars),
        "JOB_RETRY_LIMIT": str(settings.job_retry_limit),
        "PR_AGENT_MODEL": settings.pr_agent_model,
    }
    for key in EDITABLE_SETTING_KEYS:
        if keep_defaults:
            db.set_hub_setting(key, defaults[key])
        elif key in bool_keys:
            db.set_hub_setting(key, "true" if form.get(key) == "true" else "false")
        elif form.get(key):
            db.set_hub_setting(key, form.get(key, ""))


@router.get("/ui/setup")
def setup_wizard_page(request: Request):
    return _setup_page(request, _db())


@router.post("/ui/setup/llm/models")
async def setup_llm_models(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_setup(request, loaded)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    name = form.get("name", "").strip()
    existing = db.get_llm_profile(name) if name else None
    try:
        fetch_form = {**form, "model": form.get("model") or "pending"}
        provider, api_key, api_base, _, _ = _llm_form_values(fetch_form, existing)
        models = list_models(provider, api_key, api_base)
    except (HTTPException, LlmCatalogError) as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        return _setup_page(request, db, {"error": detail}, status_code=400)
    return _setup_page(
        request,
        db,
        {
            "models": models,
            "selected_provider": provider,
            "selected_name": name or "default",
            "selected_base": form.get("api_base") or "",
            "step": STEP_LLM,
        },
    )


@router.post("/ui/setup/llm")
async def setup_llm_save(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_setup(request, loaded)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    name = form.get("name", "").strip()
    existing = db.get_llm_profile(name) if name else None
    try:
        if not name:
            raise HTTPException(status_code=400, detail="name is required")
        provider, api_key, api_base, model, _ = _llm_form_values(form, existing)
        stored_model = require_listed_model(provider, api_key, api_base, model)
    except (HTTPException, LlmCatalogError) as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        return _setup_page(
            request,
            db,
            {
                "error": detail,
                "selected_provider": form.get("provider") or "deepseek",
                "selected_name": name or "default",
                "selected_base": form.get("api_base") or "",
                "step": STEP_LLM,
            },
            status_code=400,
        )
    key_enc = _box().encrypt(api_key) if form.get("api_key") or existing is None else existing["api_key_enc"]
    db.upsert_llm_profile(name, key_enc, api_base, stored_model, provider=provider)
    return RedirectResponse("/ui/setup?flash=LLM profile saved", status_code=303)


@router.post("/ui/setup/connection")
async def setup_connection_save(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_setup(request, loaded)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    try:
        db.upsert_connection(_connection_from_form(form, None))
    except HTTPException as exc:
        return _setup_page(request, db, {"error": str(exc.detail), "step": STEP_CONNECTION}, status_code=400)
    return RedirectResponse("/ui/setup?flash=Connection saved", status_code=303)


@router.post("/ui/setup/webhook")
async def setup_webhook_ack(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_setup(request, loaded)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    db.set_hub_setting(SETUP_WEBHOOK_ACK, "true")
    return RedirectResponse("/ui/setup?flash=Webhook URLs confirmed", status_code=303)


@router.post("/ui/setup/settings")
async def setup_settings_save(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    denied = _require_setup(request, loaded)
    if denied is not None:
        return denied
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    _save_settings_form(db, form, keep_defaults=form.get("keep_defaults") == "1")
    return RedirectResponse("/ui/setup?flash=Settings saved", status_code=303)
