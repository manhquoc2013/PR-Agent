# KNOWLEDGE_BASE — PR-Agent + AI Code Review sidecar

> Reading companion for the sidecar design and the vendored reference library.
> Module codes: `KB-0xx` = this workspace + sidecar design; `KB-1xx` = `knowledges/`.
> Every module is synthesized only from sources that were read. Unclear items live in Gaps.
> `knowledges/` is not in git. Fetch it with: `powershell -File scripts/fetch-knowledges.ps1`.

---

## PART A — THIS WORKSPACE AND THE SIDECAR DESIGN

### [KB-001] PR-Agent request flow
- **Reference sources:** `AGENTS.md`, `pr_agent/agent/pr_agent.py`, `pr_agent/cli.py`, `pr_agent/config_loader.py`
- **Tags:** `#pr-agent #architecture #cli #webhook`
- **Core purpose:** Run AI commands (`review`, `describe`, `improve`, …) against a PR/MR through a git provider, LiteLLM, and the provider publisher.
- **How it works:** CLI or webhook → `PRAgent.handle_request` → command class → provider context → prompt/token handling → publish.
- **Key technical components:**
  - *Inputs / Triggers:* `--pr_url` CLI, GitHub App, GitLab webhook, GitHub Action, other provider servers under `pr_agent/servers/`.
  - *Core Logic / Rules:* Command registry is the dispatch source. Settings come from `get_settings()` (request-scoped when `starlette_context` exists). Prompt files live under `pr_agent/settings/` and must be registered in `config_loader.py`.
  - *Outputs / Side-effects:* PR/MR comments, optional check runs, local `--output`.
- **Notes & Risks:** This checkout is the review worker the sidecar is supposed to wrap, not the sidecar itself. Python ≥ 3.12, `uv sync`, tests with `PYTHONPATH=.`.

### [KB-002] Existing webhook servers
- **Reference sources:** `pr_agent/servers/gitlab_webhook.py`, `pr_agent/servers/utils.py`, `pr_agent/servers/github_app.py`
- **Tags:** `#webhook #gitlab #github #hmac`
- **Core purpose:** Receive provider events, authenticate, then process in-process or hand off.
- **How it works:** GitLab `authenticate_gitlab_webhook` compares `X-Gitlab-Token` with `GITLAB.SHARED_SECRET` using `hmac.compare_digest` **before** trusting the payload. GitHub `verify_signature` HMAC-SHA256 of the raw body against `x-hub-signature-256`. GitLab route currently returns HTTP 200 and schedules `process_gitlab_event` as a background task.
- **Key technical components:**
  - *Core Logic / Rules:* Bad GitLab token is rejected before JSON parse (`tests/unittest/test_webhook_verify_before_parse.py`). Merge-request actions processed: `open`, `reopen`, `update` (push/`oldrev` or draft-ready).
  - *Outputs / Side-effects:* Auto commands from host settings; comment commands starting with `/`.
- **Notes & Risks:** Sidecar design asks for `202 Accepted` + Redis idempotency. The stock GitLab webhook already acknowledges quickly (200) and continues in the background; it does not implement `provider:repo:mr_iid:head_sha` Redis keys.

### [KB-003] Persistent comments and inline findings
- **Reference sources:** `pr_agent/algo/comment_identity.py`, `pr_agent/git_providers/git_provider.py`, `pr_agent/algo/inline_comment_dedup.py`, `pr_agent/settings/configuration.toml`
- **Tags:** `#comment #upsert #marker #review`
- **Core purpose:** Update one review comment instead of posting a new one every run, and optionally publish inline findings.
- **How it works:** `publish_persistent_comment` searches existing comments for an identity marker such as `<!-- pr-agent:review:full -->` and edits that comment when the provider supports editing.
- **Key technical components:**
  - *Core Logic / Rules:* Current review settings include `inline_key_issues=true`, `min_finding_confidence=0` (scale 0–10), `num_max_findings=6`, `extra_instructions=""`. Inline fingerprints are deduped per PR.
  - *Outputs / Side-effects:* One persistent review comment plus optional inline threads.
- **Notes & Risks:** Design marker `<!-- ai-review-agent:summary -->` is a sidecar concern. Stock PR-Agent already upserts with its own markers. Design keys `inline_code_comments` and `num_code_suggestions` are **not** present in this checkout's `configuration.toml`.

### [KB-004] Injecting blast-radius context without forking
- **Reference sources:** `pr_agent/algo/artifacts.py`, `pr_agent/settings/configuration.toml` `[artifacts]`, `scripts/review_context/README.md`, `docs/docs/usage-guide/configuration_options.md`, `docs/docs/usage-guide/automations_and_usage.md`
- **Tags:** `#artifacts #extra_instructions #sidecar #config`
- **Core purpose:** Feed extra review context into `/review` without editing PR-Agent core.
- **How it works:**
  1. `[pr_reviewer] extra_instructions` (CLI example: `--pr_reviewer.extra_instructions=...`).
  2. `[artifacts]` injects a file into target commands (`pr_reviewer` is in the default `target_commands`). Default `max_artifact_size` is 50000 characters. Artifact content is credential-redacted.
  3. This repo already ships `scripts/review_context/graph_bundle_ts.py`: tree-sitter bundle of changed symbols, inbound callers, tests, capped around 12k tokens.
- **Key technical components:**
  - *Core Logic / Rules:* Repo `.pr_agent.toml` is read from the provider's configured ref (usually default branch), not from an arbitrary worker cwd. Host-only keys such as `openai.api_base` and `ollama.api_base` are ignored in repo-local files. Env vars use `SECTION__KEY` and override files. No `PR_CONFIG_FILE` reader was found in `pr_agent/`.
  - *Outputs / Side-effects:* Prompt context for review/describe/improve/ask.
- **Notes & Risks:** Design snippet writes `.pr_agent.toml` into `work_dir` and sets `PR_CONFIG_FILE`. That does not match this checkout. Safer sidecar injection: CLI extra instructions, Dynaconf env vars, or `[artifacts] artifact_path`.

### [KB-005] Models: DeepSeek, Ollama, OpenAI-compatible endpoints
- **Reference sources:** `docs/docs/usage-guide/changing_a_model.md`, `pr_agent/settings/configuration.toml`
- **Tags:** `#deepseek #ollama #vllm #litellm`
- **Core purpose:** Point PR-Agent at DeepSeek or an internal OpenAI-compatible server through LiteLLM.
- **How it works:** Official DeepSeek example in this checkout uses `model = "deepseek/deepseek-v4-pro"` and `[deepseek] key`. Ollama example uses `model = "ollama/qwen3.8:27b"` and `[ollama] api_base = "http://localhost:11434"`. OpenAI-compatible endpoints use `openai/<id>` plus `[openai] api_base`. vLLM chat-template options can be passed via `[litellm] extra_body`.
- **Key technical components:**
  - *Core Logic / Rules:* Set `custom_model_max_tokens` when LiteLLM has no limit for the model. Keep `fallback_models` different from `model`. `num_retries` defaults to 4 before fallback.
  - *Outputs / Side-effects:* Provider HTTP calls through LiteLLM (`litellm==1.110.1` in `pyproject.toml`).
- **Notes & Risks:** Design `.env.example` uses `deepseek/deepseek-chat` and `OPENAI_API_BASE=https://api.deepseek.com`. Current PR-Agent docs prefer the `deepseek/` prefix and `[deepseek] key`. Ollama context must be raised (`OLLAMA_CONTEXT_LENGTH`) or review prompts will overflow.

### [KB-006] AI Review Agent hub
- **Reference sources:** `ai-review-agent/README.md`, `docs/docs/installation/review_hub.md`, `ai-review-agent/SPEC.md`, `scripts/knowledge-local/design/ai-code-review-agent.md`
- **Tags:** `#sidecar #blast-radius #webhook #llm-catalog`
- **Core purpose:** Wrap PR-Agent in one hub application: webhook API, RQ worker, deterministic impact graph, sanitizer, embedded reviewer, upsert publisher.
- **How it works:** Verify webhook → idempotency key → enqueue → clone/diff → AST/graph depth 1–2 → prune callers at 15 → mask secrets → run embedded `/review` → upsert summary + inline notes. `ai-review-agent` starts API and worker together. Compose runs `redis` and one `hub` container that already contains PR-Agent.
- **Key technical components:**
  - *Inputs / Triggers:* GitLab MR / GitHub PR webhooks, `/ai-review` comments, or a pasted MR/PR URL on `/ui/jobs` / `POST /admin/reviews`.
  - *Core Logic / Rules:* Impact context target 1,500–3,000 tokens; `MAX_IMPACT_CALLERS=15`; `IMPACT_MAX_CHARS=9000`. LLM profiles are chosen in `/ui/llm`: provider, key/base, live model fetch, then save. Save re-fetches the list. UI profile wins; env keys are fallback only when no profile exists.
  - *Outputs / Side-effects:* One summary comment with blast-radius table and inline findings.
- **Notes & Risks:** Layout stays in `ai-review-agent/`; do not edit `pr_agent/` for hub behavior. OpenAI-compatible hosts must expose a model list. Docker Ollama uses `http://host.docker.internal:11434`.

### [KB-007] In-repo review-context graph
- **Reference sources:** `scripts/review_context/README.md`, `scripts/review_context/requirements.txt`
- **Tags:** `#tree-sitter #review-context #blast-radius`
- **Core purpose:** Build a deterministic, diff-scoped context bundle for `[artifacts]`.
- **How it works:** `graph_bundle_ts.py --repo --base --head --pr` reads git blobs, parses with tree-sitter-language-pack 1.22.1 / tree-sitter 0.26.0, writes `pr<N>.G6.md`.
- **Key technical components:**
  - *Core Logic / Rules:* Never executes target code; skips secrets-looking names, oversized files, symlinks. Default timeout 120s. Untrusted-PR hardening tests live in `test_hardening.py`.
  - *Outputs / Side-effects:* Markdown bundle + stdout summary JSON.
- **Notes & Risks:** This is the in-tree alternative/complement to `kodus-graph`. It has been scored mainly on Python.

### [KB-008] Credential redaction already in PR-Agent
- **Reference sources:** `pr_agent/algo/artifacts.py`, `pr_agent/git_providers/git_provider.py` (`redact_credentials`)
- **Tags:** `#secrets #redact #artifacts`
- **Core purpose:** Keep credential-shaped strings out of artifact prompts and some published identities.
- **Notes & Risks:** Sidecar still needs a pre-LLM sanitizer for diffs if it sends content outside PR-Agent's artifact path. `detect-secrets` is the reference scanner in `knowledges/`.

### [KB-009] Configuration security boundary
- **Reference sources:** `AGENTS.md`, `docs/docs/usage-guide/configuration_options.md`, `pr_agent/config_security.py` (described in AGENTS.md)
- **Tags:** `#config #host-only #secrets`
- **Core purpose:** Repo/PR config cannot override host credentials or provider endpoints.
- **Notes & Risks:** Sidecar must put API keys and `api_base` in host env / host secrets, never in a generated repo `.pr_agent.toml` that PR-Agent would treat as untrusted repo settings.

---

## PART B — `knowledges/` REFERENCE LIBRARY

Shallow clone SHAs recorded 2026-12-22 after `scripts/fetch-knowledges.ps1`.

| Repo | SHA | License (file read) | Role for the sidecar |
|---|---|---|---|
| `kodus-graph` | `5e2145e` | MIT (`LICENSE`) | Primary blast-radius CLI |
| `litellm` | `216d65c4` | Mixed; see `LICENSE` (enterprise dir separate) | LLM routing used by PR-Agent |
| `fastapi` | `2d6a884` | MIT | Webhook hub |
| `rq` | `4b3cb22` | BSD-style (`LICENSE`) | Queue + job cancel |
| `redis-py` | `c1cf11f` | MIT | Redis keys / TTL |
| `detect-secrets` | `5e14193` | Apache-2.0 | Secret detection |
| `python-gitlab` | `de32563` | LGPL-3.0 (`COPYING`) | GitLab notes/MR API |
| `pygithub` | `c46b502` | GPL-3.0 (`COPYING`); README badge says LGPL | GitHub PR comments |
| `py-tree-sitter` | `3d30893` | MIT | AST fallback |
| `tree-sitter-language-pack` | `9079160` | MIT-style (`LICENSE`) | Grammar pack |
| `ollama` | `587e5b4` | MIT | Local `/v1` endpoint |
| `vllm` | `cf4c93b` | Apache-2.0 | OpenAI-compatible serving |
| `cryptography` | `598f739` | Apache-2.0 or BSD (`LICENSE`) | Fernet for `git_token_enc` |
| `design` | local copy | n/a | Sidecar design document |

### [KB-101] kodus-graph
- **Reference sources:** `knowledges/kodus-graph/README.md`, `knowledges/kodus-graph/docs/SCHEMA.md`, `knowledges/kodus-graph/LICENSE`
- **Tags:** `#kodus-graph #blast-radius #ast`
- **Core purpose:** Parse a repo into a structural graph and emit blast radius, risk, and prompt context with no model in the parse path.
- **How it works:** `kodus-graph parse --all --repo-dir . --out graph.json` then `analyze` / `context --format prompt`. Library entry points include `executeParse` / `executeContext` (`maxDepth`, `minConfidence`).
- **Key technical components:**
  - *Core Logic / Rules:* 16 languages. Edges: CALLS, IMPORTS, INHERITS, IMPLEMENTS, TESTED_BY, CONTAINS, USES_TYPE. Analyze output includes `blast_radius`, `risk_score` (`LOW`/`MEDIUM`/`HIGH`), `test_gaps`. Schema version 2.2. Requires Bun >= 1.3.0.
  - *Outputs / Side-effects:* `graph.json`, `analysis.json`, prompt context.
- **Notes & Risks:** Design names this tool for deterministic impact. Runtime is Bun, so a Python worker should shell out to the CLI rather than import it.

### [KB-102] LiteLLM
- **Reference sources:** `knowledges/litellm/README.md`, `knowledges/litellm/LICENSE`
- **Tags:** `#litellm #deepseek #ollama`
- **Core purpose:** Call 100+ LLMs in OpenAI format. README provider table marks DeepSeek (`deepseek`), Ollama (`ollama`), and Ollama Chat (`ollama_chat`) as supported.
- **Notes & Risks:** Do not copy LiteLLM into this repo; PR-Agent already pins `litellm`. Read provider pages in the clone when wiring a new model id.

### [KB-103] FastAPI
- **Reference sources:** `knowledges/fastapi/README.md`, `knowledges/fastapi/LICENSE`
- **Tags:** `#fastapi #webhook`
- **Core purpose:** Python API framework on Starlette/Pydantic. PR-Agent webhook servers already use FastAPI/Starlette. Sidecar hub can reuse the same stack.
- **Notes & Risks:** Design hub should verify signatures before body parse, matching the existing GitLab/GitHub servers.

### [KB-104] RQ
- **Reference sources:** `knowledges/rq/README.md`, `knowledges/rq/rq/job.py`, `knowledges/rq/LICENSE`
- **Tags:** `#rq #redis #queue #cancel`
- **Core purpose:** Background jobs on Redis/Valkey. Requires Redis >= 6.2 or Valkey >= 7.2.
- **How it works:** `Queue.enqueue(...)`; worker process consumes jobs. `Job.cancel()` prevents a queued job from running; `cancel_job(job_id, connection)` is the module-level helper.
- **Notes & Risks:** README warns that the default serializer is pickle — use a JSON serializer on untrusted Redis. Design supersede-on-push maps to cancel + a worker skip flag before the LLM call.

### [KB-105] redis-py
- **Reference sources:** `knowledges/redis-py/README.md`, `knowledges/redis-py/LICENSE`
- **Tags:** `#redis #idempotency`
- **Core purpose:** Python Redis client. README shows `r.set('foo', 'bar')`. Sidecar idempotency can store `provider:repo:mr_iid:head_sha` with a TTL.
- **Notes & Risks:** Confirm `SET` NX/EX options in redis-py docs at implementation time; this survey only read the README usage examples.

### [KB-106] detect-secrets
- **Reference sources:** `knowledges/detect-secrets/README.md`, `knowledges/detect-secrets/LICENSE`
- **Tags:** `#secrets #sanitizer`
- **Core purpose:** Heuristic secret detection. Python API: `SecretsCollection().scan_file(...)` under `default_settings()`.
- **Notes & Risks:** Apache-2.0. Use as a pre-LLM masker for diffs; keep PR-Agent `redact_credentials` as a second layer for artifacts.

### [KB-107] python-gitlab
- **Reference sources:** `knowledges/python-gitlab/README.rst`, `knowledges/python-gitlab/COPYING`
- **Tags:** `#gitlab #api`
- **Core purpose:** GitLab v4 REST + GraphQL client and `gitlab` CLI. PR-Agent's GitLab provider already talks to GitLab; a sidecar publisher can use this library if it posts comments itself.
- **Notes & Risks:** LGPL-3.0. Prefer letting PR-Agent publish review comments so the sidecar does not reimplement provider quirks.

### [KB-108] PyGithub
- **Reference sources:** `knowledges/pygithub/README.md`, `knowledges/pygithub/COPYING`
- **Tags:** `#github #api`
- **Core purpose:** Python GitHub REST client. Same publisher advice as KB-107.
- **Notes & Risks:** `COPYING` is GPL-3.0; README badge says LGPL. Read `COPYING` before any reuse. Prefer PR-Agent for comment publication.

### [KB-109] py-tree-sitter
- **Reference sources:** `knowledges/py-tree-sitter/README.md`, `knowledges/py-tree-sitter/LICENSE`
- **Tags:** `#tree-sitter #ast`
- **Core purpose:** Python bindings for tree-sitter parsers. Install a language wheel, wrap with `Language(...)`, parse with `Parser`.
- **Notes & Risks:** Design fallback when kodus-graph does not support a language. This repo's review-context builder already uses tree-sitter.

### [KB-110] tree-sitter-language-pack
- **Reference sources:** `knowledges/tree-sitter-language-pack/README.md`, `knowledges/tree-sitter-language-pack/LICENSE`
- **Tags:** `#tree-sitter #grammars`
- **Core purpose:** One package for many grammars (README: 426 languages) with Python and other bindings.
- **Notes & Risks:** `scripts/review_context` pins 1.22.1 plus grammar hashes. Do not silently bump that pin.

### [KB-111] Ollama
- **Reference sources:** `knowledges/ollama/LICENSE`, `knowledges/ollama/docs/api/openai-compatibility.mdx`, `docs/docs/usage-guide/changing_a_model.md`
- **Tags:** `#ollama #openai-compatible`
- **Core purpose:** Local model server. OpenAI client `base_url='http://localhost:11434/v1/'`, `api_key='ollama'` (required but ignored).
- **Notes & Risks:** Design `OPENAI_API_BASE=http://ollama.internal:11434/v1` matches Ollama's OpenAI subset. PR-Agent docs also support native `ollama/` prefix with `[ollama] api_base` without `/v1`.

### [KB-112] vLLM
- **Reference sources:** `knowledges/vllm/README.md`, `knowledges/vllm/docs/usage/security.md`, `knowledges/vllm/LICENSE`
- **Tags:** `#vllm #openai-compatible`
- **Core purpose:** High-throughput LLM serving. README lists an OpenAI-compatible API server. `/v1/chat/completions` is among the `/v1` routes that `--api-key` / `VLLM_API_KEY` can protect.
- **Notes & Risks:** Other HTTP routes on the same server may be unauthenticated; keep the sidecar on a private network. PR-Agent docs mention vLLM `chat_template_kwargs` via `[litellm] extra_body`.

### [KB-113] cryptography / Fernet
- **Reference sources:** `knowledges/cryptography/README.rst`, `knowledges/cryptography/docs/fernet.rst`, `knowledges/cryptography/LICENSE`
- **Tags:** `#fernet #aes #token`
- **Core purpose:** Authenticated symmetric encryption. `Fernet.generate_key()` then `encrypt` / `decrypt`. Key rotation via `MultiFernet`.
- **Notes & Risks:** Design `TOKEN_ENC_KEY` maps to a Fernet key (url-safe base64 32-byte key). Dual license Apache-2.0 or BSD.

### [KB-114] Sidecar design document
- **Reference sources:** `knowledges/design/ai-code-review-agent.md`
- **Tags:** `#design #sidecar`
- **Core purpose:** Full Vietnamese design for the wrapping system: architecture, folder layout, webhook schema, blast-radius pruning, docker-compose, GitLab CI, GitHub Actions, ops checklist.
- **Notes & Risks:** Restored by the fetch script from `scripts/knowledge-local/design/`. Not a substitute for reading current PR-Agent settings when implementing.

---

## Gaps

- Design `PR_CONFIG_FILE` and writing `.pr_agent.toml` in the worker cwd were not found as PR-Agent load paths in this checkout.
- Design keys `inline_code_comments` / `num_code_suggestions` are absent from `pr_agent/settings/configuration.toml`; current review keys are `inline_key_issues`, `min_finding_confidence` (0–10), `num_max_findings`.
- Design confidence `>= 0.85` does not match PR-Agent's 0–10 finding confidence.
- Hub LLM save uses the live provider model list. Design ids such as `deepseek-chat` are accepted only when that provider currently returns them.
- Design GitLab webhook `202 Accepted` differs from stock PR-Agent GitLab webhook HTTP 200 + background task.
- redis-py `SET` NX/EX was not confirmed beyond README `set` examples.
- python-gitlab note edit APIs were not read beyond the package README.
- PyGithub `COPYING` (GPL-3.0) disagrees with the README LGPL badge.
- kodus-graph language tiers were not expanded past the README list of 16 languages.
- `knowledges/` clones are shallow snapshots; re-run the fetch script before relying on upstream tips.
- Celery is named in the design as a queue option and was not cloned; RQ is the queued reference in this library.
- ripgrep fallback named in the design was not cloned.
