# Tasks: hub accounts and permissions

## Wave 1: account-store

- [ ] **Task 1: Persist role, enabled, permission overrides** (M)
  - **Scope**: Migrate users; first user admin; list/create/update/lock; delete sessions by user.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_users.py -q --tb=short`
  - **Files**: `app/db.py`, `app/permissions.py`, `tests/test_users.py`

## Wave 2: rbac-gate and users-ui

- [ ] **Task 2: Enforce permissions and accounts screens** (M)
  - **Scope**: Gate UI routes and nav; users list/create/edit/reset/lock; generated password once.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_users.py tests/test_auth.py -q --tb=short`
  - **Files**: `app/ui.py`, `app/auth.py`, templates, `tests/test_users.py`

## Wave 3: docs

- [ ] **Task 3: Document accounts and default roles** (S)
  - **Scope**: README and `review_hub.md`.
  - **Verify**: full pytest + ruff
  - **Files**: `README.md`, `docs/docs/installation/review_hub.md`

## Checkpoint: Complete
- [ ] All SPEC success criteria met
- [ ] Full pytest and ruff clean
