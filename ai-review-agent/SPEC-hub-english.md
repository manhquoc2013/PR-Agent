# Spec: hub-english

## Objective

Replace Vietnamese hub copy with English so operators can configure the hub without mixed language. Success: every user-visible hub string in UI, flashes, permission labels, job logs shown in the UI, and hub tests is English.

## Functional Requirements

1. Set `<html lang="en">`. Translate nav, skip link, auth pages, dashboard, connections, webhooks, LLM, jobs, settings, users, password, and forbidden pages.
2. Translate `ROLE_LABELS`, `PERMISSION_LABELS`, UI flashes, form errors, and `ManualReviewError` messages shown in the UI.
3. Translate operator-facing job log lines written for cancel/retry from the UI.
4. Keep password-toggle accessible names in English (`Show` / `Hide`).
5. Update hub tests that currently assert Vietnamese copy.
6. Do not translate PR-Agent review comment bodies produced by `pr_agent/`.

## Success Criteria

- A scan of `ai-review-agent/app` templates, `ui.py`, `permissions.py`, `manual_review.py`, and `app.js` finds no Vietnamese diacritics in user-visible strings.
- Existing auth, users, and manual-review tests pass with English assertions.
