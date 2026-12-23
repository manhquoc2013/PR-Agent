# Tasks: hub English setup

## Wave 1: foundation

- [x] **Task 1: Translate labels, flashes, and Python UI errors** (M)
  - **Scope**: English role/permission labels, UI flashes, auth errors, manual-review messages, job cancel/retry logs.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_auth.py tests/test_users.py tests/test_manual_review.py -q --tb=short`
  - **Files**: `app/permissions.py`, `app/ui.py`, `app/manual_review.py`, `app/job_runner.py`, related tests

- [x] **Task 2: Translate hub templates and JS copy** (M)
  - **Scope**: All Jinja templates and password-toggle strings in English; `lang="en"`.
  - **Verify**: scan templates for Vietnamese diacritics; pytest hub UI tests
  - **Files**: `app/templates/*`, `app/static/app.js`

- [x] **Task 3: Add ai-review-setup CLI** (M)
  - **Scope**: Create or fill `.env`, generate secrets, local vs Docker defaults, Redis guidance, no silent overwrite.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_setup_cli.py -q --tb=short`
  - **Files**: `app/setup_cli.py`, `pyproject.toml`, `.env.example`, `tests/test_setup_cli.py`

## Checkpoint: After Wave 1
- [x] English Python/UI tests pass
- [x] Setup CLI tests pass

## Wave 2: wizard

- [x] **Task 4: Setup wizard routes and skip logic** (M)
  - **Scope**: `/ui/setup` gated on three permissions; skip completed steps; Keep defaults; CSRF.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_setup_wizard.py -q --tb=short`
  - **Files**: `app/setup_wizard.py`, `app/ui.py`, `app/templates/base.html`, `app/templates/setup_wizard.html`, `tests/test_setup_wizard.py`

## Checkpoint: After Wave 2
- [x] Wizard tests pass
- [x] Existing connection/LLM/settings screens still work

## Wave 3: docs and verification

- [x] **Task 5: English hub docs** (S)
  - **Scope**: README and `review_hub.md` document `ai-review-setup` and `/ui/setup`.
  - **Verify**: docs mention the command, Setup path, and three permissions
  - **Files**: `README.md`, `docs/docs/installation/review_hub.md`

- [x] **Task 6: Full hub verification** (S)
  - **Scope**: Full pytest, ruff, Vietnamese-string scan.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests -q --tb=short` and ruff
  - **Files**: tests only if gaps remain

## Checkpoint: Complete
- [x] All SPEC success criteria met
- [x] Full pytest and ruff clean
