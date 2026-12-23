"""Upsert one summary comment, optional inline findings, approve, and merge."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from app.pr_agent_runner import ReviewOutcome
from app.sanitizer import sanitize_text
from app.settings import MERGE_METHODS, SUMMARY_MARKER, HubSettings, load_settings

LOGGER = logging.getLogger("ai_review_agent")


@dataclass
class PublishResult:
    approved: bool
    merged: bool
    merge_error: str | None
    summary: str


def _comment_body(comment: Any) -> str:
    if isinstance(comment, dict):
        return str(comment.get("body") or comment.get("note") or "")
    return str(getattr(comment, "body", "") or "")


def find_summary_comment(git_provider) -> Any | None:
    comments = git_provider.get_issue_comments()
    for comment in comments:
        if SUMMARY_MARKER in _comment_body(comment):
            return comment
    return None


def should_inline(finding: dict[str, Any]) -> bool:
    text = f"{finding.get('header', '')} {finding.get('body', '')}".lower()
    return not any(skip in text for skip in ("style", "format", "lint", "whitespace"))


def render_summary(
    *,
    risk_level: str,
    review_markdown: str,
    impact_markdown: str,
    tests: list[str],
    clean: bool,
    approved: bool,
    merged: bool,
    head_sha: str,
    note: str = "",
) -> str:
    status = "No blocking issues found." if clean else "Findings were posted on this change."
    lines = [
        SUMMARY_MARKER,
        "## AI Review Agent",
        f"**Risk Level:** {risk_level}",
        f"**Reviewed SHA:** `{head_sha}`",
        status,
        "",
        review_markdown.strip() or "_Review produced no markdown._",
        "",
        impact_markdown.strip(),
    ]
    if tests:
        lines.append("## Tests to re-run")
        lines.extend(f"- `{item}`" for item in tests)
    if approved:
        lines.append(f"Approved commit `{head_sha}`.")
    if merged:
        lines.append(f"Merged commit `{head_sha}`.")
    if note:
        lines.append(note)
    return sanitize_text("\n".join(lines))


def upsert_summary(git_provider, body: str) -> None:
    existing = find_summary_comment(git_provider)
    if existing is not None and hasattr(git_provider, "edit_comment"):
        git_provider.edit_comment(existing, body)
        return
    git_provider.publish_comment(body)


def _finding_body(finding: dict[str, Any]) -> str:
    body = finding.get("header") or "Review finding"
    if finding.get("body"):
        body = f"**{body}**\n\n{finding['body']}"
    return sanitize_text(body)


def _gitlab_diff_file(git_provider, path: str):
    files = git_provider.get_diff_files() if hasattr(git_provider, "get_diff_files") else []
    for item in files or []:
        filename = getattr(item, "filename", None) or (item.get("filename") if isinstance(item, dict) else None)
        if filename == path:
            return item
    return None


def publish_inline_findings(git_provider, findings: list[dict[str, Any]], provider_name: str = "github") -> None:
    pending = [finding for finding in findings if should_inline(finding)]
    if not pending:
        return
    if provider_name == "gitlab" and hasattr(git_provider, "send_inline_comment"):
        if hasattr(git_provider, "get_diff_files"):
            git_provider.get_diff_files()
        for finding in pending:
            start = int(finding.get("start_line") or 1)
            path = finding["path"]
            target = _gitlab_diff_file(git_provider, path)
            found = target is not None
            try:
                git_provider.send_inline_comment(
                    _finding_body(finding),
                    "addition",
                    found,
                    path,
                    str(start),
                    start,
                    target,
                    start,
                )
            except Exception as exc:
                LOGGER.warning("GitLab inline comment failed for %s:%s: %s", path, start, exc)
        return
    comments = []
    for finding in pending:
        start = int(finding.get("start_line") or 1)
        body = _finding_body(finding)
        path = finding["path"]
        if hasattr(git_provider, "create_inline_comment"):
            try:
                comments.append(git_provider.create_inline_comment(body, path, str(start)))
                continue
            except Exception as exc:
                LOGGER.warning("create_inline_comment failed for %s:%s: %s", path, start, exc)
        comments.append({"body": body, "path": path, "line": start, "side": "RIGHT"})
    if comments and hasattr(git_provider, "publish_inline_comments"):
        git_provider.publish_inline_comments(comments)


def review_is_clean(outcome: ReviewOutcome, impact_risk: str) -> bool:
    if not outcome.ok or outcome.degraded or outcome.incremental:
        return False
    if outcome.findings or outcome.unreviewed_files or outcome.failed_chunks:
        return False
    if impact_risk == "HIGH":
        return False
    risk = (outcome.model_risk_level or "").strip().lower()
    if risk in {"high", "critical"}:
        return False
    return True


def _github_mergeable(provider) -> tuple[bool, str]:
    pr = getattr(provider, "pr", None)
    if pr is None:
        return False, "missing pull request handle"
    if getattr(pr, "draft", False):
        return False, "pull request is draft"
    mergeable = getattr(pr, "mergeable", None)
    if mergeable is False:
        return False, "pull request is not mergeable"
    if getattr(pr, "merged", False):
        return False, "already merged"
    return True, ""


def _gitlab_mergeable(provider) -> tuple[bool, str]:
    mr = getattr(provider, "mr", None)
    if mr is None:
        return False, "missing merge request handle"
    if getattr(mr, "draft", False) or getattr(mr, "work_in_progress", False):
        return False, "merge request is draft"
    status = str(getattr(mr, "merge_status", "") or getattr(mr, "detailed_merge_status", "")).lower()
    if status in {"cannot_be_merged", "conflict"}:
        return False, "merge request has conflicts"
    return True, ""


def wait_for_ci(provider, sha: str, settings: HubSettings) -> str | None:
    deadline = time.time() + max(settings.auto_merge_ci_wait_seconds, 0)
    from app.settings import DEFAULT_CI_POLL_SECONDS

    while True:
        status = provider.get_head_ci_status(sha)
        if status == "passed":
            return "passed"
        if status in {"failed", "none"}:
            return status
        if status is None:
            return None
        if time.time() >= deadline:
            return "pending"
        time.sleep(DEFAULT_CI_POLL_SECONDS)


def merge_pinned(provider, provider_name: str, sha: str, method: str) -> None:
    if method not in MERGE_METHODS:
        method = "merge"
    if provider_name == "github":
        pr = provider.pr
        result = pr.merge(sha=sha, merge_method=method)
        merged = getattr(result, "merged", True)
        if merged is False:
            raise RuntimeError(getattr(result, "message", "GitHub merge failed"))
        return
    mr = provider.mr
    mr.merge(sha=sha, squash=(method == "squash"))
    from app.settings import DEFAULT_MERGE_POLL_SECONDS, DEFAULT_MERGE_TIMEOUT_SECONDS

    deadline = time.time() + DEFAULT_MERGE_TIMEOUT_SECONDS
    while time.time() < deadline:
        mr = provider.mr
        if hasattr(mr, "refresh"):
            try:
                mr = provider.gl.projects.get(provider.id_project).mergerequests.get(mr.iid)
                provider.mr = mr
            except Exception as exc:
                LOGGER.warning("Failed to refresh GitLab merge request while polling: %s", exc)
        state = str(getattr(mr, "state", "")).lower()
        merged_at = getattr(mr, "merged_at", None)
        if state == "merged" or merged_at:
            return
        time.sleep(DEFAULT_MERGE_POLL_SECONDS)
    raise RuntimeError("GitLab merge did not complete before timeout")


def publish_review(
    *,
    git_provider,
    provider_name: str,
    outcome: ReviewOutcome,
    impact_markdown: str,
    impact_risk: str,
    tests: list[str],
    head_sha: str,
    connection_auto_approve: bool | None,
    connection_auto_merge: bool | None,
    connection_merge_method: str | None,
    settings: HubSettings | None = None,
) -> PublishResult:
    settings = settings or load_settings()
    current_sha = git_provider.get_pr_head_sha()
    if current_sha and current_sha != head_sha:
        try:
            git_provider.revoke_auto_approval("Reviewed SHA is no longer the head")
        except Exception as exc:
            LOGGER.warning("Failed to revoke approval after stale SHA: %s", exc)
        return PublishResult(False, False, "stale sha", "")

    clean = review_is_clean(outcome, impact_risk)
    auto_approve = settings.auto_approve_clean_review if connection_auto_approve is None else connection_auto_approve
    auto_merge = settings.auto_merge_clean_review if connection_auto_merge is None else connection_auto_merge
    method = connection_merge_method or settings.auto_merge_method

    approved = False
    merged = False
    merge_error = None
    note = ""

    if not clean:
        if provider_name == "gitlab" and hasattr(git_provider, "get_diff_files"):
            git_provider.get_diff_files()
        publish_inline_findings(git_provider, outcome.findings, provider_name=provider_name)
        try:
            git_provider.revoke_auto_approval("Review found blocking issues")
        except Exception as exc:
            LOGGER.warning("Failed to revoke approval after findings: %s", exc)
    summary = render_summary(
        risk_level=impact_risk,
        review_markdown=outcome.markdown,
        impact_markdown=impact_markdown,
        tests=tests,
        clean=clean,
        approved=False,
        merged=False,
        head_sha=head_sha,
    )
    upsert_summary(git_provider, summary)

    if clean and auto_approve:
        if provider_name == "gitlab" and hasattr(git_provider, "get_diff_files"):
            git_provider.get_diff_files()
        approved = bool(git_provider.auto_approve(body=f"Approved by AI Review Agent for `{head_sha}`."))
        if not approved:
            note = "Clean review, but approval did not succeed."
    elif not clean:
        note = "Review reported findings; merge was not approved."

    if clean and approved and auto_merge:
        latest = git_provider.get_pr_head_sha()
        if latest and latest != head_sha:
            merge_error = "head SHA changed before merge"
        else:
            mergeable, reason = (
                _github_mergeable(git_provider) if provider_name == "github" else _gitlab_mergeable(git_provider)
            )
            if not mergeable:
                merge_error = reason
            elif settings.require_ci_for_auto_merge:
                ci = wait_for_ci(git_provider, head_sha, settings)
                if ci != "passed":
                    merge_error = f"CI status is {ci or 'unavailable'}"
            if merge_error is None:
                try:
                    merge_pinned(git_provider, provider_name, head_sha, method)
                    merged = True
                except Exception as exc:
                    merge_error = str(exc)
        if merge_error:
            note = f"Approval kept; auto-merge skipped: {merge_error}"

    summary = render_summary(
        risk_level=impact_risk,
        review_markdown=outcome.markdown,
        impact_markdown=impact_markdown,
        tests=tests,
        clean=clean,
        approved=approved,
        merged=merged,
        head_sha=head_sha,
        note=note,
    )
    upsert_summary(git_provider, summary)
    return PublishResult(approved=approved, merged=merged, merge_error=merge_error, summary=summary)
