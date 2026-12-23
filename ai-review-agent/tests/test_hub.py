from __future__ import annotations

import hashlib
import hmac
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.db import Connection, Database
from app.idempotency import IdempotencyStore, idempotency_key
from app.impact_graph import CallerHit, ImpactSymbol, classify_risk, prune_callers, render_impact
from app.pr_agent_runner import ReviewOutcome, apply_app_credentials, configure_review_settings
from app.publisher import SUMMARY_MARKER, publish_review, review_is_clean, upsert_summary
from app.sanitizer import sanitize_text
from app.security import SecretBox, hash_secret
from app.settings import load_settings


def _sign(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), msg=body, digestmod=hashlib.sha256).hexdigest()
    return "sha256=" + digest


def _client(hub_env, fake_redis, monkeypatch):
    from app import main, queue

    monkeypatch.setattr(queue, "redis_client", lambda settings=None: fake_redis)
    monkeypatch.setattr(main, "redis_client", lambda settings=None: fake_redis)
    monkeypatch.setattr(main, "enqueue_job", lambda payload, settings=None: payload["job_id"])
    monkeypatch.setattr(main, "cancel_rq_job", lambda job_id, settings=None: None)
    return TestClient(main.app)


def _register(client: TestClient, secret: str = "hook-secret", provider: str = "github") -> str:
    response = client.post(
        "/admin/connections",
        headers={"Authorization": "Bearer admin-secret"},
        json={
            "provider": provider,
            "repo_key": "acme/app",
            "base_url": "https://github.com",
            "webhook_secret": secret,
            "git_token": "ghp_exampletokenvalue0000000000000001",
            "llm_profile": "default",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_admin_requires_token(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    payload = {
        "provider": "github",
        "repo_key": "acme/app",
        "base_url": "https://github.com",
        "webhook_secret": "x",
        "git_token": "y",
    }
    assert client.post("/admin/connections", json=payload).status_code == 401
    assert client.post(
        "/admin/connections",
        headers={"Authorization": "Bearer wrong"},
        json=payload,
    ).status_code == 401


def test_github_hmac_and_verify_before_parse(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    connection_id = _register(client)
    bad = client.post(
        f"/webhooks/github/{connection_id}",
        content=b"{not-json",
        headers={"x-hub-signature-256": "sha256=00", "x-github-event": "pull_request"},
    )
    assert bad.status_code == 403

    payload = {
        "action": "opened",
        "repository": {"full_name": "acme/app"},
        "pull_request": {
            "number": 7,
            "html_url": "https://github.com/acme/app/pull/7",
            "head": {"sha": "abc1234def5678"},
            "base": {"sha": "def4567abc1234"},
        },
    }
    body = json.dumps(payload).encode("utf-8")
    ok = client.post(
        f"/webhooks/github/{connection_id}",
        content=body,
        headers={
            "x-hub-signature-256": _sign("hook-secret", body),
            "x-github-event": "pull_request",
            "content-type": "application/json",
        },
    )
    assert ok.status_code == 202
    duplicate = client.post(
        f"/webhooks/github/{connection_id}",
        content=body,
        headers={
            "x-hub-signature-256": _sign("hook-secret", body),
            "x-github-event": "pull_request",
            "content-type": "application/json",
        },
    )
    assert duplicate.json()["status"] == "duplicate"


def test_hash_only_secret_cannot_verify_github(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    settings = load_settings()
    db = Database(settings)
    db.upsert_connection(
        Connection(
            id="hash-only",
            provider="github",
            repo_key="acme/app",
            base_url="https://github.com",
            webhook_secret_enc=hash_secret("hook-secret"),
            webhook_secret_hash=hash_secret("hook-secret"),
            git_token_enc=SecretBox(settings.token_enc_key).encrypt("token"),
            llm_profile="default",
            triggers=["open", "push"],
            max_impact_callers=15,
            enabled=True,
            auto_approve=None,
            auto_merge=None,
            merge_method=None,
        )
    )
    body = b"{}"
    response = client.post(
        "/webhooks/github/hash-only",
        content=body,
        headers={"x-hub-signature-256": _sign("hook-secret", body), "x-github-event": "pull_request"},
    )
    assert response.status_code >= 400


def test_repo_key_mismatch_is_forbidden(hub_env, fake_redis, monkeypatch):
    client = _client(hub_env, fake_redis, monkeypatch)
    connection_id = _register(client)
    payload = {
        "action": "opened",
        "repository": {"full_name": "other/repo"},
        "pull_request": {
            "number": 1,
            "html_url": "https://github.com/other/repo/pull/1",
            "head": {"sha": "abc1234def5678"},
            "base": {"sha": "def4567abc1234"},
        },
    }
    body = json.dumps(payload).encode("utf-8")
    response = client.post(
        f"/webhooks/github/{connection_id}",
        content=body,
        headers={
            "x-hub-signature-256": _sign("hook-secret", body),
            "x-github-event": "pull_request",
        },
    )
    assert response.status_code == 403


def test_failed_status_is_retried(hub_env, fake_redis):
    store = IdempotencyStore(fake_redis)
    key = idempotency_key("github", "acme/app", 1, "sha")
    store.set_status(key, "failed")
    assert store.should_skip(key) is False
    store.set_status(key, "done")
    assert store.should_skip(key) is True
    store.set_status(key, "queued")
    assert store.should_skip(key) is True


def test_assembler_prefers_kodus_then_fills_gaps(hub_env, tmp_path, monkeypatch):
    from app import impact_graph

    repo = tmp_path / "repo"
    repo.mkdir()
    job = tmp_path / "job"
    monkeypatch.setattr(impact_graph, "changed_files", lambda *args, **kwargs: ["a.py", "b.go"])
    monkeypatch.setattr(impact_graph, "git_diff", lambda *args, **kwargs: "+++ b/a.py\n+def foo():\n    return 1\n")
    monkeypatch.setattr(
        impact_graph,
        "run_kodus",
        lambda *args, **kwargs: ("risk LOW\nfoo [a.py:1]\n← bar (a.py:2)\n", None),
    )
    tree_calls = {"count": 0}

    def fake_tree(*args, **kwargs):
        tree_calls["count"] += 1
        return "## Inbound callers\n`b.go` uses foo\n"

    monkeypatch.setattr(impact_graph, "run_tree_sitter", fake_tree)
    monkeypatch.setattr(impact_graph, "ripgrep_callers", lambda *args, **kwargs: [])
    report = impact_graph.assemble_impact(
        repo_dir=repo,
        job_dir=job,
        repo_root=tmp_path,
        repo_key="acme/app",
        base_sha="def4567abc1234",
        head_sha="abc1234def5678",
        pr_number=1,
    )
    assert report.kodus_used is True
    assert tree_calls["count"] == 1
    assert len(report.markdown) <= 9000


def test_prune_and_budget_and_medium_risk():
    callers = [CallerHit(file=f"f{i}.py", symbol="fn", snippet="call") for i in range(16)]
    lines, count = prune_callers(callers, 15)
    assert count == 16
    assert all(line.startswith("- `f") for line in lines)
    markdown = render_impact(
        risk_level="HIGH",
        symbols=[ImpactSymbol(name="fn", file="a.py", callers=callers)],
        tests=["tests/test_a.py"],
        max_chars=9000,
        caller_threshold=15,
    )
    assert len(markdown) <= 9000
    assert classify_risk(
        max_callers=2,
        kodus_risk=None,
        public_api_changed=False,
        depth2_public=False,
        test_gaps=True,
        changed_file_count=1,
        caller_threshold=15,
    ) == "MEDIUM"


def test_sanitizer_masks_key_and_email():
    text = sanitize_text("token ghp_abcdefghijklmnopqrstuvwxyz1234567890 and user@example.com")
    assert "ghp_" not in text
    assert "user@example.com" not in text
    assert "<redacted" in text


def test_publisher_single_marker_and_clean_approve(hub_env):
    comments = []

    class Provider:
        def __init__(self):
            self.pr = SimpleNamespace(draft=False, mergeable=True, merged=False)
            self.merged = None

        def get_issue_comments(self):
            return comments

        def publish_comment(self, body):
            comments.append(SimpleNamespace(body=body))

        def edit_comment(self, comment, body):
            comment.body = body

        def get_pr_head_sha(self):
            return "abc123"

        def auto_approve(self, body=""):
            return True

        def revoke_auto_approval(self, reason):
            return True

        def get_head_ci_status(self, sha=None):
            return "passed"

        def publish_inline_comments(self, items):
            self.inline = items

    provider = Provider()
    outcome = ReviewOutcome(
        ok=True,
        markdown="Looks good",
        findings=[],
        merge_recommendation="no_concerns_found",
        model_risk_level="low",
    )
    assert review_is_clean(outcome, "LOW")
    result = publish_review(
        git_provider=provider,
        provider_name="github",
        outcome=outcome,
        impact_markdown="# Blast Radius",
        impact_risk="LOW",
        tests=[],
        head_sha="abc123",
        connection_auto_approve=True,
        connection_auto_merge=False,
        connection_merge_method="merge",
        settings=load_settings(),
    )
    assert result.approved is True
    assert result.merged is False
    assert len(comments) == 1
    assert SUMMARY_MARKER in comments[0].body
    upsert_summary(provider, comments[0].body + "\nagain")
    assert len(comments) == 1


def test_merge_called_only_when_enabled(hub_env, monkeypatch):
    monkeypatch.setenv("AUTO_MERGE_CLEAN_REVIEW", "true")
    comments = []
    merge_calls = []

    class Provider:
        def __init__(self):
            self.pr = SimpleNamespace(
                draft=False,
                mergeable=True,
                merged=False,
                merge=lambda **kwargs: merge_calls.append(kwargs) or SimpleNamespace(merged=True),
            )

        def get_issue_comments(self):
            return comments

        def publish_comment(self, body):
            comments.append(SimpleNamespace(body=body))

        def edit_comment(self, comment, body):
            comment.body = body

        def get_pr_head_sha(self):
            return "abc123"

        def auto_approve(self, body=""):
            return True

        def revoke_auto_approval(self, reason):
            return True

        def get_head_ci_status(self, sha=None):
            return "passed"

    outcome = ReviewOutcome(
        ok=True,
        markdown="ok",
        findings=[],
        merge_recommendation="no_concerns_found",
        model_risk_level="low",
    )
    result = publish_review(
        git_provider=Provider(),
        provider_name="github",
        outcome=outcome,
        impact_markdown="# Blast",
        impact_risk="LOW",
        tests=[],
        head_sha="abc123",
        connection_auto_approve=True,
        connection_auto_merge=True,
        connection_merge_method="merge",
        settings=load_settings(),
    )
    assert result.merged is True
    assert merge_calls[0]["sha"] == "abc123"
    assert merge_calls[0]["merge_method"] == "merge"


def test_findings_do_not_approve_or_merge(hub_env):
    comments = []
    revoked = []

    class Provider:
        def get_issue_comments(self):
            return comments

        def publish_comment(self, body):
            comments.append(SimpleNamespace(body=body))

        def edit_comment(self, comment, body):
            comment.body = body

        def get_pr_head_sha(self):
            return "abc123"

        def auto_approve(self, body=""):
            raise AssertionError("should not approve")

        def revoke_auto_approval(self, reason):
            revoked.append(reason)
            return True

        def publish_inline_comments(self, items):
            self.inline = items

    outcome = ReviewOutcome(
        ok=True,
        markdown="issue",
        findings=[{
            "path": "a.py",
            "header": "logic bug",
            "body": "npe",
            "start_line": 3,
            "end_line": 3,
            "confidence": 9,
        }],
        merge_recommendation="needs_review",
        model_risk_level="medium",
    )
    result = publish_review(
        git_provider=Provider(),
        provider_name="github",
        outcome=outcome,
        impact_markdown="# Blast",
        impact_risk="LOW",
        tests=[],
        head_sha="abc123",
        connection_auto_approve=True,
        connection_auto_merge=True,
        connection_merge_method="merge",
        settings=load_settings(),
    )
    assert result.approved is False
    assert result.merged is False
    assert revoked


def test_stale_sha_does_not_publish(hub_env):
    comments = []

    class Provider:
        def get_issue_comments(self):
            return comments

        def publish_comment(self, body):
            comments.append(body)

        def get_pr_head_sha(self):
            return "newsha"

        def revoke_auto_approval(self, reason):
            return True

    outcome = ReviewOutcome(ok=True, markdown="ok", findings=[], merge_recommendation="no_concerns_found",
                            model_risk_level="low")
    result = publish_review(
        git_provider=Provider(),
        provider_name="github",
        outcome=outcome,
        impact_markdown="# Blast",
        impact_risk="LOW",
        tests=[],
        head_sha="oldsha",
        connection_auto_approve=True,
        connection_auto_merge=False,
        connection_merge_method="merge",
        settings=load_settings(),
    )
    assert result.merge_error == "stale sha"
    assert comments == []


def test_runner_sets_publish_output_false(hub_env, tmp_path, monkeypatch):
    configure_review_settings(tmp_path / "impact_context.md", "extra")
    from pr_agent.config_loader import get_settings

    settings = get_settings()
    assert settings.config.publish_output is False
    called = {}

    async def fake_handle(pr_url, request):
        called["url"] = pr_url
        called["request"] = request
        return True

    monkeypatch.setattr("pr_agent.git_providers.utils.apply_repo_settings", lambda pr_url: None)
    from app.pr_agent_runner import run_review_sync

    (tmp_path / "job").mkdir()
    outcome = run_review_sync(
        pr_url="https://github.com/acme/app/pull/1",
        provider="github",
        git_token="token",
        llm_profile="missing",
        impact_markdown="# Blast",
        job_dir=tmp_path / "job",
        handle_request=fake_handle,
    )
    assert called["request"] == "review"
    assert outcome.ok is True


def test_missing_llm_key_fails_closed(hub_env, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    settings = load_settings()
    db = Database(settings)
    with pytest.raises(RuntimeError, match="Missing LLM"):
        apply_app_credentials(settings, db, "no-such-profile", "token", "github")


def test_cleanup_finally_removes_job_dir(hub_env, tmp_path):
    from app.git_sync import cleanup_path

    job_dir = tmp_path / "jobs" / "one"
    job_dir.mkdir(parents=True)
    (job_dir / "impact_context.md").write_text("secret", encoding="utf-8")
    cleanup_path(job_dir, tmp_path / "jobs")
    assert not job_dir.exists()
    settings = load_settings()
    db = Database(settings)
    db.upsert_connection(
        Connection(
            id="keep",
            provider="github",
            repo_key="acme/app",
            base_url="https://github.com",
            webhook_secret_enc=SecretBox(settings.token_enc_key).encrypt("s"),
            webhook_secret_hash=None,
            git_token_enc=SecretBox(settings.token_enc_key).encrypt("t"),
            llm_profile="default",
            triggers=["open"],
            max_impact_callers=15,
            enabled=True,
            auto_approve=None,
            auto_merge=None,
            merge_method=None,
        )
    )
    assert db.get_connection("keep") is not None
