# Capability Map: AI Review Agent hub

| Module id | Responsibility | Depends on |
|---|---|---|
| hub-runtime | SQLite path/WAL, webhook ingest, queue, clone, impact, publish, approve/merge, Must-fix 1–7 and Should-fix 8–16 | — |
| identity | Setup wizard, user/password login, sessions, CSRF, password change | hub-runtime |
| admin-api | Bearer REST plus session-auth JSON/HTML helpers for connections, LLM, jobs, settings | hub-runtime, identity |
| admin-ui | Vietnamese HTMX admin: connections, webhooks, LLM, jobs, settings | identity, admin-api |
| docs | README and review_hub.md for UI + REST | admin-ui |

Build order: hub-runtime → identity → admin-api → admin-ui → docs
