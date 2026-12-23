# Tasks: AI Review Agent hub completion

## Wave 1: hub-runtime

- [x] **Task 1: SQLite path, WAL, health** (S)
  - **Scope**: Resolve DB under DATA_DIR; timeout+WAL; health checks SQLite/Redis.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_runtime.py -q --tb=short`
  - **Files**: `app/settings.py`, `app/db.py`, `app/main.py`, `tests/test_runtime.py`

- [x] **Task 2: Review gate, risk, credentials, provider publish** (M)
  - **Scope**: Must-fix 2–7: clean gate, risk, GitHub/GitLab inline, GitLab approve prep, base_url mapping.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_hub.py tests/test_runtime.py -q --tb=short`
  - **Files**: `app/publisher.py`, `app/impact_graph.py`, `app/pr_agent_runner.py`, `app/job_runner.py`, `app/main.py`

- [x] **Task 3: Queue, clone, body cap, retry, Docker pin** (M)
  - **Scope**: Should-fix 8–15 except WAL already in task 1.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_runtime.py tests/test_hub.py -q --tb=short`
  - **Files**: `app/main.py`, `app/idempotency.py`, `app/queue.py`, `app/job_runner.py`, `app/git_sync.py`, `Dockerfile`, `.env.example`

## Wave 2: identity + admin-api

- [x] **Task 4: Users, sessions, settings overlay, job logs** (M)
  - **Scope**: Schema, scrypt, setup lock, login, CSRF, DB settings overlay, job log rows.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_auth.py -q --tb=short`
  - **Files**: `app/db.py`, `app/auth.py`, `app/settings.py`, `tests/test_auth.py`

- [x] **Task 5: Admin list/cancel/retry API** (S)
  - **Scope**: GET connections/profiles/jobs; job cancel/retry; settings GET/PATCH; keep Bearer.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_auth.py tests/test_hub.py -q --tb=short`
  - **Files**: `app/main.py`, `app/db.py`

## Wave 3: admin-ui + docs

- [x] **Task 6: Vietnamese HTMX screens** (L)
  - **Scope**: Setup, login, dashboard, connections, webhooks, LLM, jobs, settings, password.
  - **Verify**: pytest UI tests + browser pass
  - **Files**: `app/ui.py`, `app/templates/*`, `app/static/*`, `app/main.py`

- [x] **Task 7: Docs and full verification** (S)
  - **Scope**: README, review_hub.md, ruff, full pytest, browser UI.
  - **Verify**: full pytest, ruff, browser
  - **Files**: `README.md`, `docs/docs/installation/review_hub.md`

## Checkpoint: Complete

- [x] All acceptance criteria in SPEC.md met
- [x] Existing hub tests still pass
