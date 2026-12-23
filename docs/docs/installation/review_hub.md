---
title: "AI Review Agent hub"
sidebar_position: 10
---

The `ai-review-agent/` directory wraps this repository's PR-Agent. It does not change `pr_agent/`. GitHub and GitLab webhooks hit the wrapper, which verifies the connection secret on the raw body, enqueues a Redis/RQ job, builds a blast-radius artifact, then runs embedded PR-Agent with `publish_output=false`.

## Start

```bash
cd ai-review-agent
uv sync
cp .env.example .env
docker compose up --build
```

Set `TOKEN_ENC_KEY` to a Fernet key and `ADMIN_TOKEN` before exposing the hub. Point `DATABASE_URL` at `sqlite:////data/agent.db` in Docker so the API and worker share `/data`.

## Admin UI

Open `/setup` on first boot and create the operator account. After that, `/setup` redirects to `/login`. The Vietnamese UI covers:

- Connections: create, edit, enable or disable (no delete)
- Webhooks: copy the receive URL and rotate the secret
- LLM profiles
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

After publish, cancel, or failure, the worker deletes the job clone, impact files, sanitized diff, and queue payload. Connection records, job rows, job logs, and Redis idempotency keys remain.
