# AI Review Agent

Webhook hub that wraps this repository's PR-Agent. It verifies GitHub/GitLab webhooks, computes a blast-radius context, runs `/review` with `publish_output=false`, then upserts one summary comment. Clean reviews can approve; auto-merge is off until `AUTO_MERGE_CLEAN_REVIEW=true`.

## Run locally

```bash
cd ai-review-agent
uv sync
cp .env.example .env
# set TOKEN_ENC_KEY (Fernet key), ADMIN_TOKEN, and LLM keys
# local Redis: REDIS_URL=redis://127.0.0.1:6379/0
uv run ai-review-agent
```

`ai-review-agent` starts the API and the review worker together. Use `uv run ai-review-worker` only when you want a separate worker process.

Open `http://127.0.0.1:8080/setup` to create the first admin user, then sign in at `/login`.
HTTP login cookies are not marked `Secure`. HTTPS requests, or requests with `X-Forwarded-Proto: https`, set `Secure` and send HSTS.

Run the hub unit tests:

```bash
.\.venv\Scripts\python.exe -m pytest tests -q --tb=short
.\.venv\Scripts\ruff.exe check app tests scripts
```

`/docs`, `/redoc`, and `/openapi.json` stay off unless `HUB_ENABLE_OPENAPI=true`.

Generate a Fernet key:

```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## Docker

```bash
docker compose up --build
```

Set `DATABASE_URL=sqlite:////data/agent.db` and `DATA_DIR=/data` so the API and worker share one SQLite file.
Compose Redis requires `REDIS_PASSWORD`. Point `REDIS_URL` at `redis://:<password>@redis:6379/0`.
Set `PUBLIC_BASE_URL` when webhook URLs in the UI must not follow the request Host header.

## Admin UI

Vietnamese screens: connections, webhook URLs and secret rotation, LLM profiles, jobs (logs, cancel, retry), settings overlay, password change. The first visit uses `/setup`; afterwards that path redirects to `/login`.

On the LLM screen choose DeepSeek, OpenAI, OpenAI-compatible, Ollama, OpenRouter, or Anthropic, fetch the live model list, then save. Save fails if the provider list cannot be fetched. Environment keys remain a fallback until the first profile is stored. For Ollama inside Docker, set the API base to `http://host.docker.internal:11434`.

## REST

Webhook URLs:

- GitLab: `POST /webhooks/gitlab/{connection_id}`
- GitHub: `POST /webhooks/github/{connection_id}`

Admin REST calls need `Authorization: Bearer $ADMIN_TOKEN`. The UI uses a separate username and password.
