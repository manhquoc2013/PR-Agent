from __future__ import annotations

from app.db import Database
from app.security import SecretBox
from app.settings import load_settings
from tests.test_auth import _csrf, _setup
from tests.test_hub import _client
from tests.test_manual_review import _connection
from tests.test_users import _login


def test_admin_setup_opens_on_llm_step(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    page = client.get("/ui/setup")
    assert page.status_code == 200
    assert "Setup" in page.text
    assert "LLM profile" in page.text


def test_operator_cannot_open_setup(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    users = client.get("/ui/users")
    created = client.post(
        "/ui/users",
        data={"username": "operator-setup", "role": "operator", "csrf_token": _csrf(users.text)},
        follow_redirects=True,
    )
    from tests.test_users import _extract_generated_password

    password = _extract_generated_password(created.text)
    client.post("/logout", data={"csrf_token": _csrf(client.get("/ui").text)})
    _login(client, "operator-setup", password)
    denied = client.get("/ui/setup")
    assert denied.status_code == 403


def test_setup_skips_completed_llm_and_connection(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    db = Database(load_settings())
    box = SecretBox(load_settings().token_enc_key)
    db.upsert_llm_profile(
        "default", box.encrypt("sk-test"), "https://api.deepseek.com", "deepseek/demo", provider="deepseek"
    )
    db.upsert_connection(_connection())
    page = client.get("/ui/setup")
    assert page.status_code == 200
    assert "Webhook URLs" in page.text
    assert 'action="/ui/setup/webhook"' in page.text


def test_keep_defaults_saves_effective_settings(hub_env, fake_redis, monkeypatch):
    from app.settings import effective_settings

    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    db = Database(load_settings())
    box = SecretBox(load_settings().token_enc_key)
    db.upsert_llm_profile(
        "default", box.encrypt("sk-test"), "https://api.deepseek.com", "deepseek/demo", provider="deepseek"
    )
    db.upsert_connection(_connection())
    db.set_hub_setting("SETUP_WEBHOOK_ACK", "true")
    before = effective_settings(db)
    page = client.get("/ui/setup")
    saved = client.post(
        "/ui/setup/settings",
        data={"keep_defaults": "1", "csrf_token": _csrf(page.text)},
        follow_redirects=False,
    )
    assert saved.status_code in {302, 303}
    after = effective_settings(Database(load_settings()))
    assert after.auto_approve_clean_review == before.auto_approve_clean_review
    assert after.max_impact_callers == before.max_impact_callers
    assert after.pr_agent_model == before.pr_agent_model


def test_setup_post_requires_csrf(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    response = client.post("/ui/setup/webhook", data={})
    assert response.status_code == 403
