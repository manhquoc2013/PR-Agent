# Spec: AI Review Agent hub completion

## Objective

Complete the sidecar hub so an operator can configure and run GitHub/GitLab review from a Vietnamese admin UI, and so webhook review, inline comments, and auto-approve work on real providers.

Users: a single team operator (self-hosted). REST clients keep `Authorization: Bearer $ADMIN_TOKEN`.

Success: Docker API and worker share one SQLite file; clean reviews can approve; GitHub/GitLab findings post on the diff; first visit creates one user then `/setup` locks; operator manages connections, webhooks, LLM profiles, jobs, and settings from the UI.

## Assumptions

1. One admin user is enough; no roles.
2. No new Python packages: password hash uses stdlib `hashlib.scrypt`; HTML forms parse `application/x-www-form-urlencoded`; sessions are HMAC-signed cookies using `SESSION_SECRET` or `TOKEN_ENC_KEY`.
3. `jinja2` stays a transitive dependency already present in the hub venv.
4. HTMX is vendored as a static file (not a Python dependency).
5. Settings overlay covers review/runtime keys; `TOKEN_ENC_KEY`, `ADMIN_TOKEN`, and encryption keys stay host env.
6. Connections can be disabled; they are not deleted.
7. Git commits stay with the operator.

## Tech Stack

- Python ≥ 3.12, FastAPI, SQLite, Redis/RQ, Jinja2, HTMX, existing PR-Agent embed.

## Commands

```
cd ai-review-agent
.\.venv\Scripts\python.exe -m pytest tests -q --tb=short
.\.venv\Scripts\ruff.exe check app tests scripts
.\.venv\Scripts\python.exe -m app.main
```

## Project Structure

```
ai-review-agent/app/           → hub, auth, UI routes
ai-review-agent/app/templates/ → Jinja screens
ai-review-agent/app/static/    → CSS, HTMX
ai-review-agent/tests/         → pytest
ai-review-agent/SPEC.md
ai-review-agent/tasks/
docs/docs/installation/review_hub.md
```

## Code Style

Match existing hub modules: 120-character lines, double quotes, frozen settings, parameterized SQL.

```python
def review_is_clean(outcome: ReviewOutcome, impact_risk: str) -> bool:
    if not outcome.ok or outcome.degraded or outcome.incremental:
        return False
    if outcome.findings or outcome.unreviewed_files or outcome.failed_chunks:
        return False
    if impact_risk == "HIGH":
        return False
    risk = (outcome.model_risk_level or "").strip().lower()
    return risk not in {"high", "critical"}
```

## Design Tokens

Dark ops dashboard. Tokens: primary `#1E293B`, accent `#22C55E`, background `#0F172A`, foreground `#F8FAFC`, card `#1B2336`, muted text `#94A3B8`, border `#475569`, destructive `#EF4444`. Typography: Fira Sans / Fira Code with Segoe UI fallback. Visible focus, 44px targets, contrast ≥ 4.5:1, no emoji icons. Binding source: `.agents/design-system/ai-review-agent/MASTER.md`.

## Testing Strategy

Pytest in `ai-review-agent/tests`. Unit tests for path resolution, WAL, clean-review gate, risk, inline adapters, GitLab approve prep, base URL mapping, job id, SET NX, body cap, retry id, auth/setup lock, settings overlay, UI routes. Existing 15 tests must keep passing. Browser-check setup → login → each admin screen.

## Boundaries

- Always: tests before claiming done; ruff on touched files; parameterized SQL; CSRF on UI POST; secrets never rendered after save.
- Ask first: new packages, deleting connections, workflow changes.
- Never: commit secrets; edit `pr_agent/` core; auto-commit.

## Functional Requirements

### hub-runtime

1. Relative `sqlite:///data/agent.db` resolves under `DATA_DIR`. Absolute `sqlite:////data/agent.db` stays absolute. API and worker share the file.
2. Clean review ignores PR-Agent computed CI/100-line `merge_recommendation`. Gate on ok, coverage, findings, impact HIGH, and model risk high/critical when present. Enable `PR_REVIEWER.REQUIRE_RISK_ASSESSMENT`.
3. HIGH impact only when callers exceed threshold or kodus HIGH. Public API plus callers is MEDIUM unless the threshold is exceeded.
4. GitHub inline uses `create_inline_comment` payloads (`path`/`line` or `position`).
5. GitLab inline uses `send_inline_comment` after `get_diff_files()`.
6. GitLab approve calls `get_diff_files()` so `_diff_head_sha` is set.
7. `apply_app_credentials` maps connection `base_url` to `GITLAB.URL` / `GITHUB.BASE_URL`.
8. Job id includes `connection_id`.
9. Idempotency claim is `SET NX`.
10. Comment webhooks enqueue without blocking on provider SHA; worker fills SHA.
11. Clone uses blobless/shallow fetch of needed SHAs, with a repo cache under `REPO_CACHE_DIR`.
12. Webhook body capped at 2 MiB.
13. Docker pins Bun; `uv sync --frozen` must succeed.
14. SQLite `timeout=30` and WAL.
15. Retry enqueues a new RQ job id per attempt.
16. `/health` checks SQLite and Redis.

### identity

- `/setup` only when no users exist; then locked.
- Login/logout, httpOnly SameSite=Lax cookie, CSRF, scrypt hashes, password change.
- Unauthenticated UI redirects to login (or setup).

### admin-ui

Vietnamese screens: dashboard, connections (create/edit/disable), webhook URL + rotate secret, LLM profiles, jobs (list, detail, logs, cancel, retry), settings overlay, password. REST Bearer remains.

## Success Criteria

- Pytest suite green, ruff clean on hub app/tests.
- `sqlite_path` with `DATA_DIR=/data` and `DATABASE_URL=sqlite:///data/agent.db` is `/data/agent.db`.
- `review_is_clean` true when findings empty even if computed recommendation is `needs_review`.
- Public API + 1 caller is not HIGH.
- GitHub inline dict contains `path`.
- Setup creates a user; second `/setup` redirects to login.
- UI pages return Vietnamese HTML after login.
- Docs describe UI and REST.

## Open Questions

None remaining after interrogation.
