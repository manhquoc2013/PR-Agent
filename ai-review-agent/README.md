# AI Review Agent

Webhook hub that wraps this repository's PR-Agent. The hub image and local install already contain the reviewer, so you deploy one application plus Redis. GitHub and GitLab webhooks are verified, a blast-radius context is built, embedded PR-Agent runs `/review` with `publish_output=false`, then one summary comment is upserted. Clean reviews can approve; auto-merge stays off until `AUTO_MERGE_CLEAN_REVIEW=true`.

## Run locally

```bash
cd ai-review-agent
uv sync
uv run ai-review-setup --mode local
uv run ai-review-agent
```

`ai-review-setup` creates or fills `.env`. It generates `TOKEN_ENC_KEY`, `ADMIN_TOKEN`, and `SESSION_SECRET` when those keys are missing, writes local paths and `REDIS_URL=redis://127.0.0.1:6379/0`, and checks Redis. If Redis is down it prints how to start Redis and still leaves `.env` in place. Re-running the command fills missing keys and does not replace a value that is already set unless you confirm. Use `--mode docker` before Compose. The hub reads `.env` on startup; a variable already set in the process environment wins.

`ai-review-agent` starts the API and the review worker together. Stopping the API stops the worker. If the worker exits, the API process exits too. Use `uv run ai-review-worker` only when you want a separate worker process.

Open `http://127.0.0.1:8080/setup` to create the first admin user, then sign in at `/login`. After sign-in, open `/ui/setup` to finish LLM, Git connection, webhook, and review settings. Setup skips steps that are already complete and does not delete existing records. An admin creates more accounts on `/ui/users`.
HTTP login cookies are not marked `Secure`. HTTPS requests, or requests with `X-Forwarded-Proto: https`, set `Secure` and send HSTS.

On this Windows checkout, tests and lint use the hub virtualenv:

```bash
.\.venv\Scripts\python.exe -m pytest tests -q --tb=short
.\.venv\Scripts\ruff.exe check app tests scripts
```

`/docs`, `/redoc`, and `/openapi.json` stay off unless `HUB_ENABLE_OPENAPI=true`.

## Docker

```bash
uv run ai-review-setup --mode docker
docker compose up --build
```

Compose starts `redis` and one `hub` container. The hub image already includes PR-Agent. `python -m app.main` runs uvicorn and the RQ worker in that container.

Set `DATABASE_URL=sqlite:////data/agent.db` and `DATA_DIR=/data` so the API and worker share one SQLite file.
Compose Redis requires `REDIS_PASSWORD`. Point `REDIS_URL` at `redis://:<password>@redis:6379/0`.
Set `PUBLIC_BASE_URL` when webhook URLs in the UI must not follow the request Host header.
For Ollama on the Docker host, set the LLM API base to `http://host.docker.internal:11434`.

## LLM profiles

On `/ui/llm` choose DeepSeek, OpenAI, OpenAI-compatible, Ollama, OpenRouter, or Anthropic. Enter the API key and optional API base, click **Load models**, pick a model from the live list, then save.

Save fetches the provider list again and rejects the profile when the fetch fails or the chosen model is absent. Leave the API key blank when editing to keep the stored key. Ollama may omit the key. OpenAI-compatible requires a custom API base. Custom bases must be `http` or `https` and must not target metadata addresses.

Default API bases:

| Provider | Default base |
|---|---|
| DeepSeek | `https://api.deepseek.com` |
| OpenAI | `https://api.openai.com/v1` |
| OpenRouter | `https://openrouter.ai/api/v1` |
| Anthropic | `https://api.anthropic.com` |
| Ollama | `http://127.0.0.1:11434` |
| OpenAI-compatible | required custom base |

A saved UI profile is used before environment keys. Until the first profile exists, the hub falls back to `DEEPSEEK_API_KEY`, `OPENAI_API_KEY` / `OPENAI_API_BASE`, `OLLAMA_API_BASE` / `OLLAMA_API_KEY`, `ANTHROPIC_API_KEY`, and `OPENROUTER_API_KEY`.

REST: `POST /admin/llm-profiles/{name}` with `Authorization: Bearer $ADMIN_TOKEN` and JSON fields `provider`, `api_key`, `api_base`, `model`. The same fetch-and-list check applies. Blank `api_key` on update keeps the stored key.

## Admin UI

English screens: Setup, connections, webhook URLs and secret rotation, LLM profiles, jobs (manual MR/PR URL, logs, cancel, retry), settings overlay, accounts, password change. The first visit uses `/setup`; afterwards that path redirects to `/login`. `/ui/setup` requires `manage_llm`, `manage_connections`, and `manage_settings` together.

Accounts use roles `admin`, `operator`, and `viewer`, plus per-account permission ticks. Admin always has every permission. Operator defaults to `view_jobs` and `run_review`. Viewer defaults to `view_jobs`. Permissions: `view_jobs`, `run_review`, `manage_connections`, `manage_llm`, `manage_settings`, `manage_users`. An admin can change role, override ticks, reset a password (shown once), and lock or unlock an account. At least one enabled admin must remain. A locked account cannot sign in. REST `ADMIN_TOKEN` still has full access.

On `/ui/jobs`, paste an open GitHub `/pull/N` or GitLab `/merge_requests/N` URL. The hub matches exactly one enabled connection, then queues the same review pipeline as a webhook. A completed SHA can be reviewed again. A SHA that is already queued or running is rejected.

## REST

Webhook URLs:

- GitLab: `POST /webhooks/gitlab/{connection_id}`
- GitHub: `POST /webhooks/github/{connection_id}`

Admin REST calls need `Authorization: Bearer $ADMIN_TOKEN`. The UI uses per-account username, password, and granted permissions.

`POST /admin/reviews` with JSON `{ "url": "<mr-or-pr-url>" }` queues a manual review and returns `202` with `job_id`.
