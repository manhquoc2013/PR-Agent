from __future__ import annotations

import pytest

from app.db import Database
from app.pr_agent_runner import apply_app_credentials
from app.security import SecretBox
from app.settings import load_settings
from tests.test_auth import _csrf, _setup
from tests.test_hub import _client


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


def test_require_llm_provider_rejects_unknown():
    from app.llm_catalog import require_llm_provider

    assert require_llm_provider("OpenAI") == "openai"
    with pytest.raises(ValueError, match="provider"):
        require_llm_provider("bedrock")


def test_list_models_parses_openai_payload(monkeypatch):
    from app import llm_catalog

    captured = {}

    def fake_get(url, headers=None, timeout=None, follow_redirects=None):
        captured["url"] = url
        captured["headers"] = headers
        return _FakeResponse({"data": [{"id": "gpt-4.1"}, {"id": "gpt-4o"}]})

    monkeypatch.setattr(llm_catalog.httpx, "get", fake_get)
    models = llm_catalog.list_models("openai", "sk-test", "")
    assert models == ["gpt-4.1", "gpt-4o"]
    assert captured["url"] == "https://api.openai.com/v1/models"
    assert captured["headers"]["Authorization"] == "Bearer sk-test"


def test_list_models_sends_anthropic_headers(monkeypatch):
    from app import llm_catalog

    captured = {}

    def fake_get(url, headers=None, timeout=None, follow_redirects=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["follow_redirects"] = follow_redirects
        return _FakeResponse({"data": [{"id": "claude-opus-5-5"}]})

    monkeypatch.setattr(llm_catalog.httpx, "get", fake_get)
    models = llm_catalog.list_models("anthropic", "sk-ant", "")
    assert models == ["claude-opus-5-5"]
    assert captured["url"] == "https://api.anthropic.com/v1/models"
    assert captured["headers"]["x-api-key"] == "sk-ant"
    assert captured["headers"]["Authorization"] == "Bearer sk-ant"
    assert captured["headers"]["anthropic-version"] == llm_catalog.ANTHROPIC_API_VERSION
    assert captured["follow_redirects"] is False


def test_list_models_parses_ollama_tags(monkeypatch):
    from app import llm_catalog

    def fake_get(url, headers=None, timeout=None, follow_redirects=None):
        assert url == "http://127.0.0.1:11434/api/tags"
        return _FakeResponse({"models": [{"name": "llama3:latest"}]})

    monkeypatch.setattr(llm_catalog.httpx, "get", fake_get)
    assert llm_catalog.list_models("ollama", "", "") == ["llama3:latest"]


def test_prefixed_model_id():
    from app.llm_catalog import prefixed_model_id

    assert prefixed_model_id("anthropic", "claude-opus-5-5") == "anthropic/claude-opus-5-5"
    assert prefixed_model_id("openai_compat", "local-model") == "openai/local-model"
    assert prefixed_model_id("deepseek", "deepseek/deepseek-v4-pro") == "deepseek/deepseek-v4-pro"


def test_resolve_api_base_rejects_metadata_host():
    from app.llm_catalog import LlmCatalogError, resolve_api_base

    with pytest.raises(LlmCatalogError, match="not allowed"):
        resolve_api_base("openai_compat", "http://169.254.169.254/")


def test_apply_credentials_sets_openrouter_key(hub_env, monkeypatch):
    seen = {}

    class Dyn:
        def set(self, key, value):
            seen[key] = value

    monkeypatch.setattr("pr_agent.config_loader.get_settings", lambda: Dyn())
    settings = load_settings()
    db = Database(settings)
    db.upsert_llm_profile(
        "default",
        SecretBox(settings.token_enc_key).encrypt("sk-or-test"),
        None,
        "openrouter/openai/gpt-4.1",
        provider="openrouter",
    )
    apply_app_credentials(settings, db, "default", "token", "github")
    assert seen["OPENROUTER.KEY"] == "sk-or-test"
    assert seen["CONFIG.MODEL"] == "openrouter/openai/gpt-4.1"


def test_apply_credentials_sets_anthropic_key(hub_env, monkeypatch):
    seen = {}

    class Dyn:
        def set(self, key, value):
            seen[key] = value

    monkeypatch.setattr("pr_agent.config_loader.get_settings", lambda: Dyn())
    settings = load_settings()
    db = Database(settings)
    db.upsert_llm_profile(
        "default",
        SecretBox(settings.token_enc_key).encrypt("sk-ant-test"),
        None,
        "anthropic/claude-opus-5-5",
        provider="anthropic",
    )
    apply_app_credentials(settings, db, "default", "token", "github")
    assert seen["ANTHROPIC.KEY"] == "sk-ant-test"
    assert seen["CONFIG.MODEL"] == "anthropic/claude-opus-5-5"


def test_llm_save_requires_fetched_model(hub_env, fake_redis, monkeypatch):
    from app import llm_catalog

    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    monkeypatch.setattr(llm_catalog, "list_models", lambda *args, **kwargs: ["deepseek-v4-pro"])
    page = client.get("/ui/llm")
    denied = client.post(
        "/ui/llm",
        data={
            "csrf_token": _csrf(page.text),
            "name": "default",
            "provider": "deepseek",
            "api_key": "sk-deepseek",
            "api_base": "",
            "model": "not-in-list",
        },
    )
    assert denied.status_code == 400
    saved = client.post(
        "/ui/llm",
        data={
            "csrf_token": _csrf(client.get("/ui/llm").text),
            "name": "default",
            "provider": "deepseek",
            "api_key": "sk-deepseek",
            "api_base": "",
            "model": "deepseek-v4-pro",
        },
        follow_redirects=False,
    )
    assert saved.status_code in {302, 303}
    profile = Database(load_settings()).get_llm_profile("default")
    assert profile["provider"] == "deepseek"
    assert profile["model"] == "deepseek/deepseek-v4-pro"


def test_llm_save_fails_when_fetch_fails(hub_env, fake_redis, monkeypatch):
    from app import llm_catalog

    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)

    def boom(*args, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(llm_catalog, "list_models", boom)
    response = client.post(
        "/ui/llm",
        data={
            "csrf_token": _csrf(client.get("/ui/llm").text),
            "name": "default",
            "provider": "openai",
            "api_key": "sk-openai",
            "model": "gpt-4.1",
        },
    )
    assert response.status_code == 400


def test_llm_blank_key_keeps_existing_secret(hub_env, fake_redis, monkeypatch):
    from app import llm_catalog

    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    monkeypatch.setattr(llm_catalog, "list_models", lambda *args, **kwargs: ["gpt-4.1"])
    first = client.post(
        "/ui/llm",
        data={
            "csrf_token": _csrf(client.get("/ui/llm").text),
            "name": "default",
            "provider": "openai",
            "api_key": "sk-original",
            "model": "gpt-4.1",
        },
        follow_redirects=False,
    )
    assert first.status_code in {302, 303}
    settings = load_settings()
    before = Database(settings).get_llm_profile("default")["api_key_enc"]
    second = client.post(
        "/ui/llm",
        data={
            "csrf_token": _csrf(client.get("/ui/llm").text),
            "name": "default",
            "provider": "openai",
            "api_key": "",
            "model": "gpt-4.1",
        },
        follow_redirects=False,
    )
    assert second.status_code in {302, 303}
    after = Database(settings).get_llm_profile("default")["api_key_enc"]
    assert after == before
    assert SecretBox(settings.token_enc_key).decrypt(after) == "sk-original"


def test_llm_ollama_save_without_key(hub_env, fake_redis, monkeypatch):
    from app import llm_catalog

    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    monkeypatch.setattr(llm_catalog, "list_models", lambda *args, **kwargs: ["llama3:latest"])
    saved = client.post(
        "/ui/llm",
        data={
            "csrf_token": _csrf(client.get("/ui/llm").text),
            "name": "local",
            "provider": "ollama",
            "api_key": "",
            "api_base": "",
            "model": "llama3:latest",
        },
        follow_redirects=False,
    )
    assert saved.status_code in {302, 303}
    profile = Database(load_settings()).get_llm_profile("local")
    assert profile["provider"] == "ollama"
    assert profile["model"] == "ollama/llama3:latest"


def test_supervisor_starts_worker(monkeypatch):
    from app import supervisor

    started = {}

    class FakeProc:
        def __init__(self):
            self.terminated = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

    def fake_popen(args, **kwargs):
        started["args"] = args
        started["proc"] = FakeProc()
        return started["proc"]

    monkeypatch.setattr(supervisor.subprocess, "Popen", fake_popen)
    proc = supervisor.start_worker()
    assert started["args"][-2:] == ["-m", "app.queue_worker"]
    supervisor.stop_worker(proc)
    assert started["proc"].terminated is True
