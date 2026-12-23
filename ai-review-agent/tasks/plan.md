# Implementation Plan: bundled hub and LLM catalog

## Overview

Add provider-aware model listing and credential mapping first, then collapse local/Docker startup to one hub application. Redis stays external.

## Architecture Decisions

- Keep RQ and Redis. Bundle process supervision in `app.supervisor`.
- Fetch models with existing httpx. Reuse `require_http_url` for custom bases.
- Persist provider on `llm_profiles` and prefix model ids for PR-Agent.

## Task List

See `tasks/todo.md`.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| OpenAI-compatible hosts omit `/models` | High | Save stays blocked; operator must use a host that lists models |
| Docker Ollama on localhost | Med | Document `host.docker.internal` as the Ollama base |
| Worker dies while API stays up | Med | Supervisor watches the worker and exits non-zero |

## Open Questions

None.
