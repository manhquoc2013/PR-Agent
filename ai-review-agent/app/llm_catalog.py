"""LLM provider allowlist, model listing, and PR-Agent model ids."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import httpx

from app.guards import GuardError, require_http_url

LLM_PROVIDERS = frozenset({"deepseek", "openai", "openai_compat", "ollama", "openrouter", "anthropic"})
DEFAULT_API_BASES = {
    "deepseek": "https://api.deepseek.com",
    "openai": "https://api.openai.com/v1",
    "openai_compat": "",
    "ollama": "http://127.0.0.1:11434",
    "openrouter": "https://openrouter.ai/api/v1",
    "anthropic": "https://api.anthropic.com",
}
MODEL_PREFIX = {
    "deepseek": "deepseek",
    "openai": "openai",
    "openai_compat": "openai",
    "ollama": "ollama",
    "openrouter": "openrouter",
    "anthropic": "anthropic",
}
MODEL_LIST_TIMEOUT_SECONDS = 15
ANTHROPIC_API_VERSION = "2026-10-21"
OPENROUTER_MODEL_LIMIT = 500
KEY_OPTIONAL_PROVIDERS = frozenset({"ollama"})


class LlmCatalogError(ValueError):
    """Raised when provider input or model listing fails."""


def require_llm_provider(provider: str) -> str:
    value = (provider or "").strip().lower()
    if value not in LLM_PROVIDERS:
        raise LlmCatalogError("Unsupported LLM provider")
    return value


def infer_provider(model: str, stored: str | None = None) -> str:
    if stored:
        try:
            return require_llm_provider(stored)
        except LlmCatalogError:
            pass
    prefix = (model or "").split("/", 1)[0].lower()
    if prefix in LLM_PROVIDERS:
        return prefix
    return "deepseek"


def resolve_api_base(provider: str, api_base: str | None) -> str:
    provider = require_llm_provider(provider)
    raw = (api_base or "").strip() or DEFAULT_API_BASES[provider]
    if not raw:
        raise LlmCatalogError("API base is required")
    try:
        return require_http_url(raw)
    except GuardError as exc:
        raise LlmCatalogError(str(exc)) from exc


def models_url(provider: str, api_base: str) -> str:
    provider = require_llm_provider(provider)
    root = api_base.rstrip("/")
    if provider == "ollama":
        return f"{root}/api/tags"
    if provider == "anthropic":
        if root.endswith("/v1"):
            return f"{root}/models"
        return f"{root}/v1/models"
    path = urlsplit(root).path.rstrip("/")
    if path.endswith("/v1") or path.endswith("/api/v1"):
        url = f"{root}/models"
    elif provider == "deepseek":
        url = f"{root}/models"
    else:
        url = f"{root}/v1/models"
    if provider == "openrouter":
        return f"{url}?limit={OPENROUTER_MODEL_LIMIT}"
    return url


def _headers(provider: str, api_key: str) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if provider == "anthropic":
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = ANTHROPIC_API_VERSION
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _ids_from_payload(provider: str, payload: Any) -> list[str]:
    names: list[str] = []
    if provider == "ollama":
        rows = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise LlmCatalogError("Provider model list is invalid")
        for row in rows:
            if isinstance(row, dict):
                name = str(row.get("name") or row.get("model") or "").strip()
                if name:
                    names.append(name)
    else:
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise LlmCatalogError("Provider model list is invalid")
        for row in rows:
            if isinstance(row, dict):
                name = str(row.get("id") or "").strip()
                if name:
                    names.append(name)
    unique = list(dict.fromkeys(names))
    if not unique:
        raise LlmCatalogError("Provider returned no models")
    return unique


def list_models(provider: str, api_key: str, api_base: str | None) -> list[str]:
    provider = require_llm_provider(provider)
    key = (api_key or "").strip()
    if provider not in KEY_OPTIONAL_PROVIDERS and not key:
        raise LlmCatalogError("API key is required")
    base = resolve_api_base(provider, api_base)
    url = models_url(provider, base)
    try:
        response = httpx.get(
            url,
            headers=_headers(provider, key),
            timeout=MODEL_LIST_TIMEOUT_SECONDS,
            follow_redirects=False,
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise LlmCatalogError("Unable to fetch models from the provider") from exc
    return _ids_from_payload(provider, payload)


def bare_model_id(model: str) -> str:
    value = (model or "").strip()
    if "/" in value:
        return value.split("/", 1)[1]
    return value


def prefixed_model_id(provider: str, model: str) -> str:
    provider = require_llm_provider(provider)
    bare = bare_model_id(model)
    if not bare:
        raise LlmCatalogError("Model is required")
    prefix = MODEL_PREFIX[provider]
    if model.strip().startswith(f"{prefix}/"):
        return model.strip()
    return f"{prefix}/{bare}"


def require_listed_model(provider: str, api_key: str, api_base: str | None, model: str) -> str:
    try:
        listed = list_models(provider, api_key, api_base)
    except LlmCatalogError:
        raise
    except Exception as exc:
        raise LlmCatalogError("Unable to fetch models from the provider") from exc
    bare = bare_model_id(model)
    allowed = {bare_model_id(item) for item in listed} | set(listed)
    if model.strip() not in allowed and bare not in allowed:
        raise LlmCatalogError("Model is not in the provider list")
    return prefixed_model_id(provider, model)
