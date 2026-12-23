# Implementation Plan: AI Review Agent hub completion

## Overview

Finish hub runtime defects, add identity, then Vietnamese HTMX admin while keeping Bearer REST.

## Architecture Decisions

- Resolve relative SQLite paths against `DATA_DIR`.
- No new Python packages: scrypt, urlencoded forms, HMAC sessions.
- Settings overlay in SQLite; secrets stay in env.
- UI is server-rendered Jinja + HTMX.

## Task List

See `tasks/todo.md`. Waves: runtime → identity/API → UI → docs/verify.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| GitLab inline API shape | High | Adapter + tests with fakes matching provider methods |
| Relative SQLite on Windows tests | High | Keep absolute test URLs; only remap relative `data/` paths |
| Existing tests assume old job ids / inline dicts | Med | Update tests with the new contract |

## Open Questions

None.
