# Capability Map: hub accounts and permissions

| Module id | Responsibility | Depends on |
|---|---|---|
| account-store | User role, enabled flag, permission overrides, session invalidation | — |
| rbac-gate | Resolve effective permissions and block UI routes | account-store |
| users-ui | Admin screens to create, override, reset password, lock accounts | rbac-gate |

Build order: account-store → rbac-gate → users-ui
