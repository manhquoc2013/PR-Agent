# Tasks: bundled hub and LLM catalog

## Wave 1: llm-catalog

- [x] **Task 1: Provider catalog and model listing** (M)
  - **Scope**: Allowlist providers; default bases; httpx fetch; parse OpenAI/Anthropic/Ollama payloads.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_llm.py -q --tb=short`
  - **Files**: `app/llm_catalog.py`, `app/db.py`, `tests/test_llm.py`

- [x] **Task 2: UI fetch, save revalidation, credential mapping** (M)
  - **Scope**: LLM form provider + fetch; save re-fetches; blank key keeps secret; apply keys per provider.
  - **Verify**: `.\.venv\Scripts\python.exe -m pytest tests/test_llm.py tests/test_hub.py tests/test_auth.py -q --tb=short`
  - **Files**: `app/ui.py`, `app/main.py`, `app/pr_agent_runner.py`, `app/templates/llm.html`

## Checkpoint: catalog
- [x] Model listing and save guards pass

## Wave 2: bundle-runtime

- [x] **Task 3: One command and one Compose hub service** (M)
  - **Scope**: Supervisor starts worker with API; Compose `hub` replaces split services; docs.
  - **Verify**: full pytest + ruff; compose has `hub` and `redis`
  - **Files**: `app/supervisor.py`, `app/main.py`, `docker-compose.yml`, `README.md`, `docs/docs/installation/review_hub.md`

## Checkpoint: Complete
- [x] All SPEC success criteria met
- [x] Full pytest and ruff clean
