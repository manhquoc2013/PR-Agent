"""Vietnamese HTMX admin screens."""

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
from app.forms import form_list, read_form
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
from app.queue import cancel_rq_job, enqueue_job
from app.security import SecretBox, hash_secret, new_connection_id
from app.settings import CSRF_COOKIE_NAME, EDITABLE_SETTING_KEYS, effective_settings, load_settings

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
    }
    if extra:
        context.update(extra)
    return context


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
            {"error": "Tên đăng nhập bắt buộc, mật khẩu tối thiểu 12 ký tự và phải khớp."},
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
        return _csrf_page(request, "login.html", {"error": "Quá nhiều lần đăng nhập sai."}, status_code=429)
    user = db.get_user_by_username(form.get("username", "").strip())
    if user is None or not verify_password(form.get("password", ""), user["password_hash"]):
        record_login_failure(client_key)
        return _csrf_page(request, "login.html", {"error": "Sai tên đăng nhập hoặc mật khẩu."}, status_code=401)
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
    context = _ui_context(
        request,
        db,
        {
            "connection_count": len(connections),
            "enabled_count": sum(1 for item in connections if item.enabled),
            "active_job_count": sum(1 for job in jobs if job["status"] in {"queued", "running"}),
            "failed_job_count": sum(1 for job in jobs if job["status"] == "failed"),
            "llm_count": len(db.list_llm_profiles()),
            "recent_jobs": jobs[:8],
        },
    )
    if isinstance(context, RedirectResponse):
        return context
    return _html(request, "dashboard.html", context)


@router.get("/ui/connections")
def connections_page(request: Request):
    db = _db()
    context = _ui_context(request, db, {"connections": db.list_connections()})
    if isinstance(context, RedirectResponse):
        return context
    return _html(request, "connections.html", context)


@router.get("/ui/connections/new")
def connection_new(request: Request):
    db = _db()
    context = _ui_context(
        request,
        db,
        {"heading": "Thêm kết nối", "action": "/ui/connections", "connection": None, "error": None},
    )
    if isinstance(context, RedirectResponse):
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
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    db.upsert_connection(_connection_from_form(form, None))
    return RedirectResponse("/ui/connections?flash=Đã lưu kết nối", status_code=303)


@router.get("/ui/connections/{connection_id}")
def connection_edit(request: Request, connection_id: str):
    db = _db()
    connection = db.get_connection(connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="Unknown connection")
    context = _ui_context(
        request,
        db,
        {
            "heading": "Sửa kết nối",
            "action": f"/ui/connections/{connection_id}",
            "connection": connection,
            "error": None,
        },
    )
    if isinstance(context, RedirectResponse):
        return context
    return _html(request, "connection_form.html", context)


@router.post("/ui/connections/{connection_id}")
async def connection_update(request: Request, connection_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    existing = db.get_connection(connection_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Unknown connection")
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    db.upsert_connection(_connection_from_form(form, existing))
    return RedirectResponse("/ui/connections?flash=Đã cập nhật kết nối", status_code=303)


@router.post("/ui/connections/{connection_id}/toggle")
async def connection_toggle(request: Request, connection_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    connection = db.get_connection(connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="Unknown connection")
    db.set_connection_enabled(connection_id, not connection.enabled)
    return RedirectResponse("/ui/connections?flash=Đã đổi trạng thái", status_code=303)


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
    context = _ui_context(request, db, {"connections": items, "revealed_secret": None})
    if isinstance(context, RedirectResponse):
        return context
    return _html(request, "webhooks.html", context)


@router.post("/ui/webhooks/{connection_id}/rotate")
async def webhook_rotate(request: Request, connection_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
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
            "flash": "Đã xoay secret",
            "current_path": request.url.path,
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
    context = _ui_context(request, db, payload)
    if isinstance(context, RedirectResponse):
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
    return RedirectResponse("/ui/llm?flash=Đã lưu hồ sơ LLM", status_code=303)


@router.get("/ui/jobs")
def jobs_page(request: Request):
    db = _db()
    context = _ui_context(request, db, {"jobs": db.list_jobs(), "error": None, "review_url": ""})
    if isinstance(context, RedirectResponse):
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
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    review_url = (form.get("url") or "").strip()
    try:
        result = submit_review_url(review_url, db)
    except ManualReviewError as exc:
        context = _ui_context(
            request,
            db,
            {"jobs": db.list_jobs(), "error": str(exc), "review_url": review_url},
        )
        if isinstance(context, RedirectResponse):
            return context
        return _html(request, "jobs.html", context, status_code=exc.status_code)
    return RedirectResponse(f"/ui/jobs/{result['job_id']}", status_code=303)


@router.get("/ui/jobs/table")
def jobs_table(request: Request):
    db = _db()
    context = _ui_context(request, db, {"jobs": db.list_jobs()})
    if isinstance(context, RedirectResponse):
        return context
    return _html(request, "jobs_table.html", context)


@router.get("/ui/jobs/{job_id}")
def job_detail(request: Request, job_id: str):
    db = _db()
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    context = _ui_context(request, db, {"job": job, "logs": db.list_job_logs(job_id)})
    if isinstance(context, RedirectResponse):
        return context
    return _html(request, "job_detail.html", context)


@router.post("/ui/jobs/{job_id}/cancel")
async def job_cancel(request: Request, job_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    db.set_job_status(job_id, "cancelled")
    db.append_job_log(job_id, "Đã hủy từ giao diện quản trị")
    cancel_rq_job(job_id, load_settings())
    return RedirectResponse("/ui/jobs?flash=Đã hủy công việc", status_code=303)


@router.post("/ui/jobs/{job_id}/retry")
async def job_retry(request: Request, job_id: str):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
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
    db.append_job_log(job_id, "Đã xếp hàng chạy lại")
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
    return RedirectResponse("/ui/jobs?flash=Đã chạy lại", status_code=303)


@router.get("/ui/settings")
def settings_page(request: Request):
    db = _db()
    context = _ui_context(request, db, {"settings": effective_settings(db)})
    if isinstance(context, RedirectResponse):
        return context
    return _html(request, "settings.html", context)


@router.post("/ui/settings")
async def settings_save(request: Request):
    db = _db()
    loaded = _require_user(request, db)
    if loaded is None:
        return RedirectResponse("/login", status_code=303)
    form = await read_form(request)
    _check_csrf(request, form, loaded["session"]["csrf_token"])
    bool_keys = {"AUTO_APPROVE_CLEAN_REVIEW", "AUTO_MERGE_CLEAN_REVIEW", "REQUIRE_CI_FOR_AUTO_MERGE"}
    for key in EDITABLE_SETTING_KEYS:
        if key in bool_keys:
            db.set_hub_setting(key, "true" if form.get(key) == "true" else "false")
        elif form.get(key):
            db.set_hub_setting(key, form.get(key, ""))
    return RedirectResponse("/ui/settings?flash=Đã lưu cài đặt", status_code=303)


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
        context = _ui_context(request, db, {"error": "Mật khẩu hiện tại không đúng."})
        return _html(request, "password.html", context, status_code=400)
    password = form.get("password", "")
    if password != form.get("password_confirm", "") or not password_meets_policy(password):
        context = _ui_context(request, db, {"error": "Mật khẩu mới tối thiểu 12 ký tự và phải khớp."})
        return _html(request, "password.html", context, status_code=400)
    db.update_password(user["id"], hash_password(password))
    db.delete_other_sessions(user["id"], loaded["session"]["id"])
    return RedirectResponse("/ui/password?flash=Đã đổi mật khẩu", status_code=303)
