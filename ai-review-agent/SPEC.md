# Spec: hub English setup

## Objective

Make hub configuration usable without guessing across `.env`, Settings, LLM, connections, and webhooks. Operators generate boot secrets with one command, then a Setup wizard walks remaining steps. The whole hub surface is English. Success: `ai-review-setup` fills `.env` without silent overwrite; a permitted user opens Setup from the menu, skips finished steps, keeps safe defaults, and existing screens stay available in English.

## Decisions (interrogation)

1. Scope is the whole hub config path: `.env`, Settings, LLM, connections, webhooks.
2. Deliver a first-run UI wizard plus a boot helper for `.env`.
3. Support local `uv` and Docker Compose.
4. Wizard shows advanced review/merge/impact fields with current safe defaults and a Keep defaults action.
5. Running hubs already have an admin. Setup is a menu item, skips completed steps, and does not delete existing config.
6. Boot helper is an interactive CLI that generates secrets and writes `.env`.
7. If `.env` exists, fill missing keys and ask before changing a value that is already set.
8. If Redis is down, print how to start it. Do not install system packages.
9. Git connections: GitHub, GitLab, and self-hosted base URLs.
10. Do not edit `pr_agent/` or change the review pipeline.
11. Hub UI, user-visible errors, CLI, hub README, and `review_hub.md` are English.
12. Setup requires `manage_llm`, `manage_connections`, and `manage_settings` together.
13. No new Python packages. No git commit. Leave the in-progress Dockerfile change untouched.

## Capability map

See `CAPABILITY_MAP.md`. Module specs:

- `SPEC-hub-english.md`
- `SPEC-env-bootstrap.md`
- `SPEC-setup-wizard.md`
- `SPEC-hub-docs.md`

Build order: hub-english, env-bootstrap → setup-wizard → hub-docs

## Tech Stack

Python ≥ 3.12, FastAPI, SQLite, Redis/RQ, Jinja2, HTMX. Existing hub design system: `.agents/design-system/ai-review-agent/MASTER.md`.

## Commands

```
cd ai-review-agent
.\.venv\Scripts\python.exe -m pytest tests -q --tb=short
.\.venv\Scripts\ruff.exe check app tests scripts
uv run ai-review-setup
```

## Project Structure

```
ai-review-agent/app/setup_cli.py
ai-review-agent/app/setup_wizard.py
ai-review-agent/app/templates/setup_wizard.html
ai-review-agent/tests/test_setup_cli.py
ai-review-agent/tests/test_setup_wizard.py
```

## Code Style

Match hub modules: 120-character lines, double quotes, parameterized SQL. Reuse existing cards, fields, buttons, and tokens from `MASTER.md`.

## Testing Strategy

Pytest under `ai-review-agent/tests`. Cover English UI strings, CLI fill/overwrite rules, Redis guidance, wizard permission 403, skip-completed, Keep defaults, and CSRF.

## Boundaries

- Always: CSRF on wizard POST; secrets never re-rendered after save; SSRF checks stay on custom URLs.
- Ask first: new packages, editing `pr_agent/`, changing Dockerfile.
- Never: silent `.env` overwrite; commit secrets; force the wizard on every login.

## Success Criteria

- Hub pytest and ruff clean.
- No remaining Vietnamese user-visible strings under `ai-review-agent/app` templates, UI flashes, or permission labels.
- `ai-review-setup --mode local --non-interactive` creates missing secrets and leaves existing non-empty values unchanged.
- GET `/ui/setup` is 403 without all three manage permissions and 200 for admin.
- Existing connection, LLM profile, and saved settings are unchanged after opening Setup.

## Open Questions

None remaining after interrogation and capability-map approval.
