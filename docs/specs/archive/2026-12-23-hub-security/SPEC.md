# Spec: AI Review Agent hub security hardening

## Objective

Close every High, Medium, and Low finding from the hub security check without changing PR-Agent core. The operator still self-hosts one admin UI plus Bearer REST. Success: webhook SHA and URLs cannot escape job directories or fetch arbitrary hosts; session cookies follow HTTPS; Compose Redis requires a password; existing hub tests stay green after SHA fixtures are updated to hex.

## Decisions (interrogation)

1. Scope is `ai-review-agent` only. Root `uv.lock` orjson/filelock stays out of this change.
2. Session cookies set `Secure` when the request is HTTPS or `X-Forwarded-Proto` is `https`. Local HTTP login keeps working.
3. SSRF: only `http`/`https`; fetch host must match `connection.base_url`; always reject `169.254.169.254` and IPv4/IPv6 link-local metadata; private IPs are allowed only when the admin configured that host.
4. Compose gets a Redis password; `/docs`, `/redoc`, and `/openapi.json` are off unless `HUB_ENABLE_OPENAPI=true`; README and `docs/docs/installation/review_hub.md` are updated.
5. No new Python packages. No git commit in this session.

## Tech Stack

Python ≥ 3.12, FastAPI, SQLite, Redis/RQ, Jinja2, HTMX, existing PR-Agent embed.

## Commands

```
cd ai-review-agent
.\.venv\Scripts\python.exe -m pytest tests -q --tb=short
.\.venv\Scripts\ruff.exe check app tests scripts
.\.venv\Scripts\python.exe -m app.main
```

## Project Structure

```
ai-review-agent/app/           → hub guards, auth, UI, worker
ai-review-agent/tests/         → pytest
ai-review-agent/SPEC.md
docs/docs/installation/review_hub.md
```

## Code Style

Match existing hub modules: 120-character lines, double quotes, frozen settings, parameterized SQL.

```python
def is_git_sha(value: str) -> bool:
    if len(value) < 7 or len(value) > 64:
        return False
    return all(char in "0123456789abcdefABCDEF" for char in value)
```

## Testing Strategy

Pytest under `ai-review-agent/tests`. New tests cover SHA rejection, job-dir containment, SSRF host mismatch, clone URL without token, cookie Secure on HTTPS, OpenAPI disabled, Redis login limiter, form body cap, and uniform webhook 403. Existing tests that send short or non-hex SHAs are updated to 7–40 hex characters. FakeRedis grows the commands the limiter needs.

## Boundaries

- Always: failing test first for behavior changes; ruff on touched files; parameterized SQL; CSRF on UI POST; secrets never rendered after save.
- Ask first: new packages, deleting connections, workflow changes, editing `pr_agent/`.
- Never: commit secrets; auto-commit; put git tokens in clone URLs.

## Functional Requirements

### input-guard

1. Accept a head/base SHA only when it is 7–64 hex characters. Empty SHA remains allowed for comment events (`pending` job suffix).
2. `job_id` uses the validated SHA prefix. Job directories resolve under `{DATA_DIR}/jobs/` with at least one path segment below that root. Cleanup resolves the target, refuses anything outside the jobs root or shallower than one segment, and does not follow a symlink out of the root.
3. `git fetch` / `checkout` / `diff` receive only validated SHAs. Fetch and checkout pass `--` before refs where git supports it.
4. Graph cache filenames use the validated SHA only.
5. Connection `provider` is `github` or `gitlab`. `repo_key` matches `^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)+$` and length ≤ 200.
6. `base_url`, webhook `pr_url`, and LLM `api_base` (when set) must be `http` or `https` with a host, no userinfo. `pr_url` host must equal the connection `base_url` host (GitHub `www.` stripped). Reject URL hosts that resolve to `169.254.169.254` or other link-local metadata addresses. Private IPs are allowed when they are the configured connection host.
7. Clone URLs contain no token. Git receives credentials through `http.extraHeader` Authorization Basic, not argv URL userinfo.

### identity-webhook

8. Cookies: `HttpOnly`, `SameSite=Lax`, `Secure` per decision 2. Send `Strict-Transport-Security` on HTTPS responses.
9. Password hashes use scrypt `N=2**15` for new hashes; verify still accepts stored `N`. Session TTL is 24 hours. Password change deletes the user's other sessions.
10. Login limiter stores failures in Redis (5 / 15 minutes) keyed by client host. FakeRedis implements the needed commands.
11. First-user setup inserts inside a SQLite immediate transaction and refuses if a user already exists.
12. UI form bodies are capped at 64 KiB.
13. GitHub signature compare uses bytes; non-ASCII headers return 403, not 500.
14. Unknown, disabled, or provider-mismatched webhook connections return 403 with the same detail after the body cap.
15. GitLab deliveries with `X-Gitlab-Event-UUID` are claimed in Redis and duplicates return 202 duplicate.
16. Process start (including Docker `uvicorn app.main:app`) refuses to serve when `TOKEN_ENC_KEY` is missing.
17. Invalid MR numbers in a verified webhook return 400.

### deploy-docs

18. `/docs`, `/redoc`, `/openapi.json` disabled by default.
19. Security headers: existing set plus HSTS on HTTPS; CSP keeps `script-src 'self'`; vendored HTMX sets `allowEval` false via a same-origin config file.
20. Compose Redis uses `requirepass` from `REDIS_PASSWORD`; API and worker `REDIS_URL` include the password. `.env.example` documents local vs Docker Redis URLs.
21. Docker image runs as non-root after dependency install. Data and cache dirs are writable by that user.
22. Job logs older than `JOB_LOG_RETENTION_DAYS` (default 30) are deleted on worker start and after each job.
23. `/health` stays unauthenticated for Compose but returns only `status` (`ok`/`degraded`), not dependency internals.
24. README and review_hub.md describe test commands, local Redis URL, Docker Redis password, OpenAPI flag, and HTTPS cookie behavior.
25. Webhook URLs shown in the UI use `PUBLIC_BASE_URL` when set; otherwise `request.base_url`.

## Success Criteria

- Full hub pytest green and ruff clean on `app`, `tests`, `scripts`.
- Traversal SHA `../../../xxxx` is rejected with 400 and never creates a job directory outside `data/jobs`.
- `pr_url` host `evil.example` against connection `https://github.com` is 403.
- Clone helper output URL has no `@` token userinfo.
- TestClient HTTPS login sets `Secure` on `hub_session`; HTTP login does not.
- `GET /docs` is 404 by default.
- Unauthenticated `/health` JSON has `status` and no `sqlite`/`redis` keys.

## Open Questions

None remaining after interrogation.
