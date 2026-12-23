# Learnings: hub security hardening

## Decisions

- SHA, repo_key, provider, and outbound URLs are allowlisted in `app/guards.py`. Job directories stay under `{DATA_DIR}/jobs/`.
- Git clone credentials use `http.extraHeader`, never URL userinfo.
- Cookie `Secure` and HSTS follow the request scheme or `X-Forwarded-Proto: https`. Local HTTP login still works.
- SSRF allows private IPs only when they are the configured connection host. Link-local metadata addresses are always rejected.
- Compose Redis requires `REDIS_PASSWORD`. OpenAPI stays off unless `HUB_ENABLE_OPENAPI=true`.

## Gotchas

- `hashlib.scrypt` with `N=2**15` needs `maxmem` above OpenSSL's 32 MiB default.
- Existing tests used short non-hex SHAs (`abc123`, `aaa`). SHA allowlisting requires 7–64 hex characters.
- FastAPI `TestClient` exposes multiple `Set-Cookie` headers; join `headers.get_list("set-cookie")` before asserting `Secure`.
- Login limiter reads Redis through `app.queue.redis_client`, so tests must patch that binding, not only `app.main.redis_client`.
- `_public_base` must stay an undecorated helper. A misplaced `@router.get("/ui/webhooks")` made the page return the base URL string.

## Out of scope

- Root `uv.lock` orjson/filelock findings.
- Replacing the pinned Bun installer in the Docker build. The runtime image now drops to user `hub`.
