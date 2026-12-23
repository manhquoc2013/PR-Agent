# AI Code Review Agent (Base: `The-PR-Agent/pr-agent`) — Thiết kế & Triển khai đầy đủ

Tài liệu này mô tả kiến trúc đã triển khai trong `ai-review-agent/`: một hub đã chứa PR-Agent, Redis tách riêng, cấu hình model từ UI (chọn provider, tải danh sách model, rồi lưu), quản lý kết nối Webhook, review thủ công bằng link MR/PR, Blast Radius, trả kết quả PR/MR và CI/CD trên nền **`The-PR-Agent/pr-agent`**.

---

## 1. Mục tiêu & Nguyên tắc thiết kế

* **Tận dụng base ổn định:** Giữ `The-PR-Agent/pr-agent` làm lớp gọi LLM (qua LiteLLM), parse diff, chunking và gửi review/comment chuẩn cho GitHub/GitLab.
* **Không fork sâu vào lõi:** Bọc `pr-agent` như một worker/sidecar để nâng cấp bản mới ít xung đột.
* **Blast Radius tách khỏi LLM:** Tính vùng ảnh hưởng bằng AST/Graph (deterministic) trước khi bơm ngữ cảnh rút gọn vào DeepSeek/Ollama.
* **Chống lặp & chống nghẽn webhook:** Xác thực chữ ký, khử trùng theo `provider:repo:mr_iid:head_sha`, trả `202 Accepted` ngay và hủy job cũ khi có push mới.
* **An toàn dữ liệu:** Che secret/token trước khi gửi diff; hỗ trợ cả DeepSeek API và endpoint OpenAI-compatible nội bộ (Ollama/vLLM).

---

## 2. Kiến trúc tổng thể

```text
GitLab / GitHub Webhook
        │
        ▼
[1. Webhook Hub (FastAPI)]  ──► Verify Secret + SHA Idempotency (Redis)
        │                          │
        ▼                          ▼
[Queue (Redis / RQ / Celery)]  [SQLite/Postgres: Connections, Jobs, Logs]
        │
        ▼
[2. Repo Sync & Blast Radius Engine]
        ├── Shallow/Bare clone + cache theo base_sha
        ├── AST / Graph (kodus-graph / tree-sitter / ripgrep fallback)
        └── Xuất impact_context.md (pruned depth 1-2, risk_level)
        │
        ▼
[3. Sanitizer & Context Assembler]
        ├── Mask secrets / tokens / PII
        └── Sinh .pr_agent.toml động (nhúng impact_context.md có giới hạn token)
        │
        ▼
[4. PR-Agent Runner (LiteLLM)]
        ├── Provider: DeepSeek / OpenAI / OpenAI-compatible / Ollama / OpenRouter / Anthropic
        └── Chạy review / describe / improve (có kiểm soát pass)
        │
        ▼
[5. Publisher & Upsert Comment]
        ├── Marker ẩn <!-- ai-review-agent:summary --> (UPDATE thay vì spam)
        └── Inline comments (lọc confidence >= 0.85, advisory mode)

```

---

## 3. Cấu trúc thư mục gợi ý

```text
ai-review-agent/
├── README.md
├── docker-compose.yml
├── .env.example
├── config/
│   ├── secrets.toml.template
│   └── prompts/
│       └── impact_review_prompt.md
├── app/
│   ├── main.py                  # FastAPI hub: API + supervisor starts worker
│   ├── supervisor.py            # Start/stop/watch `python -m app.queue_worker`
│   ├── llm_catalog.py           # Provider allowlist, live model list, prefixed ids
│   ├── db.py                    # SQLite models (connections, llm_profiles, jobs)
│   ├── security.py              # HMAC/Token verify + Fernet encrypt secrets
│   ├── queue_worker.py          # Consumer, cancel superseded jobs, retry
│   ├── git_sync.py              # Clone/fetch mirror cache + diff extractor
│   ├── impact_graph.py          # Blast radius (AST/graph + caller pruning)
│   ├── sanitizer.py             # Secret masking trước khi gọi LLM
│   ├── pr_agent_runner.py       # Sinh config động + gọi pr-agent CLI/module
│   └── publisher.py             # Upsert summary comment + post inline notes
├── ci/
│   ├── gitlab-ci.yml            # Stateless CI mode cho mạng cô lập
│   └── github-actions.yml       # Workflow mẫu cho GitHub PR
└── scripts/
    └── generate_impact.py       # CLI chạy độc lập trong CI/CD

```

---

## 4. Quản lý kết nối Webhook & Chống lặp

### 4.1. Schema cấu hình kết nối (`webhook_connections`)

| Cột | Kiểu | Mô tả |
| --- | --- | --- |
| `id` | UUID/String | Khóa chính |
| `provider` | `gitlab` | `github` | Nền tảng Git |
| `repo_key` | String | `group/project` hoặc `owner/repo` |
| `base_url` | String | URL GitLab/GitHub (hỗ trợ self-hosted) |
| `webhook_secret_hash` | String | Xác thực `X-Gitlab-Token` hoặc `X-Hub-Signature-256` |
| `git_token_enc` | String | Token mã hóa (chỉ quyền đọc diff + ghi comment) |
| `llm_profile` | String | Tên hồ sơ LLM (`default`, …); hồ sơ lưu `provider` + model đã prefix |
| `triggers_json` | JSON | `["open", "push", "note_cmd:/ai-review"]` |
| `max_impact_callers` | Int | Ngưỡng cắt tỉa subgraph (mặc định `15`) |
| `enabled` | Bool | Bật/tắt theo repo |

### 4.2. Quy tắc xử lý Webhook

1. **Verify chữ ký** trước khi parse payload.
2. **Idempotency key:** `f"{provider}:{repo_key}:{mr_iid}:{head_sha}"` lưu Redis (`TTL=86400s`). Nếu trùng và `status in ("queued","running","done")` thì bỏ qua.
3. **Supersede job cũ:** Khi có push mới cùng `mr_iid`, đánh dấu job `head_sha` trước đó là `cancelled` để worker bỏ qua trước bước gọi LLM.
4. **Phản hồi nhanh:** Trả HTTP `202 Accepted` ngay sau khi enqueue.

---

## 5. Phân tích ảnh hưởng (Blast Radius) & Trả kết quả

### 5.1. Thuật toán rút gọn vùng ảnh hưởng

1. Lấy danh sách file & symbol đổi từ `git diff --unified=3 <base_sha>...<head_sha>`.
2. Truy vết caller/dependent ở `depth = 1..2` (ưu tiên AST/Graph như `kodus-graph` / `tree-sitter`; fallback tìm kiếm tham chiếu nếu ngôn ngữ chưa hỗ trợ).
3. **Cắt tỉa (pruning):**
* `<= 15` caller: đính kèm tên file, symbol và đoạn gọi trực tiếp.
* `> 15` caller: chỉ liệt kê danh sách module/file rút gọn và gắn `risk_level: HIGH` để tránh tràn context của DeepSeek.


4. Giới hạn `impact_context.md` khoảng **1.500–3.000 token**.

### 5.2. Định dạng trả kết quả lên PR/MR

* **1 Summary Comment cố định (upsert theo marker):**
* Chèn marker `<!-- ai-review-agent:summary -->` ở đầu comment.
* Khi có commit mới, tìm comment có marker đó và `PUT/PATCH` cập nhật thay vì tạo comment mới.
* Nội dung: `Risk Level` (`LOW`/`MEDIUM`/`HIGH`), tóm tắt thay đổi, bảng **Blast Radius** (`Changed Symbol` → `Affected Callers/Files`), danh sách test nên chạy lại.


* **Inline Comments:**
* Chỉ đăng lỗi logic, breaking change, security, regression có độ tin cậy cao; bỏ qua style/format (để linter/SAST đảm nhận).
* Chế độ mặc định **advisory** (không hard-block merge do hallucination/rate-limit).



---

## 6. Cấu hình model từ UI

Operator mở `/ui/llm`, chọn provider (`deepseek`, `openai`, `openai_compat`, `ollama`, `openrouter`, `anthropic`), nhập key/base, bấm tải danh sách model, rồi lưu. Hub gọi lại danh sách lúc lưu; fetch lỗi hoặc model không có trong list thì từ chối. Key để trống khi sửa giữ secret đã lưu. Ollama có thể bỏ key. Hồ sơ UI thắng biến môi trường; env chỉ fallback khi chưa có hồ sơ.

### 6.1. `.env.example` (fallback khi chưa có hồ sơ UI)

```env
DEEPSEEK_API_KEY=
OPENAI_API_KEY=
OPENAI_API_BASE=
OLLAMA_API_BASE=
OLLAMA_API_KEY=
ANTHROPIC_API_KEY=
OPENROUTER_API_KEY=
PR_AGENT_MODEL=deepseek/deepseek-v4-pro

# Storage & Queue
REDIS_URL=redis://redis:6379/0
DATABASE_URL=sqlite:///data/agent.db
TOKEN_ENC_KEY=replace-with-32-byte-base64-key

# Impact Graph
MAX_IMPACT_CALLERS=15
IMPACT_MAX_CHARS=9000

```

### 6.2. Sinh cấu hình động cho `pr-agent` (không sửa repo gốc)

```python
# app/pr_agent_runner.py (khung tham chiếu)
import subprocess
from pathlib import Path

def run_pr_agent_with_impact(
    repo_url: str,
    mr_url: str,
    impact_md: str,
    work_dir: Path,
    model: str,
) -> None:
    cfg_path = work_dir / ".pr_agent.toml"
    safe_impact = impact_md.replace('"""', "'''")
    cfg_path.write_text(
        f'''[config]
git_provider = "gitlab"
model = "{model}"
fallback_models = ["{model}"]
publish_output_progress = false

[pr_reviewer]
extra_instructions = """
Phân tích kỹ các điểm sau dựa trên vùng ảnh hưởng (Blast Radius) đính kèm:
1. Breaking change / lệch contract ở caller hiện hữu.
2. Lỗi null/exception, race condition, transaction/DB lock, bảo mật.
3. Đề xuất bộ test cần chạy lại.

<BLAST_RADIUS>
{safe_impact}
</BLAST_RADIUS>
"""
inline_code_comments = true
num_code_suggestions = 4
''',
        encoding="utf-8",
    )

    env = {"PR_CONFIG_FILE": str(cfg_path)}
    cmd = [
        "pr-agent",
        "--pr_url", mr_url,
        "review",
    ]
    subprocess.run(cmd, cwd=work_dir, env={**dict(**__import__("os").environ), **env}, check=True)

```

---

## 7. `docker-compose.yml` (một hub + Redis)

Image hub đã chứa PR-Agent. `python -m app.main` chạy uvicorn và worker trong cùng container.

```yaml
services:
  redis:
    image: redis:7-alpine
    command: ["redis-server", "--requirepass", "${REDIS_PASSWORD}"]
    volumes:
      - redis_data:/data
    restart: unless-stopped

  hub:
    build:
      context: ..
      dockerfile: ai-review-agent/Dockerfile
    command: python -m app.main
    env_file: .env
    volumes:
      - agent_data:/data
      - repo_cache:/cache/repos
    ports:
      - "8080:8080"
    depends_on:
      - redis
    restart: unless-stopped

volumes:
  redis_data:
  agent_data:
  repo_cache:

```

Local: `uv run ai-review-agent` khởi động API và worker cùng lúc. `ai-review-worker` chỉ dùng khi muốn tách worker. Ollama trên máy host Docker: `http://host.docker.internal:11434`.

---

## 8. Tích hợp CI/CD

### 8.1. Webhook Mode (Khuyên dùng)

1. Tạo Webhook trên GitLab (`Settings -> Webhooks`):
* **URL:** `https://ai-review.internal/webhooks/gitlab`
* **Secret token:** Khớp với `webhook_secret_hash` đã đăng ký cho repo.
* **Trigger:** `Merge request events` (tùy chọn thêm `Comments` cho lệnh `/ai-review`).


2. Đăng ký kết nối qua Admin API/DB kèm `git_token_enc` (scoped read diff + note).

### 8.2. Stateless CI/CD Mode (GitLab CI — dùng khi mạng cô lập)

```yaml
# ci/gitlab-ci.yml
stages:
  - review

ai_code_review:
  stage: review
  image: registry.internal/ai-review-agent:latest
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
  variables:
    GIT_DEPTH: "0"
  script:
    - python /app/scripts/generate_impact.py
        --repo-dir "$CI_PROJECT_DIR"
        --base-sha "$CI_MERGE_REQUEST_DIFF_BASE_SHA"
        --head-sha "$CI_COMMIT_SHA"
        --out /tmp/impact_context.md
    - python /app/app/sanitizer.py --diff-from-git "$CI_MERGE_REQUEST_DIFF_BASE_SHA" "$CI_COMMIT_SHA" --out /tmp/safe.patch
    - pr-agent --pr_url "$CI_MERGE_REQUEST_PROJECT_URL/-/merge_requests/$CI_MERGE_REQUEST_IID" review
  allow_failure: true

```

> Lưu ý: Khai báo `OPENAI_API_KEY` (hoặc key DeepSeek) và `GITLAB__SHARED_SECRET` ở mục **CI/CD Variables** với cờ **Masked** và **Protected**.

### 8.3. GitHub Actions (Mẫu tham khảo)

```yaml
# ci/github-actions.yml
name: AI Code Review with Blast Radius
on:
  pull_request:
    types: [opened, synchronize, reopened]

jobs:
  review:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - name: Compute blast radius & run PR-Agent
        env:
          OPENAI_API_KEY: ${{ secrets.DEEPSEEK_API_KEY }}
          OPENAI_API_BASE: https://api.deepseek.com
          PR_AGENT_MODEL: deepseek/deepseek-chat
          GITHUB__TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          python scripts/generate_impact.py \
            --repo-dir . \
            --base-sha ${{ github.event.pull_request.base.sha }} \
            --head-sha ${{ github.event.pull_request.head.sha }} \
            --out /tmp/impact_context.md
          pr-agent --pr_url ${{ github.event.pull_request.html_url }} review

```

---

## 9. Checklist vận hành & bảo mật

* [ ] Che secret/API key/connection string trước khi gửi diff ra ngoài.
* [ ] Giới hạn `max_impact_callers` và độ dài `impact_context.md` để giữ chất lượng suy luận.
* [ ] Bật `allow_failure: true` (hoặc advisory mode) cho giai đoạn đầu; đo false-positive rate trước khi gắn rule chặn merge.
* [ ] Theo dõi token/latency/error theo từng `llm_profile` và có cơ chế fallback khi rate-limit.
