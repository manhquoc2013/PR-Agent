"""Extract review jobs from GitHub and GitLab webhook payloads after signature verification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ReviewEvent:
    provider: str
    repo_key: str
    mr_iid: int
    head_sha: str
    base_sha: str
    pr_url: str
    action: str
    trigger: str


def _github_repo_key(payload: dict[str, Any]) -> str:
    repo = payload.get("repository") or {}
    return str(repo.get("full_name") or "")


def _as_mr_iid(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid merge request identity") from exc


def parse_github_event(payload: dict[str, Any], event_name: str) -> ReviewEvent | None:
    if event_name == "pull_request":
        action = str(payload.get("action") or "")
        if action not in {"opened", "reopened", "synchronize"}:
            return None
        pr = payload.get("pull_request") or {}
        trigger = "open" if action in {"opened", "reopened"} else "push"
        return ReviewEvent(
            provider="github",
            repo_key=_github_repo_key(payload),
            mr_iid=_as_mr_iid(pr.get("number")),
            head_sha=str((pr.get("head") or {}).get("sha") or ""),
            base_sha=str((pr.get("base") or {}).get("sha") or ""),
            pr_url=str(pr.get("html_url") or ""),
            action=action,
            trigger=trigger,
        )
    if event_name == "issue_comment" and payload.get("action") == "created":
        comment = str((payload.get("comment") or {}).get("body") or "")
        if not comment.strip().lower().startswith("/ai-review"):
            return None
        issue = payload.get("issue") or {}
        if "pull_request" not in issue:
            return None
        repo = payload.get("repository") or {}
        number = _as_mr_iid(issue.get("number"))
        html = str(repo.get("html_url") or "").rstrip("/")
        return ReviewEvent(
            provider="github",
            repo_key=_github_repo_key(payload),
            mr_iid=number,
            head_sha="",
            base_sha="",
            pr_url=f"{html}/pull/{number}" if html else "",
            action="comment",
            trigger="note_cmd:/ai-review",
        )
    return None


def parse_gitlab_event(payload: dict[str, Any], event_name: str) -> ReviewEvent | None:
    kind = str(payload.get("object_kind") or event_name or "")
    project = payload.get("project") or {}
    repo_key = str(project.get("path_with_namespace") or "")
    if kind in {"merge_request", "Merge Request Hook"}:
        attrs = payload.get("object_attributes") or {}
        action = str(attrs.get("action") or "")
        if action not in {"open", "reopen", "update"}:
            return None
        last_commit = attrs.get("last_commit") or {}
        trigger = "open" if action in {"open", "reopen"} else "push"
        if action == "update" and not attrs.get("oldrev"):
            # Metadata-only updates without a new SHA are ignored unless a SHA is present.
            if not last_commit.get("id"):
                return None
        return ReviewEvent(
            provider="gitlab",
            repo_key=repo_key,
            mr_iid=_as_mr_iid(attrs.get("iid")),
            head_sha=str(last_commit.get("id") or attrs.get("last_commit_id") or ""),
            base_sha=str((attrs.get("diff_refs") or {}).get("base_sha") or ""),
            pr_url=str(attrs.get("url") or ""),
            action=action,
            trigger=trigger,
        )
    if kind in {"note", "Note Hook"}:
        attrs = payload.get("object_attributes") or {}
        note = str(attrs.get("note") or "")
        if not note.strip().lower().startswith("/ai-review"):
            return None
        mr = payload.get("merge_request") or {}
        last_commit = mr.get("last_commit") or {}
        return ReviewEvent(
            provider="gitlab",
            repo_key=repo_key,
            mr_iid=_as_mr_iid(mr.get("iid")),
            head_sha=str(last_commit.get("id") or ""),
            base_sha="",
            pr_url=str(mr.get("url") or ""),
            action="note",
            trigger="note_cmd:/ai-review",
        )
    return None


def trigger_allowed(triggers: list[str], event: ReviewEvent) -> bool:
    if not triggers:
        return True
    if event.trigger in triggers:
        return True
    return event.trigger.startswith("note_cmd:") and any(item.startswith("note_cmd:") for item in triggers)
