---
title: "AI Review Agent hub"
sidebar_position: 10
---

The `ai-review-agent/` directory wraps this repository's PR-Agent. It does not change `pr_agent/`. One hub application already contains the reviewer, so operators deploy Redis plus a single hub process or container.

GitHub and GitLab webhooks hit the wrapper, which verifies the connection secret on the raw body, enqueues a Redis/RQ job, builds a blast-radius artifact, then runs embedded PR-Agent with `publish_output=false`.

## Start locally

```bash
cd ai-review-agent
uv sync
uv run ai-review-setup --mode local
uv run ai-review-agent
```

`ai-review-setup` writes `.env`, generates missing secrets, and checks Redis. If Redis is down it prints start-up guidance and does not install Redis. A local Redis without a password uses `REDIS_URL=redis://127.0.0.1:6379/0`. Re-running the command fills missing keys and asks before replacing a value that is already set.

`ai-review-agent` starts the API and the review worker together. Stopping the API stops the worker. If the worker exits, the API process exits so the service can restart. `ai-review-worker` remains available when you want a split worker.

Open `/setup` on first boot to create the admin account. Then open `/ui/setup` to finish LLM, connection, webhook, and review settings. `/ui/setup` requires `manage_llm`, `manage_connections`, and `manage_settings`. `/docs` is disabled unless `HUB_ENABLE_OPENAPI=true`. Session cookies set `Secure` on HTTPS or when `X-Forwarded-Proto` is `https`.

Hub tests on this checkout:

```bash
cd ai-review-agent
.\.venv\Scripts\python.exe -m pytest tests -q --tb=short
.\.venv\Scripts\ruff.exe check app tests scripts
```

## Docker

```bash
cd ai-review-agent
uv run ai-review-setup --mode docker
docker compose up --build
```

Compose starts `redis` and one `hub` container. The hub image already contains PR-Agent. Point `DATABASE_URL` at `sqlite:////data/agent.db` so the API and worker share `/data`.
Compose Redis uses `REDIS_PASSWORD`; set `REDIS_URL=redis://:<password>@redis:6379/0`.
Set `PUBLIC_BASE_URL` when webhook URLs in the UI must not follow the request Host header.
For Ollama on the Docker host, set the LLM API base to `http://host.docker.internal:11434`.

## LLM profiles

Open `/ui/llm`, choose a provider, enter the API key and optional base, fetch the live model list, then save.

Supported providers: DeepSeek, OpenAI, OpenAI-compatible, Ollama, OpenRouter, Anthropic.

- Save re-fetches the provider list. Fetch failure or an unknown model is rejected.
- A blank API key on edit keeps the stored key. Ollama may omit the key.
- OpenAI-compatible requires a custom API base.
- Custom bases must be `http` or `https` and must pass the hub URL guard.
- A saved UI profile wins. Environment keys are fallback only when no profile exists: `DEEPSEEK_API_KEY`, `OPENAI_API_KEY`, `OPENAI_API_BASE`, `OLLAMA_API_BASE`, `OLLAMA_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`.

Default bases: DeepSeek `https://api.deepseek.com`, OpenAI `https://api.openai.com/v1`, OpenRouter `https://openrouter.ai/api/v1`, Anthropic `https://api.anthropic.com`, Ollama `http://127.0.0.1:11434`.

REST `POST /admin/llm-profiles/{name}` accepts `provider`, `api_key`, `api_base`, and `model`, then applies the same list check.

## Admin UI

After setup, `/setup` redirects to `/login`. The English UI covers:

- Setup: guided LLM, Git connection, webhook URLs, and review settings; completed steps are skipped
- Connections: create, edit, enable or disable (no delete)
- Webhooks: copy the receive URL and rotate the secret
- LLM profiles: choose a provider, fetch models, then save
- Jobs: paste an open MR/PR URL for a manual review, then status, logs, cancel, retry
- Settings stored in SQLite, overriding environment defaults
- Accounts: create users, assign `admin` / `operator` / `viewer`, override permission ticks, reset password, lock or unlock
- Password change (every signed-in account)

UI login is independent of `ADMIN_TOKEN`. REST admin routes still require `Authorization: Bearer $ADMIN_TOKEN`.

Default UI permissions:

| Role | Default permissions |
|---|---|
| `admin` | every permission; stored ticks are ignored |
| `operator` | `view_jobs`, `run_review` |
| `viewer` | `view_jobs` |

Grantable ticks: `view_jobs`, `run_review`, `manage_connections`, `manage_llm`, `manage_settings`, `manage_users`. Only `manage_users` opens `/ui/users`. New accounts receive a generated password shown once. Locking an account deletes its sessions. The hub keeps at least one enabled admin.

## Webhooks

Register a connection in the UI or with `POST /admin/connections`. Point the provider webhook at:

- GitLab: `https://<host>/webhooks/gitlab/{connection_id}`
- GitHub: `https://<host>/webhooks/github/{connection_id}`

The hub returns `202 Accepted` after enqueue. Comment command `/ai-review` is queued immediately; the worker resolves the head SHA.

Manual review: `POST /admin/reviews` with `{ "url": "https://git.etc.vn/group/project/-/merge_requests/12" }` and `Authorization: Bearer $ADMIN_TOKEN`, or paste the same URL on `/ui/jobs`. The URL must match exactly one enabled connection. Only open MR/PRs are accepted. Manual submit re-runs a completed SHA and rejects a SHA that is already queued or running.

## Review results, approve, and merge

Every completed review upserts one comment marked `<!-- ai-review-agent:summary -->`. Findings also get inline comments on GitHub and GitLab.

- `AUTO_APPROVE_CLEAN_REVIEW=true` (default): approve the reviewed SHA when the review is clean (no findings, complete coverage, impact not HIGH).
- `AUTO_MERGE_CLEAN_REVIEW=false` (default): turn on to merge after a successful approve.
- `AUTO_MERGE_METHOD=merge` (default): merge commit. Set `squash` or `rebase` when needed.
- `REQUIRE_CI_FOR_AUTO_MERGE=true` (default): merge only when `get_head_ci_status` is `passed`. `pending` waits up to `AUTO_MERGE_CI_WAIT_SECONDS`; `failed` or `none` skips merge.

GitHub and GitLab merges pin the reviewed SHA. Connection rows can override `auto_approve`, `auto_merge`, and `merge_method`. Values saved on the Settings screen override the matching environment variables.

## Cleanup

After publish, cancel, or failure, the worker deletes the job clone, impact files, sanitized diff, and queue payload. Connection records, job rows, and Redis idempotency keys remain. Job logs older than `JOB_LOG_RETENTION_DAYS` (default 30) are deleted on worker start and after each job. Webhook URLs in the UI use `PUBLIC_BASE_URL` when it is set.
