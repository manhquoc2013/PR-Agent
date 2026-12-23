# Implementation Plan: hub English setup

## Overview

Translate the hub to English, add `ai-review-setup` for `.env`, then add a permission-gated Setup wizard and English operator docs.

## Architecture Decisions

- Reuse existing LLM save, connection validation, and settings overlay. The wizard is a guided path over those same writes.
- `ai-review-setup` is a stdlib CLI. It generates Fernet and URL-safe secrets and never silently overwrites a non-empty `.env` value.
- Setup visibility requires `manage_llm`, `manage_connections`, and `manage_settings` together.
- Keep the existing design system in `.agents/design-system/ai-review-agent/MASTER.md`.
- Do not edit `pr_agent/`, the dirty Dockerfile, or add packages. Do not commit.

## Task List

See `tasks/todo.md`.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Tests still assert Vietnamese copy | High | Update assertions in the same English tasks |
| Wizard bypasses existing guards | High | Call the same helpers as `/ui/llm` and `/ui/connections` |
| CLI overwrites a working `.env` | High | Fill missing keys only unless the operator confirms |
| Redis down blocks boot | Med | Print guidance and exit 0 after writing `.env` |

## Open Questions

None.
