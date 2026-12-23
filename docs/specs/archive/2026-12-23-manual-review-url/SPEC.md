# Spec: manual review by MR/PR URL

## Objective

Let a logged-in hub operator paste a GitHub or GitLab merge-request URL (including self-hosted hosts such as `https://git.etc.vn`) and start the same review pipeline webhooks use. REST admin clients can submit the same URL with `ADMIN_TOKEN`. Success: an open MR/PR that matches exactly one enabled connection is queued, the jobs UI opens the new job, and a later paste of the same SHA runs again unless a job for that SHA is already queued or running.

## Decisions (interrogation)

1. UI form on the Jobs page and REST `POST /admin/reviews`.
2. UI requires a logged-in session. REST requires `Authorization: Bearer $ADMIN_TOKEN`.
3. The URL must match exactly one enabled connection on host + repo. Use that connection's stored git token. No ad-hoc tokens.
4. Pipeline matches webhook reviews: comment, inline findings, auto-approve/merge from settings.
5. Manual submit forces a re-review of a completed SHA. Reject when that SHA already has a queued or running job.
6. Accept GitHub and GitLab, including self-hosted bases.
7. Only open MR/PRs. Reject merged or closed.
8. Ambiguous matches (more than one enabled connection) are rejected.
9. After a successful UI submit, redirect to the job detail page.
10. Accept canonical web URLs only: GitHub `/pull/N`, GitLab `/-/merge_requests/N` and `/merge_requests/N`. Strip query and fragment. Reject API and SSH URLs.
11. No new Python packages. No git commit. Do not edit `pr_agent/`.

## Tech Stack

Python ≥ 3.12, FastAPI, SQLite, Redis/RQ, Jinja2, HTMX, httpx, embedded PR-Agent.

## Commands

```
cd ai-review-agent
.\.venv\Scripts\python.exe -m pytest tests -q --tb=short
.\.venv\Scripts\ruff.exe check app tests scripts
.\.venv\Scripts\python.exe -m app.main
```

## Project Structure

```
ai-review-agent/app/manual_review.py   → parse URL, match connection, fetch MR, enqueue
ai-review-agent/app/main.py            → POST /admin/reviews
ai-review-agent/app/ui.py              → POST /ui/jobs/review
ai-review-agent/app/templates/jobs.html
ai-review-agent/tests/test_manual_review.py
```

## Code Style

Match existing hub modules: 120-character lines, double quotes, parameterized SQL. Parse URL paths by splitting segments. Cap URL length before parsing.

## Testing Strategy

Pytest under `ai-review-agent/tests`. Cover GitHub and self-hosted GitLab URL parse, host/repo match, zero and multiple connections, open vs closed, force re-review of a done SHA, reject queued/running, REST auth, UI CSRF and redirect. Mock httpx for provider lookups.

## Boundaries

- Always: `require_http_url` and host match; CSRF on UI POST; git tokens stay in request headers, never in URLs or logs; SSRF guard on the submitted URL.
- Ask first: new packages, editing `pr_agent/`, reviewing repos without a connection.
- Never: follow redirects on provider lookups; commit secrets.

## Functional Requirements

1. `POST /admin/reviews` body `{ "url": "<mr-or-pr-url>" }` returns `202` `{ "status": "accepted", "job_id": "..." }`.
2. `POST /ui/manual-review` with `url` and CSRF redirects to `/ui/jobs/{job_id}` on success. Failures re-render the Jobs page with a Vietnamese error.
3. Parse:
   - GitHub: `/{owner}/{repo}/pull/{number}` with optional extra path after the number.
   - GitLab: `/{group}/…/{project}/-/merge_requests/{iid}` or `/{group}/…/{project}/merge_requests/{iid}`.
4. Match enabled connections where provider agrees, `canonical_host` equals the URL host, and `repo_key` equals the parsed path. GitHub repo compare is case-insensitive. GitLab compare is exact.
5. Lookup:
   - GitLab `GET {base}/api/v4/projects/{urlencoded repo}/merge_requests/{iid}` with `PRIVATE-TOKEN`. Open means `state == "opened"`. Head SHA from `diff_refs.head_sha` or `sha`. Base SHA from `diff_refs.base_sha` when present.
   - GitHub `GET {github_api_base}/repos/{owner}/{repo}/pulls/{number}` with Bearer token. Open means `state == "open"` and `merged` is false. Head/base from `head.sha` / `base.sha`.
6. httpx timeout 15s, `follow_redirects=False`.
7. Job id `{connection_id}-{iid}-{sha[:12]}`. Reuse the row, increment `attempts` when the previous job for that id is done, failed, or cancelled.
8. Force path overwrites the Redis idempotency key to `queued` for that SHA. Webhook duplicate skip stays unchanged.
9. Jobs page shows a URL field above the table. Empty-state copy mentions manual submit as well as webhooks.

## Success Criteria

- Hub pytest and ruff clean.
- Submitting `https://git.etc.vn/group/app/-/merge_requests/12` against a matching enabled GitLab connection enqueues a job.
- Closed MR, unknown repo, two matching connections, and an in-flight same-SHA job are rejected.
- A previously completed SHA can be queued again from the form.

## Open Questions

None remaining after interrogation.
