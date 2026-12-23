"""Parse MR/PR URLs, match a connection, and force-enqueue a review job."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.db import Connection, Database
from app.guards import GuardError, canonical_host, require_git_sha, require_http_url, require_repo_key
from app.idempotency import IdempotencyStore, idempotency_key
from app.pr_agent_runner import github_api_base
from app.queue import enqueue_job, redis_client
from app.security import SecretBox
from app.settings import load_settings

MAX_REVIEW_URL_LENGTH = 2048
MR_LOOKUP_TIMEOUT_SECONDS = 15
JOB_SHA_PREFIX_LENGTH = 12
MAX_MR_IID_DIGITS = 10
ACTIVE_JOB_STATUSES = frozenset({"queued", "running"})
GITHUB_API_ACCEPT = "application/vnd.github+json"


class ManualReviewError(ValueError):
    """Raised when a manual review URL cannot be accepted."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class ParsedReviewUrl:
    provider: str
    repo_key: str
    mr_iid: int
    host: str
    url: str


@dataclass(frozen=True)
class ReviewSnapshot:
    head_sha: str
    base_sha: str
    pr_url: str


def parse_review_url(raw_url: str) -> ParsedReviewUrl:
    raw = (raw_url or "").strip()
    if not raw or len(raw) > MAX_REVIEW_URL_LENGTH:
        raise ManualReviewError("The MR/PR URL is invalid.")
    try:
        checked = require_http_url(raw, resolve_dns=False)
    except GuardError as exc:
        raise ManualReviewError("The MR/PR URL is invalid.") from exc
    parsed = urlsplit(checked)
    host = canonical_host(checked)
    parts = [segment for segment in parsed.path.split("/") if segment]
    github = _parse_github_parts(parts)
    gitlab = _parse_gitlab_parts(parts)
    if github and gitlab:
        raise ManualReviewError("The MR/PR URL is invalid.")
    chosen = github or gitlab
    if chosen is None:
        raise ManualReviewError("Use a GitHub /pull/N or GitLab /merge_requests/N web URL.")
    provider, repo_key, mr_iid = chosen
    try:
        repo_key = require_repo_key(repo_key)
    except GuardError as exc:
        raise ManualReviewError("The MR/PR URL is invalid.") from exc
    canonical = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")
    return ParsedReviewUrl(provider=provider, repo_key=repo_key, mr_iid=mr_iid, host=host, url=canonical)


def _parse_iid(value: str) -> int | None:
    if not value.isdigit() or len(value) > MAX_MR_IID_DIGITS:
        return None
    number = int(value)
    return number if number > 0 else None


def _parse_github_parts(parts: list[str]) -> tuple[str, str, int] | None:
    try:
        index = parts.index("pull")
    except ValueError:
        return None
    if index != 2 or index + 1 >= len(parts):
        return None
    iid = _parse_iid(parts[index + 1])
    if iid is None:
        return None
    return "github", f"{parts[0]}/{parts[1]}", iid


def _parse_gitlab_parts(parts: list[str]) -> tuple[str, str, int] | None:
    try:
        index = parts.index("merge_requests")
    except ValueError:
        return None
    repo_end = index - 1 if index > 0 and parts[index - 1] == "-" else index
    if repo_end < 2 or index + 1 >= len(parts):
        return None
    iid = _parse_iid(parts[index + 1])
    if iid is None:
        return None
    return "gitlab", "/".join(parts[:repo_end]), iid


def match_connection(db: Database, parsed: ParsedReviewUrl) -> Connection:
    matches: list[Connection] = []
    for connection in db.list_connections():
        if not connection.enabled or connection.provider != parsed.provider:
            continue
        if canonical_host(connection.base_url) != parsed.host:
            continue
        if parsed.provider == "github":
            if connection.repo_key.casefold() != parsed.repo_key.casefold():
                continue
        elif connection.repo_key != parsed.repo_key:
            continue
        matches.append(connection)
    if not matches:
        raise ManualReviewError("No enabled connection matches this URL host and repository.", status_code=404)
    if len(matches) > 1:
        raise ManualReviewError("More than one connection matches this URL. Keep exactly one enabled.", status_code=409)
    return matches[0]


def fetch_open_review(parsed: ParsedReviewUrl, connection: Connection, git_token: str) -> ReviewSnapshot:
    if parsed.provider == "gitlab":
        return _fetch_gitlab(parsed, connection, git_token)
    return _fetch_github(parsed, connection, git_token)


def _lookup_json(url: str, headers: dict[str, str]) -> dict[str, Any]:
    try:
        checked = require_http_url(url)
        response = httpx.get(
            checked,
            headers=headers,
            timeout=MR_LOOKUP_TIMEOUT_SECONDS,
            follow_redirects=False,
        )
        response.raise_for_status()
        payload = response.json()
    except (GuardError, httpx.HTTPError, ValueError) as exc:
        raise ManualReviewError("Could not load the MR/PR from the Git provider.", status_code=502) from exc
    if not isinstance(payload, dict):
        raise ManualReviewError("Could not load the MR/PR from the Git provider.", status_code=502)
    return payload


def _fetch_gitlab(parsed: ParsedReviewUrl, connection: Connection, git_token: str) -> ReviewSnapshot:
    project = quote(parsed.repo_key, safe="")
    url = f"{connection.base_url.rstrip('/')}/api/v4/projects/{project}/merge_requests/{parsed.mr_iid}"
    payload = _lookup_json(url, {"PRIVATE-TOKEN": git_token})
    if str(payload.get("state") or "") != "opened":
        raise ManualReviewError("Only open merge requests and pull requests can be reviewed.", status_code=409)
    diff_refs = payload.get("diff_refs") if isinstance(payload.get("diff_refs"), dict) else {}
    head = str(diff_refs.get("head_sha") or payload.get("sha") or "")
    base = str(diff_refs.get("base_sha") or head)
    pr_url = str(payload.get("web_url") or parsed.url)
    return _checked_snapshot(head, base, pr_url, connection.base_url)


def _fetch_github(parsed: ParsedReviewUrl, connection: Connection, git_token: str) -> ReviewSnapshot:
    owner, repo = parsed.repo_key.split("/", 1)
    api_root = github_api_base(connection.base_url)
    url = f"{api_root}/repos/{owner}/{repo}/pulls/{parsed.mr_iid}"
    payload = _lookup_json(
        url,
        {"Authorization": f"Bearer {git_token}", "Accept": GITHUB_API_ACCEPT},
    )
    merged = bool(payload.get("merged"))
    if str(payload.get("state") or "") != "open" or merged:
        raise ManualReviewError("Only open merge requests and pull requests can be reviewed.", status_code=409)
    head_obj = payload.get("head") if isinstance(payload.get("head"), dict) else {}
    base_obj = payload.get("base") if isinstance(payload.get("base"), dict) else {}
    head = str(head_obj.get("sha") or "")
    base = str(base_obj.get("sha") or head)
    pr_url = str(payload.get("html_url") or parsed.url)
    return _checked_snapshot(head, base, pr_url, connection.base_url)


def _checked_snapshot(head: str, base: str, pr_url: str, base_url: str) -> ReviewSnapshot:
    try:
        head_sha = require_git_sha(head)
        base_sha = require_git_sha(base) if base else head_sha
        require_http_url(pr_url)
        if canonical_host(pr_url) != canonical_host(base_url):
            raise GuardError("URL host does not match the connection")
    except GuardError as exc:
        raise ManualReviewError("Could not read a valid MR/PR SHA or URL.", status_code=502) from exc
    return ReviewSnapshot(head_sha=head_sha, base_sha=base_sha, pr_url=pr_url)


def submit_review_url(raw_url: str, db: Database) -> dict[str, str]:
    settings = load_settings()
    parsed = parse_review_url(raw_url)
    connection = match_connection(db, parsed)
    token = SecretBox(settings.token_enc_key).decrypt(connection.git_token_enc)
    snapshot = fetch_open_review(parsed, connection, token)
    job_id = f"{connection.id}-{parsed.mr_iid}-{snapshot.head_sha[:JOB_SHA_PREFIX_LENGTH]}"
    key = idempotency_key(parsed.provider, connection.repo_key, parsed.mr_iid, snapshot.head_sha)
    store = IdempotencyStore(redis_client(settings))
    current = store.get(key) or {}
    existing = db.get_job(job_id)
    if current.get("status") in ACTIVE_JOB_STATUSES or (existing and existing["status"] in ACTIVE_JOB_STATUSES):
        raise ManualReviewError("A review for this SHA is already queued or running.", status_code=409)
    if db.find_active_job(parsed.provider, connection.repo_key, parsed.mr_iid, snapshot.head_sha):
        raise ManualReviewError("A review for this SHA is already queued or running.", status_code=409)
    attempts = int(existing["attempts"]) + 1 if existing else 0
    db.upsert_job(
        job_id,
        connection.id,
        parsed.provider,
        connection.repo_key,
        parsed.mr_iid,
        snapshot.head_sha,
        "queued",
        attempts,
    )
    db.append_job_log(job_id, f"Manual review {connection.repo_key}#{parsed.mr_iid}")
    store.set_status(key, "queued", {"job_id": job_id})
    enqueue_job(
        {
            "job_id": job_id,
            "connection_id": connection.id,
            "provider": parsed.provider,
            "repo_key": connection.repo_key,
            "mr_iid": parsed.mr_iid,
            "head_sha": snapshot.head_sha,
            "base_sha": snapshot.base_sha,
            "pr_url": snapshot.pr_url,
            "attempts": attempts,
        },
        settings,
    )
    return {"status": "accepted", "job_id": job_id}
