# Tasks: manual review by MR/PR URL

## Wave 1: parse-match

- [x] **Task 1: Parse canonical MR/PR URLs and match one connection** (M)
  - **Scope**: Split-path parse for GitHub `/pull/N` and GitLab merge request URLs; host + repo match; reject zero or many enabled connections.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_manual_review.py -q --tb=short`
  - **Files**: `app/manual_review.py`, `tests/test_manual_review.py`

## Checkpoint: parse
- [x] URL parse and connection match tests pass

## Wave 2: fetch-open and enqueue-force

- [x] **Task 2: Fetch open MR state and force-enqueue** (M)
  - **Scope**: httpx GitLab/GitHub lookup; reject closed; reject in-flight SHA; overwrite Redis done key; reuse job id and bump attempts.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_manual_review.py tests/test_hub.py -q --tb=short`
  - **Files**: `app/manual_review.py`, `app/db.py`, `tests/test_manual_review.py`

## Checkpoint: enqueue
- [x] Open lookup and force enqueue tests pass

## Wave 3: ui-api

- [x] **Task 3: REST, Jobs form, docs** (M)
  - **Scope**: `POST /admin/reviews`; Jobs page form; success redirect to job detail; README and `review_hub.md`.
  - **Verify**: full pytest + ruff
  - **Files**: `app/main.py`, `app/ui.py`, `app/templates/jobs.html`, `README.md`, `docs/docs/installation/review_hub.md`

## Checkpoint: Complete
- [x] All SPEC success criteria met
- [x] Full pytest and ruff clean
