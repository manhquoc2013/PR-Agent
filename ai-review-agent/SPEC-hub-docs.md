# Spec: hub-docs

## Objective

Document the English hub boot path and Setup wizard so a new operator can configure local or Compose without reading source. Success: `ai-review-agent/README.md` and `docs/docs/installation/review_hub.md` describe `ai-review-setup`, Redis guidance, Setup menu, permission gate, and the local vs Docker `.env` differences.

## Functional Requirements

1. Replace remaining Vietnamese README phrases such as the LLM fetch button label.
2. Document `uv run ai-review-setup` before `uv run ai-review-agent` and before `docker compose up --build`.
3. Document that Setup requires all three manage permissions and skips completed steps.
4. Keep operator docs in English. Do not rewrite the root PR-Agent `README.md` except if a hub command is already listed there.
5. Do not document `pr_agent` TOML in this change.

## Success Criteria

- README local and Docker sections mention `ai-review-setup`.
- `review_hub.md` mentions `/ui/setup` and the three required permissions.
