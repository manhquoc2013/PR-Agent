# Learnings: hub English setup

- `ai-review-setup` fills `.env` and never replaces a non-empty value unless the operator confirms. Existing comments stay in place.
- `load_settings()` reads missing keys from `ai-review-agent/.env`. Process environment still wins.
- Setup at `/ui/setup` requires `manage_llm`, `manage_connections`, and `manage_settings`. Completed steps are skipped.
- Keep defaults writes the current effective settings into the SQLite overlay.
- A Docker-oriented `.env` uses host `redis`. Local `uv` runs need `--mode local` or Compose.
