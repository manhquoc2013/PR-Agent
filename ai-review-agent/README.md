# AI Review Agent

Webhook hub that wraps this repository's PR-Agent. It verifies GitHub/GitLab webhooks, computes a blast-radius context, runs `/review` with `publish_output=false`, then upserts one summary comment. Clean reviews can approve; auto-merge is off until `AUTO_MERGE_CLEAN_REVIEW=true`.

## Run locally

```bash
cd ai-review-agent
uv sync
cp .env.example .env
# set TOKEN_ENC_KEY (Fernet key), ADMIN_TOKEN, and LLM keys
uv run ai-review-agent
uv run ai-review-worker
```

Open `http://127.0.0.1:8080/setup` to create the first admin user, then sign in at `/login`.

Generate a Fernet key:

```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## Docker

```bash
docker compose up --build
```

Set `DATABASE_URL=sqlite:////data/agent.db` and `DATA_DIR=/data` so the API and worker share one SQLite file.

## Admin UI

Vietnamese screens: connections, webhook URLs and secret rotation, LLM profiles, jobs (logs, cancel, retry), settings overlay, password change. The first visit uses `/setup`; afterwards that path redirects to `/login`.

## REST

Webhook URLs:

- GitLab: `POST /webhooks/gitlab/{connection_id}`
- GitHub: `POST /webhooks/github/{connection_id}`

Admin REST calls need `Authorization: Bearer $ADMIN_TOKEN`. The UI uses a separate username and password.
