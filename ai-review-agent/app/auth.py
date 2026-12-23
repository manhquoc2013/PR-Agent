"""Password hashing, sessions, and CSRF for the admin UI."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from typing import Any

from fastapi import HTTPException, Request, Response

from app.db import Database
from app.permissions import user_is_enabled
from app.settings import (
    CSRF_COOKIE_NAME,
    MIN_PASSWORD_LENGTH,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    HubSettings,
    load_settings,
)

SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_MAXMEM = 64 * 1024 * 1024
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_FAILURES = 5
LOGIN_REDIS_PREFIX = "ai-review-agent:login:"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=SCRYPT_MAXMEM,
    )
    return "scrypt${}${}${}${}${}".format(
        SCRYPT_N,
        SCRYPT_R,
        SCRYPT_P,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n_raw, r_raw, p_raw, salt_b64, digest_b64 = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    salt = base64.b64decode(salt_b64.encode("ascii"))
    expected = base64.b64decode(digest_b64.encode("ascii"))
    actual = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=int(n_raw),
        r=int(r_raw),
        p=int(p_raw),
        dklen=len(expected),
        maxmem=SCRYPT_MAXMEM,
    )
    return hmac.compare_digest(actual, expected)


def password_meets_policy(password: str) -> bool:
    return len(password) >= MIN_PASSWORD_LENGTH


def session_secret(settings: HubSettings | None = None) -> str:
    settings = settings or load_settings()
    return (os.environ.get("SESSION_SECRET") or settings.token_enc_key).strip()


def sign_session_id(session_id: str, settings: HubSettings | None = None) -> str:
    secret = session_secret(settings).encode("utf-8")
    digest = hmac.new(secret, session_id.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{session_id}.{digest}"


def unsign_session_id(value: str, settings: HubSettings | None = None) -> str | None:
    if "." not in value:
        return None
    session_id, digest = value.rsplit(".", 1)
    expected = sign_session_id(session_id, settings).rsplit(".", 1)[1]
    if not hmac.compare_digest(digest, expected):
        return None
    return session_id


def new_csrf_token() -> str:
    return secrets.token_urlsafe(24)


def request_is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    forwarded = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return forwarded == "https"


def set_csrf_cookie(response: Response, token: str, request: Request) -> None:
    response.set_cookie(
        CSRF_COOKIE_NAME,
        token,
        httponly=True,
        samesite="lax",
        secure=request_is_https(request),
        max_age=SESSION_TTL_SECONDS,
        path="/",
    )


def set_session_cookie(
    response: Response, session_id: str, request: Request, settings: HubSettings | None = None
) -> None:
    response.set_cookie(
        SESSION_COOKIE_NAME,
        sign_session_id(session_id, settings),
        httponly=True,
        samesite="lax",
        secure=request_is_https(request),
        max_age=SESSION_TTL_SECONDS,
        path="/",
    )


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")


def _login_redis():
    from app.queue import redis_client

    return redis_client()


def _login_key(client_key: str) -> str:
    return f"{LOGIN_REDIS_PREFIX}{client_key}"


def login_allowed(client_key: str) -> bool:
    raw = _login_redis().get(_login_key(client_key))
    if raw is None:
        return True
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    try:
        return int(raw) < LOGIN_MAX_FAILURES
    except ValueError:
        return True


def record_login_failure(client_key: str) -> None:
    redis = _login_redis()
    key = _login_key(client_key)
    count = redis.incr(key)
    if int(count) == 1:
        redis.expire(key, LOGIN_WINDOW_SECONDS)


def clear_login_failures(client_key: str) -> None:
    _login_redis().delete(_login_key(client_key))


def create_login_session(db: Database, user_id: str) -> tuple[str, str]:
    session_id = secrets.token_urlsafe(24)
    csrf = new_csrf_token()
    db.create_session(session_id, user_id, csrf, int(time.time()) + SESSION_TTL_SECONDS)
    return session_id, csrf


def load_session(request: Request, db: Database, settings: HubSettings | None = None) -> dict[str, Any] | None:
    raw = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw:
        return None
    session_id = unsign_session_id(raw, settings)
    if not session_id:
        return None
    row = db.get_session(session_id)
    if row is None or int(row["expires_at"]) < int(time.time()):
        return None
    user = db.get_user(row["user_id"])
    if user is None:
        return None
    if not user_is_enabled(user):
        db.delete_session(session_id)
        return None
    return {"session": row, "user": user}


def require_ui_user(request: Request, db: Database) -> dict[str, Any]:
    loaded = load_session(request, db)
    if loaded is None:
        raise HTTPException(status_code=401, detail="Login required")
    return loaded


def csrf_ok(request: Request, form_token: str, session_csrf: str | None) -> bool:
    cookie_token = request.cookies.get(CSRF_COOKIE_NAME) or ""
    expected = session_csrf or cookie_token
    if not expected or not form_token:
        return False
    return hmac.compare_digest(form_token, expected)
