# Implementation Plan: hub security hardening

## Overview

Add input guards first, then identity/webhook hardening, then Compose/docs. Stay inside `ai-review-agent` plus `docs/docs/installation/review_hub.md`.

## Architecture Decisions

- Centralize SHA, repo_key, provider, and URL checks in `app/guards.py`.
- Cookie `Secure` is request-derived, not a new cookie flag default of True.
- Redis is the shared store for login failures and GitLab delivery UUID claims.
- Clone credentials use git `http.extraHeader`, matching the PR-Agent header approach without editing `pr_agent/`.

## Task List

See `tasks/todo.md`. Waves: input-guard → identity-webhook → deploy-docs.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Existing tests use short SHAs | High | Update fixtures to ≥7 hex chars in the same change as SHA validation |
| FakeRedis missing INCR/EXPIRE | High | Extend FakeRedis before limiter tests |
| Docker non-root vs volume permissions | Med | Create user, chown `/data` and cache paths in the image |
| Self-hosted HTTP GitLab | Med | Allow `http` when it is the configured connection URL |

## Open Questions

None.
