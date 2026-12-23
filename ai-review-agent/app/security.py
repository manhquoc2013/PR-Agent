"""HMAC/token verification and Fernet encryption for stored secrets."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from app.settings import HubSettings, load_settings


class SecretBox:
    def __init__(self, key: str):
        if not key:
            raise RuntimeError("TOKEN_ENC_KEY is required")
        self._fernet = Fernet(key.encode("utf-8") if isinstance(key, str) else key)

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise RuntimeError("Failed to decrypt stored secret") from exc


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def constant_time_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def verify_github_signature(payload_body: bytes, secret_token: str, signature_header: str | None) -> None:
    if not signature_header:
        raise HTTPException(status_code=403, detail="x-hub-signature-256 header is missing")
    digest = hmac.new(secret_token.encode("utf-8"), msg=payload_body, digestmod=hashlib.sha256).hexdigest()
    expected = "sha256=" + digest
    try:
        matched = hmac.compare_digest(expected.encode("ascii"), signature_header.encode("ascii"))
    except UnicodeEncodeError as exc:
        raise HTTPException(status_code=403, detail="Request signatures did not match") from exc
    if not matched:
        raise HTTPException(status_code=403, detail="Request signatures did not match")


def verify_gitlab_token(header_token: str | None, secret_token: str) -> None:
    if not header_token or not constant_time_equals(header_token, secret_token):
        raise HTTPException(status_code=403, detail="GitLab webhook token mismatch")


def require_admin(authorization: str | None, settings: HubSettings | None = None) -> None:
    settings = settings or load_settings()
    expected = settings.admin_token
    if not expected:
        raise HTTPException(status_code=401, detail="Admin API is disabled")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing admin token")
    provided = authorization[len("Bearer "):]
    if not constant_time_equals(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid admin token")


def new_connection_id() -> str:
    return secrets.token_urlsafe(16)
