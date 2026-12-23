# Capability Map: bundled hub runtime and LLM catalog

| Module id | Responsibility | Depends on |
|---|---|---|
| llm-catalog | Provider allowlist, fetch model ids, save-time revalidation, credential mapping into PR-Agent | — |
| bundle-runtime | One local command and one Compose hub container running API + worker; Redis stays separate | llm-catalog |

Build order: llm-catalog → bundle-runtime
