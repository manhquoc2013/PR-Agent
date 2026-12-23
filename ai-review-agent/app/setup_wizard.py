"""Resolve Setup wizard progress from saved hub state."""

from __future__ import annotations

from app.db import Database
from app.permissions import PERM_MANAGE_CONNECTIONS, PERM_MANAGE_LLM, PERM_MANAGE_SETTINGS, has_permission
from app.settings import EDITABLE_SETTING_KEYS

SETUP_WEBHOOK_ACK = "SETUP_WEBHOOK_ACK"
STEP_LLM = "llm"
STEP_CONNECTION = "connection"
STEP_WEBHOOK = "webhook"
STEP_SETTINGS = "settings"
STEP_DONE = "done"


def can_run_setup(user: dict | None) -> bool:
    return all(
        has_permission(user, permission)
        for permission in (PERM_MANAGE_LLM, PERM_MANAGE_CONNECTIONS, PERM_MANAGE_SETTINGS)
    )


def current_setup_step(db: Database) -> str:
    if not db.list_llm_profiles():
        return STEP_LLM
    if not db.list_connections():
        return STEP_CONNECTION
    overlay = db.get_hub_settings()
    if overlay.get(SETUP_WEBHOOK_ACK) != "true":
        return STEP_WEBHOOK
    if not any(key in overlay for key in EDITABLE_SETTING_KEYS):
        return STEP_SETTINGS
    return STEP_DONE
