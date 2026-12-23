# Capability Map: AI Review Agent hub security hardening

| Module id | Responsibility | Depends on |
|---|---|---|
| input-guard | SHA/path containment, SSRF allowlist, clone without token-in-URL | — |
| identity-webhook | Cookies, headers, login limiter, setup race, webhook verify, startup secrets | input-guard |
| deploy-docs | Redis password, disable OpenAPI by default, Docker non-root, README and review_hub.md | identity-webhook |

Build order: input-guard → identity-webhook → deploy-docs
