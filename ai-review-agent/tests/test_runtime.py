from __future__ import annotations

from pathlib import Path

from app.idempotency import IdempotencyStore, idempotency_key
from app.impact_graph import classify_risk
from app.pr_agent_runner import ReviewOutcome, apply_app_credentials
from app.publisher import publish_inline_findings, review_is_clean
from app.settings import load_settings


def test_relative_sqlite_url_resolves_under_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DATABASE_URL", "sqlite:///data/agent.db")
    monkeypatch.setenv("TOKEN_ENC_KEY", "x")
    settings = load_settings()
    assert settings.sqlite_path == Path(settings.data_dir) / "agent.db"


def test_absolute_sqlite_url_stays_absolute(monkeypatch, tmp_path):
    db_path = tmp_path / "abs" / "agent.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TOKEN_ENC_KEY", "x")
    settings = load_settings()
    assert settings.sqlite_path == Path(db_path.as_posix()) or settings.sqlite_path == db_path


def test_sqlite_uses_wal_and_timeout(hub_env):
    from app.db import Database

    db = Database(load_settings())
    with db.connect() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    assert str(mode).lower() == "wal"
    assert int(timeout) >= 30000


def test_clean_review_ignores_computed_merge_verdict():
    outcome = ReviewOutcome(
        ok=True,
        markdown="ok",
        findings=[],
        merge_recommendation="needs_review",
        model_risk_level=None,
    )
    assert review_is_clean(outcome, "LOW") is True
    high = ReviewOutcome(ok=True, markdown="ok", findings=[], model_risk_level="high")
    assert review_is_clean(high, "LOW") is False


def test_public_api_with_one_caller_is_not_high():
    assert classify_risk(
        max_callers=1,
        kodus_risk=None,
        public_api_changed=True,
        depth2_public=False,
        test_gaps=False,
        changed_file_count=1,
        caller_threshold=15,
    ) != "HIGH"


def test_github_inline_uses_provider_comment_shape():
    captured = {}

    class Provider:
        def create_inline_comment(self, body, relevant_file, relevant_line_in_file, absolute_position=None):
            return {"body": body, "path": relevant_file, "line": int(relevant_line_in_file), "side": "RIGHT"}

        def publish_inline_comments(self, comments):
            captured["comments"] = comments

    publish_inline_findings(
        Provider(),
        [{"path": "a.py", "header": "bug", "body": "npe", "start_line": 3, "end_line": 3}],
        provider_name="github",
    )
    assert captured["comments"][0]["path"] == "a.py"
    assert captured["comments"][0]["line"] == 3


def test_gitlab_inline_calls_send_inline_comment():
    calls = []

    class FilePatch:
        filename = "a.py"
        old_filename = "a.py"

    class Provider:
        def get_diff_files(self):
            calls.append("diff")
            return [FilePatch()]

        def send_inline_comment(self, body, edit_type, found, relevant_file, relevant_line_in_file,
                                source_line_no, target_file, target_line_no, original_suggestion=None):
            calls.append((relevant_file, target_line_no, found))
            return True

        def publish_inline_comments(self, comments):
            raise AssertionError("GitLab publish_inline_comments is a no-op")

    publish_inline_findings(
        Provider(),
        [{"path": "a.py", "header": "bug", "body": "npe", "start_line": 4, "end_line": 4}],
        provider_name="gitlab",
    )
    assert "diff" in calls
    assert ("a.py", 4, True) in calls


def test_apply_credentials_maps_self_hosted_base_url(hub_env, monkeypatch):
    from app.db import Database

    seen = {}

    class Dyn:
        def set(self, key, value):
            seen[key] = value

    monkeypatch.setattr("pr_agent.config_loader.get_settings", lambda: Dyn())
    settings = load_settings()
    db = Database(settings)
    apply_app_credentials(
        settings,
        db,
        "missing",
        "token",
        "gitlab",
        base_url="https://gitlab.example.com",
    )
    assert seen["GITLAB.URL"] == "https://gitlab.example.com"
    apply_app_credentials(
        settings,
        db,
        "missing",
        "token",
        "github",
        base_url="https://github.example.com",
    )
    assert seen["GITHUB.BASE_URL"] == "https://github.example.com/api/v3"


def test_job_id_includes_connection(hub_env, fake_redis, monkeypatch):
    import json

    from tests.test_hub import _client, _register, _sign

    client = _client(hub_env, fake_redis, monkeypatch)
    connection_id = _register(client)
    payload = {
        "action": "opened",
        "repository": {"full_name": "acme/app"},
        "pull_request": {
            "number": 7,
            "html_url": "https://github.com/acme/app/pull/7",
            "head": {"sha": "abc123def456"},
            "base": {"sha": "def456"},
        },
    }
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
    assert response.status_code == 202
    assert connection_id in response.json()["job_id"]


def test_idempotency_claim_is_exclusive(fake_redis):
    store = IdempotencyStore(fake_redis)
    key = idempotency_key("github", "acme/app", 1, "sha")
    assert store.claim(key, "queued") is True
    assert store.claim(key, "queued") is False


def test_comment_webhook_does_not_fill_sha_inline(hub_env, fake_redis, monkeypatch):
    import json

    from tests.test_hub import _client, _sign

    client = _client(hub_env, fake_redis, monkeypatch)
    created = client.post(
        "/admin/connections",
        headers={"Authorization": "Bearer admin-secret"},
        json={
            "provider": "github",
            "repo_key": "acme/app",
            "base_url": "https://github.com",
            "webhook_secret": "hook-secret",
            "git_token": "ghp_exampletokenvalue0000000000000001",
            "llm_profile": "default",
            "triggers": ["open", "push", "note_cmd:/ai-review"],
        },
    )
    assert created.status_code == 200
    connection_id = created.json()["id"]
    payload = {
        "action": "created",
        "comment": {"body": "/ai-review please"},
        "issue": {"number": 3, "pull_request": {}},
        "repository": {"full_name": "acme/app", "html_url": "https://github.com/acme/app"},
    }
    body = json.dumps(payload).encode("utf-8")
    response = client.post(
        f"/webhooks/github/{connection_id}",
        content=body,
        headers={
            "x-hub-signature-256": _sign("hook-secret", body),
            "x-github-event": "issue_comment",
            "content-type": "application/json",
        },
    )
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    from app.db import Database

    job = Database(load_settings()).get_job(job_id)
    assert job is not None
    assert job["head_sha"] == ""


def test_webhook_rejects_oversized_body(hub_env, fake_redis, monkeypatch):
    from tests.test_hub import _client, _register, _sign

    client = _client(hub_env, fake_redis, monkeypatch)
    connection_id = _register(client)
    body = b"x" * (2 * 1024 * 1024 + 10)
    response = client.post(
        f"/webhooks/github/{connection_id}",
        content=body,
        headers={"x-hub-signature-256": _sign("hook-secret", body), "x-github-event": "pull_request"},
    )
    assert response.status_code == 413


def test_clone_fetches_needed_shas_without_full_history(tmp_path, monkeypatch):
    from app import git_sync

    calls = []

    def fake_git(args, cwd=None):
        calls.append(args)
        if args[:1] == ["clone"] or (args and args[0] == "clone"):
            dest = Path(args[-1])
            dest.mkdir(parents=True, exist_ok=True)
        return ""

    monkeypatch.setattr(git_sync, "run_git", fake_git)
    dest = tmp_path / "repo"
    git_sync.clone_for_job(
        dest,
        provider="github",
        base_url="https://github.com",
        repo_key="acme/app",
        token="t",
        head_sha="aaa",
        base_sha="bbb",
        cache_dir=tmp_path / "cache",
    )
    joined = [" ".join(item) for item in calls]
    assert any("--filter=blob:none" in item or "--depth" in item for item in joined)


def test_retry_uses_new_queue_id():
    from app.queue import queue_job_id

    assert queue_job_id("job-1", 0) == "job-1"
    assert queue_job_id("job-1", 2) == "job-1-a2"


def test_health_reports_dependencies(hub_env, fake_redis, monkeypatch):
    from tests.test_hub import _client

    client = _client(hub_env, fake_redis, monkeypatch)
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["sqlite"] == "ok"
    assert body["redis"] == "ok"
