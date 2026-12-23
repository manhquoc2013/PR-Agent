# Tasks: hub security hardening

## Wave 1: input-guard

- [x] **Task 1: SHA, path containment, git refs** (M)
  - **Scope**: Hex SHA 7–64; job dir under `data/jobs`; safe cleanup; validated git fetch/checkout/cache names.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_security.py tests/test_runtime.py tests/test_hub.py -q --tb=short`
  - **Files**: `app/guards.py`, `app/job_runner.py`, `app/git_sync.py`, `app/impact_graph.py`, `app/main.py`, `tests/test_security.py`

- [x] **Task 2: Provider, repo_key, SSRF URL allowlist** (M)
  - **Scope**: Allowlist provider/repo_key; bind `pr_url`/`base_url`/`api_base` to http(s) and connection host; block metadata IPs.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_security.py tests/test_hub.py -q --tb=short`
  - **Files**: `app/guards.py`, `app/main.py`, `app/ui.py`, `app/webhook_parse.py`, `app/job_runner.py`

- [x] **Task 3: Clone without token in URL** (S)
  - **Scope**: Token only in git `http.extraHeader`; clone URL has no userinfo.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_security.py tests/test_runtime.py -q --tb=short`
  - **Files**: `app/git_sync.py`, `tests/test_security.py`

## Checkpoint: Wave 1
- [x] Guard tests pass; existing hub tests updated for hex SHAs

## Wave 2: identity-webhook

- [x] **Task 4: Cookies, HSTS, scrypt, session TTL, password rotation** (M)
  - **Scope**: Auto Secure cookies; HSTS on HTTPS; scrypt N=2**15; 24h TTL; password change drops other sessions.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_auth.py tests/test_security.py -q --tb=short`
  - **Files**: `app/auth.py`, `app/settings.py`, `app/db.py`, `app/ui.py`, `app/main.py`

- [x] **Task 5: Redis login limiter, setup lock, form cap** (M)
  - **Scope**: Redis 5/15 limiter; immediate transaction for first user; 64 KiB form cap.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_auth.py tests/test_security.py -q --tb=short`
  - **Files**: `app/auth.py`, `app/db.py`, `app/forms.py`, `app/ui.py`, `tests/conftest.py`

- [x] **Task 6: Webhook verify, enumeration, GitLab UUID, startup key** (M)
  - **Scope**: Bytes compare; uniform 403; GitLab UUID idempotency; TOKEN_ENC_KEY required at app start; MR int 400.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_hub.py tests/test_security.py -q --tb=short`
  - **Files**: `app/security.py`, `app/main.py`, `app/webhook_parse.py`

## Checkpoint: Wave 2
- [x] Auth and webhook tests pass

## Wave 3: deploy-docs

- [x] **Task 7: Headers, OpenAPI off, HTMX eval off, health, log retention** (M)
  - **Scope**: Disable docs by default; HTMX allowEval false; health status-only; prune old job logs.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_security.py tests/test_runtime.py -q --tb=short`
  - **Files**: `app/main.py`, `app/static/htmx-config.js`, `app/templates/base.html`, `app/db.py`, `app/queue_worker.py`

- [x] **Task 8: Compose Redis password, Docker non-root, docs** (M)
  - **Scope**: REDIS_PASSWORD; non-root image; README and review_hub.md.
  - **Verify**: full pytest + ruff; compose file contains requirepass
  - **Files**: `docker-compose.yml`, `Dockerfile`, `.env.example`, `README.md`, `docs/docs/installation/review_hub.md`

## Checkpoint: Complete
- [x] All SPEC success criteria met
- [x] Full pytest and ruff clean
