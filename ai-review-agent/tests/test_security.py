from __future__ import annotations

import json
from pathlib import Path

from tests.test_hub import _client, _register, _sign

HEAD_SHA = "abc1234def5678"
BASE_SHA = "def4567abc1234"


def _pr_payload(**overrides):
    payload = {
        "action": "opened",
        "repository": {"full_name": "acme/app"},
        "pull_request": {
            "number": 7,
            "html_url": "https://github.com/acme/app/pull/7",
            "head": {"sha": HEAD_SHA},
            "base": {"sha": BASE_SHA},
        },
    }
    payload.update(overrides)
    return payload


def test_is_git_sha_rejects_path_and_short_values():
    from app.guards import is_git_sha

    assert is_git_sha(HEAD_SHA) is True
    assert is_git_sha("abc123") is False
    assert is_git_sha("../../../xxxx") is False
    assert is_git_sha("--upload-pack=echo") is False


def test_webhook_rejects_traversal_sha(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    connection_id = _register(client)
    payload = _pr_payload()
    payload["pull_request"]["head"]["sha"] = "../../../xxxx"
    body = json.dumps(payload).encode("utf-8")
    response = client.post(
        f"/webhooks/github/{connection_id}",
        content=body,
        headers={
            "x-hub-signature-256": _sign("hook-secret", body),
            "x-github-event": "pull_request",
            "content-type": "application/json",
        },
    )
    assert response.status_code == 400
    jobs_root = Path(hub_env["tmp_path"]) / "data" / "jobs"
    assert not jobs_root.exists() or not any(jobs_root.rglob("*"))


def test_job_dir_stays_under_jobs_root(hub_env):
    from app.job_runner import contained_job_dir
    from app.settings import load_settings

    settings = load_settings()
    path = contained_job_dir(settings, "conn-7-abc1234def56")
    root = (settings.data_dir / "jobs").resolve()
    assert path.resolve().is_relative_to(root)
    assert path.resolve() != root


def test_webhook_rejects_foreign_pr_url_host(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    connection_id = _register(client)
    payload = _pr_payload()
    payload["pull_request"]["html_url"] = "https://evil.example/acme/app/pull/7"
    body = json.dumps(payload).encode("utf-8")
    response = client.post(
        f"/webhooks/github/{connection_id}",
        content=body,
        headers={
            "x-hub-signature-256": _sign("hook-secret", body),
            "x-github-event": "pull_request",
            "content-type": "application/json",
        },
    )
    assert response.status_code == 403


def test_admin_rejects_metadata_base_url(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    response = client.post(
        "/admin/connections",
        headers={"Authorization": "Bearer admin-secret"},
        json={
            "provider": "github",
            "repo_key": "acme/app",
            "base_url": "http://169.254.169.254/",
            "webhook_secret": "hook-secret",
            "git_token": "ghp_exampletokenvalue0000000000000001",
        },
    )
    assert response.status_code == 400


def test_clone_url_has_no_token_userinfo():
    from app.git_sync import _clone_url

    url = _clone_url("https://github.com", "acme/app", "github")
    assert "@" not in url
    assert "ghp_" not in url
    assert url.endswith("/acme/app.git")


def test_docs_disabled_by_default(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_health_hides_dependency_detail(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    body = client.get("/health").json()
    assert body == {"status": "ok"}


def test_github_non_ascii_signature_is_forbidden():
    from fastapi import HTTPException

    from app.security import verify_github_signature

    try:
        verify_github_signature(b"{}", "hook-secret", "sha256=\u00e9")
    except HTTPException as exc:
        assert exc.status_code == 403
        return
    raise AssertionError("non-ASCII signature must be rejected")


def test_unknown_webhook_connection_is_forbidden(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    response = client.post(
        "/webhooks/github/missing-connection",
        content=b"{}",
        headers={"x-hub-signature-256": "sha256=00", "x-github-event": "pull_request"},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Webhook rejected"


def test_https_login_sets_secure_cookie(hub_env, fake_redis, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main
    from tests.test_auth import _csrf, _setup

    monkeypatch.setattr(main, "redis_client", lambda settings=None: fake_redis)
    monkeypatch.setattr(main, "enqueue_job", lambda payload, settings=None: payload["job_id"])
    http_client = _client(hub_env, fake_redis, monkeypatch)
    _setup(http_client)
    http_client.post("/logout", data={"csrf_token": _csrf(http_client.get("/ui").text)})

    https_client = TestClient(main.app, base_url="https://testserver")
    login_page = https_client.get("/login")
    response = https_client.post(
        "/login",
        data={
            "username": "admin",
            "password": "correct-horse-battery",
            "csrf_token": _csrf(login_page.text),
        },
        follow_redirects=False,
    )
    cookie = " ".join(response.headers.get_list("set-cookie"))
    assert "hub_session=" in cookie
    assert "Secure" in cookie
    assert response.headers.get("strict-transport-security")


def test_http_login_cookie_is_not_secure(hub_env, fake_redis, monkeypatch):
    from tests.test_auth import _csrf, _setup

    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    client.post("/logout", data={"csrf_token": _csrf(client.get("/ui").text)})
    login_page = client.get("/login")
    response = client.post(
        "/login",
        data={
            "username": "admin",
            "password": "correct-horse-battery",
            "csrf_token": _csrf(login_page.text),
        },
        follow_redirects=False,
    )
    cookie = " ".join(response.headers.get_list("set-cookie"))
    assert "hub_session=" in cookie
    assert "Secure" not in cookie
