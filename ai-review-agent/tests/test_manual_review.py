from __future__ import annotations

import pytest

from app.db import Connection, Database
from app.security import SecretBox
from app.settings import load_settings
from tests.test_auth import _csrf, _setup
from tests.test_hub import _client

HEAD_SHA = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
BASE_SHA = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


def _connection(
    *,
    connection_id: str = "conn-1",
    provider: str = "gitlab",
    repo_key: str = "group/app",
    base_url: str = "https://git.etc.vn",
    enabled: bool = True,
) -> Connection:
    box = SecretBox(load_settings().token_enc_key)
    return Connection(
        id=connection_id,
        provider=provider,
        repo_key=repo_key,
        base_url=base_url,
        webhook_secret_enc=box.encrypt("hook-secret"),
        webhook_secret_hash=None,
        git_token_enc=box.encrypt("glpat-example-token-value-0001"),
        llm_profile="default",
        triggers=["open", "push"],
        max_impact_callers=15,
        enabled=enabled,
        auto_approve=None,
        auto_merge=None,
        merge_method=None,
    )


def test_parse_github_and_gitlab_urls():
    from app.manual_review import parse_review_url

    github = parse_review_url("https://github.com/Acme/App/pull/9/files?diff=split#note")
    assert github.provider == "github"
    assert github.repo_key == "Acme/App"
    assert github.mr_iid == 9
    assert github.host == "github.com"

    nested = parse_review_url("https://git.etc.vn/group/sub/app/-/merge_requests/12")
    assert nested.provider == "gitlab"
    assert nested.repo_key == "group/sub/app"
    assert nested.mr_iid == 12
    assert nested.host == "git.etc.vn"

    legacy = parse_review_url("https://git.etc.vn/group/app/merge_requests/3/")
    assert legacy.repo_key == "group/app"
    assert legacy.mr_iid == 3


def test_parse_rejects_api_ssh_and_overlong_urls():
    from app.manual_review import ManualReviewError, parse_review_url

    with pytest.raises(ManualReviewError):
        parse_review_url("git@git.etc.vn:group/app.git")
    with pytest.raises(ManualReviewError):
        parse_review_url("https://git.etc.vn/api/v4/projects/group%2Fapp/merge_requests/1")
    with pytest.raises(ManualReviewError):
        parse_review_url("https://github.com/acme/app/issues/9")
    with pytest.raises(ManualReviewError):
        parse_review_url("https://git.etc.vn/" + ("a" * 3000) + "/-/merge_requests/1")


def test_match_requires_exactly_one_enabled_connection(hub_env):
    from app.manual_review import ManualReviewError, match_connection, parse_review_url

    db = Database(load_settings())
    parsed = parse_review_url("https://git.etc.vn/group/app/-/merge_requests/12")
    db.upsert_connection(_connection())
    matched = match_connection(db, parsed)
    assert matched.id == "conn-1"

    db.upsert_connection(_connection(connection_id="conn-2"))
    with pytest.raises(ManualReviewError, match="More than one connection"):
        match_connection(db, parsed)

    db.upsert_connection(_connection(connection_id="conn-2", enabled=False))
    assert match_connection(db, parsed).id == "conn-1"

    missing = parse_review_url("https://git.etc.vn/other/app/-/merge_requests/12")
    with pytest.raises(ManualReviewError, match="No enabled connection"):
        match_connection(db, missing)


def test_github_repo_match_is_case_insensitive(hub_env):
    from app.manual_review import match_connection, parse_review_url

    db = Database(load_settings())
    db.upsert_connection(
        _connection(provider="github", repo_key="acme/app", base_url="https://github.com")
    )
    parsed = parse_review_url("https://github.com/Acme/App/pull/4")
    assert match_connection(db, parsed).repo_key == "acme/app"


def test_fetch_gitlab_open_merge_request(monkeypatch, hub_env):
    from app import manual_review

    captured = {}

    def fake_get(url, headers=None, timeout=None, follow_redirects=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["timeout"] = timeout
        captured["follow_redirects"] = follow_redirects
        return _FakeResponse(
            {
                "state": "opened",
                "sha": HEAD_SHA,
                "diff_refs": {"head_sha": HEAD_SHA, "base_sha": BASE_SHA},
                "web_url": "https://git.etc.vn/group/app/-/merge_requests/12",
            }
        )

    monkeypatch.setattr(manual_review.httpx, "get", fake_get)
    parsed = manual_review.parse_review_url("https://git.etc.vn/group/app/-/merge_requests/12")
    snapshot = manual_review.fetch_open_review(parsed, _connection(), "glpat-example-token-value-0001")
    assert snapshot.head_sha == HEAD_SHA
    assert snapshot.base_sha == BASE_SHA
    assert captured["url"] == "https://git.etc.vn/api/v4/projects/group%2Fapp/merge_requests/12"
    assert captured["headers"]["PRIVATE-TOKEN"] == "glpat-example-token-value-0001"
    assert "glpat-example-token-value-0001" not in captured["url"]
    assert captured["follow_redirects"] is False


def test_fetch_rejects_closed_gitlab_and_merged_github(monkeypatch, hub_env):
    from app import manual_review

    def closed_gitlab(url, headers=None, timeout=None, follow_redirects=None):
        return _FakeResponse({"state": "merged", "sha": HEAD_SHA, "diff_refs": {"head_sha": HEAD_SHA}})

    monkeypatch.setattr(manual_review.httpx, "get", closed_gitlab)
    parsed = manual_review.parse_review_url("https://git.etc.vn/group/app/-/merge_requests/12")
    with pytest.raises(manual_review.ManualReviewError, match="Only open"):
        manual_review.fetch_open_review(parsed, _connection(), "token")

    def merged_github(url, headers=None, timeout=None, follow_redirects=None):
        return _FakeResponse(
            {"state": "closed", "merged": True, "head": {"sha": HEAD_SHA}, "base": {"sha": BASE_SHA}}
        )

    monkeypatch.setattr(manual_review.httpx, "get", merged_github)
    github = manual_review.parse_review_url("https://github.com/acme/app/pull/4")
    connection = _connection(provider="github", repo_key="acme/app", base_url="https://github.com")
    with pytest.raises(manual_review.ManualReviewError, match="Only open"):
        manual_review.fetch_open_review(github, connection, "token")


def test_enqueue_force_reruns_done_sha_and_rejects_running(hub_env, fake_redis, monkeypatch):
    from app import manual_review, queue
    from app.idempotency import IdempotencyStore, idempotency_key

    monkeypatch.setattr(queue, "redis_client", lambda settings=None: fake_redis)
    monkeypatch.setattr(manual_review, "redis_client", lambda settings=None: fake_redis)
    queued: list[dict] = []

    def fake_enqueue(payload, settings=None):
        queued.append(payload)
        return payload["job_id"]

    monkeypatch.setattr(manual_review, "enqueue_job", fake_enqueue)

    def fake_get(url, headers=None, timeout=None, follow_redirects=None):
        return _FakeResponse(
            {
                "state": "opened",
                "sha": HEAD_SHA,
                "diff_refs": {"head_sha": HEAD_SHA, "base_sha": BASE_SHA},
                "web_url": "https://git.etc.vn/group/app/-/merge_requests/12",
            }
        )

    monkeypatch.setattr(manual_review.httpx, "get", fake_get)
    db = Database(load_settings())
    db.upsert_connection(_connection())
    first = manual_review.submit_review_url("https://git.etc.vn/group/app/-/merge_requests/12", db)
    assert first["status"] == "accepted"
    job_id = first["job_id"]
    db.set_job_status(job_id, "done")
    store = IdempotencyStore(fake_redis)
    store.set_status(idempotency_key("gitlab", "group/app", 12, HEAD_SHA), "done", {"job_id": job_id})

    second = manual_review.submit_review_url("https://git.etc.vn/group/app/-/merge_requests/12", db)
    assert second["job_id"] == job_id
    assert len(queued) == 2
    job = db.get_job(job_id)
    assert job["status"] == "queued"
    assert int(job["attempts"]) == 1
    assert store.get(idempotency_key("gitlab", "group/app", 12, HEAD_SHA))["status"] == "queued"

    db.set_job_status(job_id, "running")
    store.set_status(idempotency_key("gitlab", "group/app", 12, HEAD_SHA), "running", {"job_id": job_id})
    with pytest.raises(manual_review.ManualReviewError, match="queued or running"):
        manual_review.submit_review_url("https://git.etc.vn/group/app/-/merge_requests/12", db)


def test_admin_reviews_requires_token_and_accepts_url(hub_env, fake_redis, monkeypatch):
    from app import main, manual_review

    client = _client(hub_env, fake_redis, monkeypatch)
    monkeypatch.setattr(manual_review, "redis_client", lambda settings=None: fake_redis)
    monkeypatch.setattr(main, "submit_review_url", lambda url, db: {"status": "accepted", "job_id": "job-1"})
    denied = client.post("/admin/reviews", json={"url": "https://git.etc.vn/group/app/-/merge_requests/12"})
    assert denied.status_code == 401
    accepted = client.post(
        "/admin/reviews",
        headers={"Authorization": "Bearer admin-secret"},
        json={"url": "https://git.etc.vn/group/app/-/merge_requests/12"},
    )
    assert accepted.status_code == 202
    assert accepted.json()["job_id"] == "job-1"


def test_ui_manual_review_redirects_to_job(hub_env, fake_redis, monkeypatch):
    from app import ui

    client = _client(hub_env, fake_redis, monkeypatch)
    _setup(client)
    page = client.get("/ui/jobs")
    assert page.status_code == 200
    assert 'name="url"' in page.text
    bounced = client.get("/ui/manual-review", follow_redirects=False)
    assert bounced.status_code in {302, 303}
    assert bounced.headers["location"].endswith("/ui/jobs")
    monkeypatch.setattr(ui, "submit_review_url", lambda url, db: {"status": "accepted", "job_id": "job-ui"})
    denied = client.post(
        "/ui/manual-review",
        data={"url": "https://git.etc.vn/group/app/-/merge_requests/12"},
        follow_redirects=False,
    )
    assert denied.status_code == 403
    submitted = client.post(
        "/ui/manual-review",
        data={"url": "https://git.etc.vn/group/app/-/merge_requests/12", "csrf_token": _csrf(page.text)},
        follow_redirects=False,
    )
    assert submitted.status_code in {302, 303}
    assert submitted.headers["location"].endswith("/ui/jobs/job-ui")
