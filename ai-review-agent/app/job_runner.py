"""Execute one review job: clone, impact, embed PR-Agent, publish, clean up."""

from __future__ import annotations

import copy
import logging
from pathlib import Path

from app.db import Database
from app.git_sync import cleanup_path, clone_for_job, write_sanitized_diff
from app.guards import contained_path, require_git_sha, require_job_id, require_url_for_connection
from app.idempotency import IdempotencyStore, idempotency_key
from app.impact_graph import assemble_impact
from app.pr_agent_runner import run_review_sync
from app.publisher import publish_review
from app.queue import redis_client
from app.sanitizer import sanitize_text
from app.security import SecretBox
from app.settings import HubSettings, effective_settings, load_settings

LOGGER = logging.getLogger("ai_review_agent")
REPO_ROOT = Path(__file__).resolve().parents[2]


def contained_job_dir(settings: HubSettings, job_id: str) -> Path:
    return contained_path(settings.data_dir / "jobs", require_job_id(job_id))


def _job_dir(settings: HubSettings, job_id: str) -> Path:
    path = contained_job_dir(settings, job_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_payload_shas(connection, payload: dict, settings: HubSettings, db: Database, git_token: str) -> dict:
    import copy as copy_mod

    from pr_agent.config_loader import global_settings, safe_request_cycle_context
    from pr_agent.git_providers import get_git_provider_with_context

    from app.pr_agent_runner import apply_app_credentials

    with safe_request_cycle_context({"settings": copy_mod.deepcopy(global_settings)}):
        apply_app_credentials(
            settings, db, connection.llm_profile, git_token, connection.provider, base_url=connection.base_url
        )
        provider = get_git_provider_with_context(payload["pr_url"])
        head = provider.get_pr_head_sha() or payload.get("head_sha") or ""
        base = payload.get("base_sha") or head
    if not head:
        raise RuntimeError("Unable to resolve pull request head SHA")
    return {**payload, "head_sha": head, "base_sha": base}


def process_review_job(payload: dict) -> None:
    boot = load_settings()
    db = Database(boot)
    settings = effective_settings(db)
    store = IdempotencyStore(redis_client(settings))
    job_id = require_job_id(payload["job_id"])
    key = idempotency_key(payload["provider"], payload["repo_key"], int(payload["mr_iid"]), payload["head_sha"])
    job_dir = _job_dir(settings, job_id)
    clone_dir = job_dir / "repo"
    jobs_root = settings.data_dir / "jobs"
    try:
        job = db.get_job(job_id)
        if job and job["status"] == "cancelled":
            store.set_status(key, "cancelled")
            return
        db.set_job_status(job_id, "running")
        db.append_job_log(job_id, "Bắt đầu xử lý công việc")
        store.set_status(key, "running", {"job_id": job_id})
        connection = db.get_connection(payload["connection_id"])
        if connection is None or not connection.enabled:
            raise RuntimeError("Connection missing or disabled")
        require_url_for_connection(payload["pr_url"], connection.base_url)
        if payload.get("head_sha"):
            payload["head_sha"] = require_git_sha(payload["head_sha"])
        if payload.get("base_sha"):
            payload["base_sha"] = require_git_sha(payload["base_sha"])
        box = SecretBox(settings.token_enc_key)
        git_token = box.decrypt(connection.git_token_enc)
        if not payload.get("head_sha"):
            payload = _resolve_payload_shas(connection, payload, settings, db, git_token)
            key = idempotency_key(payload["provider"], payload["repo_key"], int(payload["mr_iid"]), payload["head_sha"])
            if store.should_skip(key) and (store.get(key) or {}).get("job_id") not in {None, job_id}:
                db.set_job_status(job_id, "cancelled")
                return
            store.claim(key, "running", {"job_id": job_id})
            db.upsert_job(
                job_id,
                payload["connection_id"],
                payload["provider"],
                payload["repo_key"],
                int(payload["mr_iid"]),
                payload["head_sha"],
                "running",
                int(payload.get("attempts") or 0),
            )
        clone_for_job(
            clone_dir,
            provider=connection.provider,
            base_url=connection.base_url,
            repo_key=connection.repo_key,
            token=git_token,
            head_sha=payload["head_sha"],
            base_sha=payload.get("base_sha") or payload["head_sha"],
            cache_dir=settings.cache_dir,
        )
        write_sanitized_diff(clone_dir, payload.get("base_sha") or payload["head_sha"], payload["head_sha"],
                             job_dir / "safe.patch")
        impact = assemble_impact(
            repo_dir=clone_dir,
            job_dir=job_dir,
            repo_root=REPO_ROOT,
            repo_key=connection.repo_key,
            base_sha=payload.get("base_sha") or payload["head_sha"],
            head_sha=payload["head_sha"],
            pr_number=int(payload["mr_iid"]),
            max_callers=connection.max_impact_callers,
            settings=settings,
        )
        (job_dir / "impact_context.md").write_text(sanitize_text(impact.markdown), encoding="utf-8")
        job = db.get_job(job_id)
        if job and job["status"] == "cancelled":
            store.set_status(key, "cancelled")
            return
        triggers = connection.triggers
        extra = [name for name in ("describe", "improve") if name in triggers]
        outcome = run_review_sync(
            pr_url=payload["pr_url"],
            provider=connection.provider,
            git_token=git_token,
            llm_profile=connection.llm_profile,
            impact_markdown=impact.markdown,
            job_dir=job_dir,
            extra_commands=extra,
            settings=settings,
            db=db,
            base_url=connection.base_url,
        )
        from pr_agent.config_loader import global_settings, safe_request_cycle_context
        from pr_agent.git_providers import get_git_provider_with_context
        from pr_agent.git_providers.utils import apply_repo_settings

        with safe_request_cycle_context({"settings": copy.deepcopy(global_settings)}):
            from app.pr_agent_runner import apply_app_credentials

            apply_app_credentials(
                settings, db, connection.llm_profile, git_token, connection.provider, base_url=connection.base_url
            )
            apply_repo_settings(payload["pr_url"])
            apply_app_credentials(
                settings, db, connection.llm_profile, git_token, connection.provider, base_url=connection.base_url
            )
            provider = get_git_provider_with_context(payload["pr_url"])
            if connection.provider == "gitlab" and hasattr(provider, "get_diff_files"):
                provider.get_diff_files()
            current = provider.get_pr_head_sha()
            if current and current != payload["head_sha"]:
                db.set_job_status(job_id, "cancelled")
                store.set_status(key, "cancelled")
                try:
                    provider.revoke_auto_approval("Head SHA changed during review")
                except Exception:
                    LOGGER.warning("Failed to revoke approval after SHA change", exc_info=True)
                return
            if not outcome.ok:
                try:
                    provider.revoke_auto_approval("Review failed")
                except Exception:
                    LOGGER.warning("Failed to revoke approval after review failure", exc_info=True)
                raise RuntimeError("PR-Agent review failed")
            publish_review(
                git_provider=provider,
                provider_name=connection.provider,
                outcome=outcome,
                impact_markdown=impact.markdown,
                impact_risk=impact.risk_level,
                tests=impact.tests,
                head_sha=payload["head_sha"],
                connection_auto_approve=connection.auto_approve,
                connection_auto_merge=connection.auto_merge,
                connection_merge_method=connection.merge_method,
                settings=settings,
            )
        db.set_job_status(job_id, "done")
        db.append_job_log(job_id, "Hoàn tất review")
        store.set_status(key, "done", {"job_id": job_id})
        db.bump_metric(connection.llm_profile, True)
    except Exception:
        LOGGER.exception("Review job %s failed", job_id)
        db.append_job_log(job_id, "Công việc thất bại", level="error")
        attempts = int(payload.get("attempts") or 0) + 1
        if attempts < settings.job_retry_limit:
            payload = {**payload, "attempts": attempts}
            db.upsert_job(
                job_id,
                payload["connection_id"],
                payload["provider"],
                payload["repo_key"],
                int(payload["mr_iid"]),
                payload["head_sha"],
                "queued",
                attempts,
            )
            store.set_status(key, "failed", {"job_id": job_id})
            from app.queue import enqueue_job

            enqueue_job(payload, settings)
        else:
            db.set_job_status(job_id, "failed")
            store.set_status(key, "failed", {"job_id": job_id})
            connection = db.get_connection(payload["connection_id"])
            if connection:
                db.bump_metric(connection.llm_profile, False)
        raise
    finally:
        cleanup_path(clone_dir, jobs_root)
        for name in ("impact_context.md", "safe.patch", "pr.diff", "review.json", "graph.json", "analysis.json"):
            path = job_dir / name
            if path.exists():
                path.unlink()
        tree = job_dir / "tree-sitter"
        cleanup_path(tree, jobs_root)
        cleanup_path(job_dir, jobs_root)
        git_token = None  # drop decrypted token from locals
        del git_token
        db.prune_job_logs(settings.job_log_retention_days)
