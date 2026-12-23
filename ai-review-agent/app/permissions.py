"""Role defaults and effective hub permissions."""

from __future__ import annotations

import json
import re
import secrets
from typing import Any

from app.settings import MIN_PASSWORD_LENGTH

ROLE_ADMIN = "admin"
ROLE_OPERATOR = "operator"
ROLE_VIEWER = "viewer"
ROLES = (ROLE_ADMIN, ROLE_OPERATOR, ROLE_VIEWER)

PERM_VIEW_JOBS = "view_jobs"
PERM_RUN_REVIEW = "run_review"
PERM_MANAGE_CONNECTIONS = "manage_connections"
PERM_MANAGE_LLM = "manage_llm"
PERM_MANAGE_SETTINGS = "manage_settings"
PERM_MANAGE_USERS = "manage_users"

ALL_PERMISSIONS: tuple[str, ...] = (
    PERM_VIEW_JOBS,
    PERM_RUN_REVIEW,
    PERM_MANAGE_CONNECTIONS,
    PERM_MANAGE_LLM,
    PERM_MANAGE_SETTINGS,
    PERM_MANAGE_USERS,
)

ROLE_DEFAULTS: dict[str, tuple[str, ...]] = {
    ROLE_ADMIN: ALL_PERMISSIONS,
    ROLE_OPERATOR: (PERM_VIEW_JOBS, PERM_RUN_REVIEW),
    ROLE_VIEWER: (PERM_VIEW_JOBS,),
}

ROLE_LABELS = {
    ROLE_ADMIN: "Quản trị",
    ROLE_OPERATOR: "Vận hành",
    ROLE_VIEWER: "Chỉ xem",
}

PERMISSION_LABELS = {
    PERM_VIEW_JOBS: "Xem công việc",
    PERM_RUN_REVIEW: "Chạy review",
    PERM_MANAGE_CONNECTIONS: "Quản lý kết nối và webhook",
    PERM_MANAGE_LLM: "Quản lý hồ sơ LLM",
    PERM_MANAGE_SETTINGS: "Quản lý cài đặt",
    PERM_MANAGE_USERS: "Quản lý tài khoản",
}

USERNAME_MAX_LENGTH = 64
USERNAME_PATTERN = re.compile(rf"^[A-Za-z0-9._-]{{1,{USERNAME_MAX_LENGTH}}}$")
GENERATED_PASSWORD_BYTES = 18
ENABLED_VALUE = 1


def username_is_valid(username: str) -> bool:
    return bool(USERNAME_PATTERN.fullmatch(username))


def role_is_valid(role: str) -> bool:
    return role in ROLES


def generate_password() -> str:
    password = secrets.token_urlsafe(GENERATED_PASSWORD_BYTES)
    while len(password) < MIN_PASSWORD_LENGTH:
        password = secrets.token_urlsafe(GENERATED_PASSWORD_BYTES)
    return password


def _parse_override(raw: Any) -> list[str] | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, list):
        parsed = raw
    else:
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return None
    if not isinstance(parsed, list):
        return None
    allowed = set(ALL_PERMISSIONS)
    return [str(item) for item in parsed if item in allowed]


def encode_permissions(permissions: list[str] | tuple[str, ...]) -> str:
    chosen = set(permissions)
    ordered = [item for item in ALL_PERMISSIONS if item in chosen]
    return json.dumps(ordered)


def effective_permissions(user: dict[str, Any] | None) -> tuple[str, ...]:
    if not user:
        return ()
    role = str(user.get("role") or ROLE_ADMIN)
    if role == ROLE_ADMIN:
        return ALL_PERMISSIONS
    override = _parse_override(user.get("permissions_json"))
    if override is not None:
        chosen = set(override)
        return tuple(item for item in ALL_PERMISSIONS if item in chosen)
    return ROLE_DEFAULTS.get(role, ())


def has_permission(user: dict[str, Any] | None, permission: str) -> bool:
    return permission in effective_permissions(user)


def permission_flags(user: dict[str, Any] | None) -> dict[str, bool]:
    granted = set(effective_permissions(user))
    return {name: name in granted for name in ALL_PERMISSIONS}


def user_is_enabled(user: dict[str, Any] | None) -> bool:
    if not user:
        return False
    return int(user.get("enabled", ENABLED_VALUE) or 0) == ENABLED_VALUE


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"],
        "username": user["username"],
        "role": user.get("role") or ROLE_ADMIN,
        "enabled": user_is_enabled(user),
        "permissions_json": user.get("permissions_json"),
        "created_at": user.get("created_at"),
        "permissions": list(effective_permissions(user)),
    }
