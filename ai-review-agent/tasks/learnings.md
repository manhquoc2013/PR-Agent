# Learnings: hub accounts and permissions

- Existing `users` rows migrate to enabled admins; `/setup` still creates the first admin.
- `read_form` keeps only the last repeated field, so permission ticks must be read with `read_form_multi`.
- Admin role ignores stored overrides. Empty ticks on a non-admin role restore that role's defaults.
- Generated passwords are returned only in the create/reset HTML response and are never stored in plaintext.
- Locking deletes sessions and `load_session` also rejects a disabled user if a session row remains.
