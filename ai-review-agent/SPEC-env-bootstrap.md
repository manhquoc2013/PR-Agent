# Spec: env-bootstrap

## Objective

Give operators one English command that creates a runnable `.env` for local or Docker Compose. Success: required secrets exist after the command; existing values are not overwritten unless the operator confirms.

## Functional Requirements

1. Register console script `ai-review-setup` pointing at `app.setup_cli:run`. Also allow `python -m app.setup_cli`.
2. Interactive mode asks `local` or `docker` when `--mode` is omitted.
3. Local defaults: `DATA_DIR=data`, `REPO_CACHE_DIR=data/cache`, `DATABASE_URL=sqlite:///data/agent.db`, `REDIS_URL=redis://127.0.0.1:6379/0`, empty `REDIS_PASSWORD` allowed.
4. Docker defaults: `DATA_DIR=/data`, `REPO_CACHE_DIR=/cache/repos`, `DATABASE_URL=sqlite:////data/agent.db`, generated `REDIS_PASSWORD` when missing, `REDIS_URL=redis://:<password>@redis:6379/0`.
5. Generate `TOKEN_ENC_KEY` with Fernet, and generate `ADMIN_TOKEN` and `SESSION_SECRET` with `secrets.token_urlsafe` when those keys are missing or empty.
6. Copy remaining keys from `.env.example` when creating a new file. Keep LLM keys empty unless already present.
7. If `.env` exists: add missing keys; leave non-empty existing values unchanged unless the operator confirms a replacement. `--non-interactive` never replaces a non-empty value.
8. After write, try Redis using the resulting `REDIS_URL`. On failure print English guidance: local Redis on `127.0.0.1:6379`, or `docker compose up --build`. Do not install Redis.
9. Print the next commands: start the hub, open `/setup` or `/login`. Do not print secret values except to confirm they were generated.
10. Never write `.env` outside `ai-review-agent/`.
11. `load_settings()` fills missing process environment keys from `ai-review-agent/.env`. A key already set in the process environment wins.

## Success Criteria

- Fresh local run creates `.env` with a valid Fernet `TOKEN_ENC_KEY`.
- Second run with `--non-interactive` keeps the first `TOKEN_ENC_KEY`.
- Redis check failure exits 0 after printing guidance, because `.env` is still usable once Redis starts.
