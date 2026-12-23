from __future__ import annotations

from app.db import Database
from app.settings import load_settings
from tests.test_hub import _client


def _csrf(html: str) -> str:
    marker = 'name="csrf_token" value="'
    start = html.index(marker) + len(marker)
    return html[start:html.index('"', start)]


def _setup(client):
    page = client.get("/setup")
    token = _csrf(page.text)
    return client.post(
        "/setup",
        data={
            "username": "admin",
            "password": "correct-horse-battery",
            "password_confirm": "correct-horse-battery",
            "csrf_token": token,
        },
        follow_redirects=False,
    )


def test_setup_creates_user_then_locks(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    first = client.get("/setup")
    assert first.status_code == 200
    assert "Create the admin account" in first.text
    created = _setup(client)
    assert created.status_code in {302, 303}
    locked = client.get("/setup", follow_redirects=False)
    assert locked.status_code in {302, 303}
    assert locked.headers["location"].endswith("/ui")
    client.post("/logout", data={"csrf_token": _csrf(client.get("/ui").text)})
    locked_anon = client.get("/setup", follow_redirects=False)
    assert locked_anon.status_code in {302, 303}
    assert locked_anon.headers["location"].endswith("/login")


def test_login_required_for_admin_ui(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    client.post("/logout", data={"csrf_token": _csrf(client.get("/ui").text)})
    denied = client.get("/ui", follow_redirects=False)
    assert denied.status_code in {302, 303}
    assert "/login" in denied.headers["location"]
    login_page = client.get("/login")
    bad = client.post(
        "/login",
        data={"username": "admin", "password": "wrong-password-value", "csrf_token": _csrf(login_page.text)},
    )
    assert bad.status_code == 401
    login_page = client.get("/login")
    ok = client.post(
        "/login",
        data={
            "username": "admin",
            "password": "correct-horse-battery",
            "csrf_token": _csrf(login_page.text),
        },
        follow_redirects=False,
    )
    assert ok.status_code in {302, 303}
    home = client.get("/ui")
    assert home.status_code == 200
    assert "Connections" in home.text
    settings = client.get("/ui/settings")
    assert 'class="check"' in settings.text
    assert "Approve when the review is clean" in settings.text


def test_csrf_rejects_ui_post_without_token(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    response = client.post("/ui/connections", data={"provider": "github", "repo_key": "acme/app"})
    assert response.status_code == 403


def test_settings_overlay_overrides_env(hub_env):
    from app.settings import effective_settings

    db = Database(load_settings())
    db.set_hub_setting("AUTO_APPROVE_CLEAN_REVIEW", "false")
    settings = effective_settings(db)
    assert settings.auto_approve_clean_review is False


def test_admin_lists_connections_with_bearer(hub_env, fake_redis, monkeypatch):
    from tests.test_hub import _register

    client = _client(hub_env, fake_redis, monkeypatch)
    connection_id = _register(client)
    listed = client.get("/admin/connections", headers={"Authorization": "Bearer admin-secret"})
    assert listed.status_code == 200
    ids = [item["id"] for item in listed.json()["items"]]
    assert connection_id in ids
    assert "git_token" not in listed.json()["items"][0]


def test_ui_screens_render_after_login(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    for path, needle in (
        ("/ui/connections", "Connections"),
        ("/ui/webhooks", "Webhooks"),
        ("/ui/llm", "LLM"),
        ("/ui/jobs", "Jobs"),
        ("/ui/settings", "Settings"),
        ("/ui/password", "Password"),
    ):
        page = client.get(path)
        assert page.status_code == 200, path
        assert needle in page.text
