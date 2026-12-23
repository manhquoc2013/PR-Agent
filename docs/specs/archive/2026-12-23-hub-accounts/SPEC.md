# Spec: hub accounts and permissions

## Objective

Replace the single shared admin login with managed accounts. An admin creates users, assigns a role, optionally overrides individual permissions, resets passwords, and locks accounts. Success: a viewer can open jobs but cannot change connections; an operator can run reviews; only `manage_users` can open the accounts screen; REST `ADMIN_TOKEN` stays unchanged.

## Decisions (interrogation)

1. Build multi-account management with grantable access.
2. Only an account with `manage_users` creates or locks users. No self-registration.
3. Roles `admin`, `operator`, `viewer` plus per-account permission overrides.
4. Permissions: `view_jobs`, `run_review`, `manage_connections`, `manage_llm`, `manage_settings`, `manage_users`.
5. Scope is hub-wide. No per-repo ACL.
6. Admin creates, changes role, overrides permissions, resets password, locks/unlocks. No hard delete.
7. Role `admin` always has every permission. At least one enabled admin remains.
8. Viewer default: `view_jobs`. Operator default: `view_jobs`, `run_review`.
9. Locked accounts cannot log in. Existing sessions for that user are deleted.
10. New accounts get a generated password shown once. The user can change it later on the password page.
11. Every signed-in account can change its own password.
12. REST continues to use `ADMIN_TOKEN` with full access.
13. `/setup` still creates the first user, who becomes `admin`.
14. No new Python packages. No git commit. Do not edit `pr_agent/`.

## Tech Stack

Python ≥ 3.12, FastAPI, SQLite, Redis, Jinja2, HTMX.

## Commands

```
cd ai-review-agent
.\.venv\Scripts\python.exe -m pytest tests -q --tb=short
.\.venv\Scripts\ruff.exe check app tests scripts
```

## Project Structure

```
ai-review-agent/app/permissions.py
ai-review-agent/app/db.py
ai-review-agent/app/ui.py
ai-review-agent/app/templates/users.html
ai-review-agent/app/templates/user_form.html
ai-review-agent/tests/test_users.py
```

## Code Style

Match hub modules: 120-character lines, double quotes, parameterized SQL.

## Testing Strategy

Cover first-user admin migration, default role permissions, overrides, route 403s, generated password shown once, lock kills session, last-admin guard, and CSRF on user POST.

## Boundaries

- Always: hash passwords; CSRF; never re-render stored hashes; hide nav items the user cannot open.
- Ask first: new packages, per-repo ACL, replacing `ADMIN_TOKEN`.
- Never: store generated passwords after the response; commit secrets.

## Functional Requirements

1. `users` stores `role`, `enabled`, `permissions_json`. Existing rows become enabled admins.
2. Effective permissions: admin → all; otherwise role defaults replaced by `permissions_json` when that JSON is a list.
3. UI routes enforce the matching permission and return 403 HTML when denied.
4. Nav shows only allowed sections. Password stays visible for every signed-in user.
5. `/ui/users` lists accounts. Create generates a password, stores only the hash, and shows the password once.
6. Edit can change role and permission checkboxes for non-admin roles. Admin checkboxes stay locked on.
7. Reset password generates a new password, shows it once, and deletes that user's sessions.
8. Lock sets `enabled=0` and deletes sessions. Unlock restores login. Last enabled admin cannot be locked or demoted.
9. Login of a locked account fails with a Vietnamese error.

## Success Criteria

- Hub pytest and ruff clean.
- Viewer GET `/ui/connections` is 403. Operator GET `/ui/jobs` is 200 and POST `/ui/manual-review` is allowed.
- Creating a user returns the generated password once. Locking that user makes the next login fail.

## Open Questions

None remaining after interrogation.
