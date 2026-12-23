# Spec: bundled PR-Agent hub and LLM model catalog

## Objective

Ship one hub application that already contains PR-Agent, so operators do not deploy the reviewer separately. Configure the AI model from the admin UI: pick a provider, supply credentials, fetch the live model list, then save. Success: `docker compose up --build` starts Redis plus one hub container; `ai-review-agent` starts API and worker together; saving an LLM profile fails unless the provider model list can be fetched and contains the chosen model.

## Decisions (interrogation)

1. One Compose hub container runs uvicorn and the RQ worker as two processes. Redis stays a separate service.
2. Local default is one command, `ai-review-agent`, which starts API and worker. `ai-review-worker` remains available for a split worker.
3. LLM UI: choose provider, enter key/base, fetch models, then select a model.
4. Providers: DeepSeek, OpenAI, OpenAI-compatible, Ollama, OpenRouter, Anthropic.
5. UI profile wins when present; environment keys are fallback only when no profile exists.
6. Blank API key on edit keeps the stored key. Ollama may omit the key.
7. Save re-fetches the provider model list and accepts only a model id from that list. Fetch failure blocks save.
8. No new Python packages. No git commit. Do not edit `pr_agent/`.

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
ai-review-agent/app/llm_catalog.py   → provider defaults, list models, prefixed model ids
ai-review-agent/app/supervisor.py    → start worker beside the API
ai-review-agent/app/templates/llm.html
ai-review-agent/docker-compose.yml
```

## Code Style

Match existing hub modules: 120-character lines, double quotes, parameterized SQL.

## Testing Strategy

Pytest under `ai-review-agent/tests`. Mock httpx for model listing. Cover save rejection when fetch fails or the model is absent, blank-key edit, Ollama without a key, credential mapping for Anthropic/OpenRouter, and supervisor starting the worker process.

## Boundaries

- Always: SSRF checks on custom `api_base`; CSRF on UI POST; secrets never rendered after save.
- Ask first: new packages, editing `pr_agent/`, embedding Redis in the hub image.
- Never: put API keys in model-list URLs; commit secrets.

## Functional Requirements

### llm-catalog

1. `llm_profiles` stores `provider` in `{deepseek, openai, openai_compat, ollama, openrouter, anthropic}`. Existing rows infer provider from the model prefix, else `deepseek`.
2. Default API bases: DeepSeek `https://api.deepseek.com`, OpenAI `https://api.openai.com/v1`, OpenRouter `https://openrouter.ai/api/v1`, Anthropic `https://api.anthropic.com`, Ollama `http://127.0.0.1:11434`. `openai_compat` requires a custom base.
3. Custom `api_base` must pass the existing http(s) URL guard.
4. Model listing:
   - OpenAI, DeepSeek, OpenAI-compatible, OpenRouter: `GET {base}/models` with `Authorization: Bearer`.
   - Anthropic: `GET {base}/v1/models` with `x-api-key` and `anthropic-version`.
   - Ollama: `GET {base}/api/tags`; key optional.
5. UI `POST /ui/llm/models` returns the fetched ids. Save calls the same fetch and rejects unknown models or fetch errors with 400.
6. Stored PR-Agent model ids are provider-prefixed (`deepseek/…`, `openai/…`, `ollama/…`, `openrouter/…`, `anthropic/…`). OpenAI-compatible uses `openai/{id}` plus `OPENAI.API_BASE`.
7. `apply_app_credentials` maps profile provider to `DEEPSEEK.KEY`, `OPENAI.KEY`, `OLLAMA.*`, `OPENROUTER.KEY`, or `ANTHROPIC.KEY`.

### bundle-runtime

8. `app.main:run` starts `python -m app.queue_worker` then uvicorn; stopping the API terminates the worker.
9. Compose replaces `webhook-api` and `review-worker` with one `hub` service using the same image and shared `/data` volume.
10. README and `review_hub.md` describe the single command, Compose services, UI model fetch, and env fallback.

## Success Criteria

- Hub pytest and ruff clean.
- LLM save without a successful model list returns 400.
- Compose file has services `redis` and `hub` only.
- `apply_app_credentials` sets `ANTHROPIC.KEY` for an Anthropic profile.

## Open Questions

None remaining after interrogation.
