# INDEX — PR-Agent sidecar knowledge

> Central index for humans and coding agents.
> Document pair: `INDEX.md` (navigation) ↔ `KNOWLEDGE_BASE.md` (modules `KB-xxx`).
> `knowledges/` is **not tracked by git**. Restore it with `powershell -File scripts/fetch-knowledges.ps1`.

---

## 1. System Map

```text
PR-Agent/  (this workspace — The-PR-Agent/pr-agent)
│
├── INDEX.md
├── KNOWLEDGE_BASE.md
├── AGENTS.md
├── pr_agent/                  (upstream reviewer: LiteLLM, diff, providers, webhooks)
├── ai-review-agent/           (hub: one process, embedded PR-Agent, UI LLM catalog)
├── docs/docs/installation/review_hub.md
├── scripts/review_context/    (in-repo tree-sitter review bundle)
├── scripts/fetch-knowledges.ps1
├── scripts/knowledges-sources.json
├── scripts/knowledge-local/design/ai-code-review-agent.md
│
└── knowledges/                (gitignored reference library)
    ├── design/                (sidecar design, copied from scripts/knowledge-local/)
    ├── kodus-graph/           (deterministic blast radius)
    ├── litellm/               (multi-provider LLM gateway used by PR-Agent)
    ├── fastapi/               (webhook hub)
    ├── rq/                    (Redis job queue)
    ├── redis-py/              (Redis client / idempotency keys)
    ├── detect-secrets/        (secret scanning before LLM)
    ├── python-gitlab/         (GitLab API)
    ├── pygithub/              (GitHub API)
    ├── py-tree-sitter/        (AST fallback)
    ├── tree-sitter-language-pack/
    ├── ollama/                (local OpenAI-compatible models)
    ├── vllm/                  (OpenAI-compatible serving)
    └── cryptography/          (Fernet token encryption)
```

Do not import or copy code from `knowledges/` into `pr_agent/`. Read it as a reference library only.

---

## 2. Master Lookup Table

| Code / Topic | File path | One-line summary |
|---|---|---|
| INDEX.md | `INDEX.md` | Navigation for sidecar knowledge |
| ai-review-agent | `ai-review-agent/` | Bundled review hub: webhooks, manual MR/PR URL review, UI model catalog |
| KNOWLEDGE_BASE.md | `KNOWLEDGE_BASE.md` | Detailed modules for chunking |
| Fetch library | `scripts/fetch-knowledges.ps1` | Clone/update `knowledges/` and restore design |
| Sources manifest | `scripts/knowledges-sources.json` | 13 GitHub repos + local design asset |
| Hub README | `ai-review-agent/README.md` | Local/Docker hub run, LLM fetch, env fallback |
| Hub docs | `docs/docs/installation/review_hub.md` | Operator guide for the bundled review hub |
| KB-001..KB-009 | `KNOWLEDGE_BASE.md` | Sidecar design + this PR-Agent checkout |
| KB-101..KB-114 | `knowledges/` | Vendored reference projects and design |

---

## 3. How to Fetch

```powershell
powershell -File scripts/fetch-knowledges.ps1 -DryRun
powershell -File scripts/fetch-knowledges.ps1
powershell -File scripts/fetch-knowledges.ps1 -Only kodus-graph
powershell -File scripts/fetch-knowledges.ps1 -Only design
```

Missing clone → shallow `--depth=1 --single-branch`. Existing clone → fetch + `reset --hard FETCH_HEAD`. Non-git directory is skipped unless `-Force`. Local design is copied from `scripts/knowledge-local/design/` into `knowledges/design/`.
