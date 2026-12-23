from __future__ import annotations

from app.db import Database
from app.settings import load_settings
from tests.test_auth import _csrf, _setup
from tests.test_hub import _client


def _login(client, username: str, password: str):
    page = client.get("/login")
    return client.post(
        "/login",
        data={"username": username, "password": password, "csrf_token": _csrf(page.text)},
        follow_redirects=False,
    )


def _extract_generated_password(html: str) -> str:
    marker = 'data-generated-password="'
    start = html.index(marker) + len(marker)
    return html[start:html.index('"', start)]


def test_first_user_is_admin_with_all_permissions(hub_env, fake_redis, monkeypatch):
    from app.permissions import ALL_PERMISSIONS, effective_permissions

    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    user = Database(load_settings()).get_user_by_username("admin")
    assert user["role"] == "admin"
    assert int(user["enabled"]) == 1
    assert effective_permissions(user) == ALL_PERMISSIONS
    page = client.get("/ui/users")
    assert page.status_code == 200
    assert "Tài khoản" in page.text


def test_viewer_cannot_open_connections_operator_can_review(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    users = client.get("/ui/users")
    created = client.post(
        "/ui/users",
        data={"username": "viewer1", "role": "viewer", "csrf_token": _csrf(users.text)},
        follow_redirects=True,
    )
    viewer_password = _extract_generated_password(created.text)
    client.post("/logout", data={"csrf_token": _csrf(client.get("/ui").text)})
    assert _login(client, "viewer1", viewer_password).status_code in {302, 303}
    jobs = client.get("/ui/jobs")
    assert jobs.status_code == 200
    assert "Review thủ công" not in jobs.text
    denied = client.get("/ui/connections")
    assert denied.status_code == 403
    client.post("/logout", data={"csrf_token": _csrf(client.get("/ui/jobs").text)})

    _login(client, "admin", "correct-horse-battery")
    users = client.get("/ui/users")
    created_op = client.post(
        "/ui/users",
        data={"username": "operator1", "role": "operator", "csrf_token": _csrf(users.text)},
        follow_redirects=True,
    )
    operator_password = _extract_generated_password(created_op.text)
    client.post("/logout", data={"csrf_token": _csrf(client.get("/ui").text)})
    _login(client, "operator1", operator_password)
    jobs = client.get("/ui/jobs")
    assert jobs.status_code == 200
    assert "Review thủ công" in jobs.text
    assert client.get("/ui/llm").status_code == 403


def test_permission_override_lets_viewer_run_review(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    users = client.get("/ui/users")
    created = client.post(
        "/ui/users",
        data={"username": "viewer2", "role": "viewer", "csrf_token": _csrf(users.text)},
        follow_redirects=True,
    )
    password = _extract_generated_password(created.text)
    user = Database(load_settings()).get_user_by_username("viewer2")
    edit = client.get(f"/ui/users/{user['id']}")
    saved = client.post(
        f"/ui/users/{user['id']}",
        data={
            "role": "viewer",
            "permissions": ["view_jobs", "run_review"],
            "csrf_token": _csrf(edit.text),
        },
        follow_redirects=False,
    )
    assert saved.status_code in {302, 303}
    client.post("/logout", data={"csrf_token": _csrf(client.get("/ui").text)})
    _login(client, "viewer2", password)
    jobs = client.get("/ui/jobs")
    assert "Review thủ công" in jobs.text


def test_lock_blocks_login_and_last_admin_cannot_be_locked(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    users = client.get("/ui/users")
    created = client.post(
        "/ui/users",
        data={"username": "viewer3", "role": "viewer", "csrf_token": _csrf(users.text)},
        follow_redirects=True,
    )
    password = _extract_generated_password(created.text)
    user = Database(load_settings()).get_user_by_username("viewer3")
    locked = client.post(
        f"/ui/users/{user['id']}/lock",
        data={"csrf_token": _csrf(client.get("/ui/users").text)},
        follow_redirects=False,
    )
    assert locked.status_code in {302, 303}
    client.post("/logout", data={"csrf_token": _csrf(client.get("/ui").text)})
    denied = _login(client, "viewer3", password)
    assert denied.status_code == 401
    assert "khóa" in denied.text.lower() or "khoá" in denied.text.lower()

    _login(client, "admin", "correct-horse-battery")
    admin = Database(load_settings()).get_user_by_username("admin")
    blocked = client.post(
        f"/ui/users/{admin['id']}/lock",
        data={"csrf_token": _csrf(client.get("/ui/users").text)},
        follow_redirects=False,
    )
    assert blocked.status_code == 400
    assert int(Database(load_settings()).get_user(admin["id"])["enabled"]) == 1


def test_users_post_requires_csrf(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    response = client.post("/ui/users", data={"username": "x", "role": "viewer"})
    assert response.status_code == 403
