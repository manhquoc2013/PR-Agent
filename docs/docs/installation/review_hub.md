---
title: "AI Review Agent hub"
sidebar_position: 10
---

The `ai-review-agent/` directory wraps this repository's PR-Agent. It does not change `pr_agent/`. The hub image already contains PR-Agent. GitHub and GitLab webhooks hit the wrapper, which verifies the connection secret on the raw body, enqueues a Redis/RQ job, builds a blast-radius artifact, then runs embedded PR-Agent with `publish_output=false`.

## Start

```bash
cd ai-review-agent
uv sync
cp .env.example .env
docker compose up --build
```

Set `TOKEN_ENC_KEY` to a Fernet key and `ADMIN_TOKEN` before exposing the hub. Point `DATABASE_URL` at `sqlite:////data/agent.db` in Docker so the API and worker share `/data`.
Compose Redis uses `REDIS_PASSWORD`; set `REDIS_URL=redis://:<password>@redis:6379/0`. A local Redis without a password can use `redis://127.0.0.1:6379/0`.

Hub tests:

```bash
cd ai-review-agent
.\.venv\Scripts\python.exe -m pytest tests -q --tb=short
```

`/docs` is disabled unless `HUB_ENABLE_OPENAPI=true`. Session cookies set `Secure` on HTTPS or when `X-Forwarded-Proto` is `https`.
Compose starts `redis` and one `hub` container. Locally, `ai-review-agent` starts the API and worker together. LLM save fetches the provider model list and rejects unknown models. For Ollama inside Docker, set the API base to `http://host.docker.internal:11434`.

## Admin UI

Open `/setup` on first boot and create the operator account. After that, `/setup` redirects to `/login`. The Vietnamese UI covers:

- Connections: create, edit, enable or disable (no delete)
- Webhooks: copy the receive URL and rotate the secret
- LLM profiles: choose a provider, fetch models, then save
- Jobs: status, logs, cancel, retry
- Settings stored in SQLite, overriding environment defaults
- Password change

UI login is independent of `ADMIN_TOKEN`. REST admin routes still require `Authorization: Bearer $ADMIN_TOKEN`.

## Webhooks

Register a connection in the UI or with `POST /admin/connections`. Point the provider webhook at:

- GitLab: `https://<host>/webhooks/gitlab/{connection_id}`
- GitHub: `https://<host>/webhooks/github/{connection_id}`

The hub returns `202 Accepted` after enqueue. Comment command `/ai-review` is queued immediately; the worker resolves the head SHA.

## Review results, approve, and merge

Every completed review upserts one comment marked `<!-- ai-review-agent:summary -->`. Findings also get inline comments on GitHub and GitLab.

- `AUTO_APPROVE_CLEAN_REVIEW=true` (default): approve the reviewed SHA when the review is clean (no findings, complete coverage, impact not HIGH).
- `AUTO_MERGE_CLEAN_REVIEW=false` (default): turn on to merge after a successful approve.
- `AUTO_MERGE_METHOD=merge` (default): merge commit. Set `squash` or `rebase` when needed.
- `REQUIRE_CI_FOR_AUTO_MERGE=true` (default): merge only when `get_head_ci_status` is `passed`. `pending` waits up to `AUTO_MERGE_CI_WAIT_SECONDS`; `failed` or `none` skips merge.

GitHub and GitLab merges pin the reviewed SHA. Connection rows can override `auto_approve`, `auto_merge`, and `merge_method`. Values saved on the Settings screen override the matching environment variables.

## Cleanup

After publish, cancel, or failure, the worker deletes the job clone, impact files, sanitized diff, and queue payload. Connection records, job rows, and Redis idempotency keys remain. Job logs older than `JOB_LOG_RETENTION_DAYS` (default 30) are deleted on worker start and after each job. Webhook URLs in the UI use `PUBLIC_BASE_URL` when it is set.
