# Spec: setup-wizard

## Objective

Add a Setup menu and step wizard so a permitted user can finish hub configuration without hunting across screens. Success: completed steps are skipped, Keep defaults stores current safe values, and existing records are not deleted.

## Functional Requirements

1. Nav shows Setup at `/ui/setup` only when the user has `manage_llm`, `manage_connections`, and `manage_settings`.
2. Any of those three permissions missing yields 403 HTML. Unauthenticated users redirect to `/login` or `/setup`.
3. Steps in order: LLM profile, Git connection, webhook URLs, review settings.
4. LLM step is complete when at least one UI profile exists. Otherwise reuse the existing provider, fetch-models, and save rules.
5. Connection step is complete when at least one connection exists. Otherwise accept GitHub or GitLab with a self-hosted `base_url`. Reuse existing connection validation.
6. Webhook step lists receive URLs for enabled connections and the instruction to paste them into the Git provider. It does not rotate secrets unless the user opens the existing Webhooks screen.
7. Settings step shows auto-approve, auto-merge, CI wait, merge method, max impact callers, impact max chars, job retry limit, and default model, prefilled from effective settings. Keep defaults saves those current values through the existing settings overlay.
8. Each incomplete step can Continue after a successful save. Skip is allowed only for a completed step.
9. Wizard POST routes use CSRF. Secrets stay write-only.
10. Opening or finishing Setup does not delete connections, profiles, jobs, or users.
11. Existing LLM, Connections, Webhooks, and Settings screens remain.

## Success Criteria

- Admin GET `/ui/setup` is 200 and contains the first incomplete step.
- Operator GET `/ui/setup` is 403.
- With a saved LLM profile and one connection, Setup opens on the webhook or settings step.
- Keep defaults writes the same values `effective_settings` already returns.
