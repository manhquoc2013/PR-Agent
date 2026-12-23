# Implementation Plan: hub accounts and permissions

## Overview

Add roles, permission overrides, and an accounts UI. Enforce permissions on existing admin screens. Keep REST `ADMIN_TOKEN` as full access.

## Architecture Decisions

- Effective permissions live in `app/permissions.py`.
- Admin role ignores stored overrides and always has every permission.
- Generated passwords use `secrets.token_urlsafe` and are shown once in the HTML response.
- Locking or resetting a password deletes that user's sessions.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Existing DB missing user columns | High | ALTER TABLE on startup, backfill admin |
| Last admin locked out | High | Reject lock/demote when one enabled admin remains |
| Viewer hits a hidden URL | Med | 403 on the route, not only hidden nav |

## Open Questions

None.
