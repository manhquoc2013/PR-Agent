FROM python:3.12-slim-bookworm

RUN apt-get update && apt-get install --no-install-recommends -y \
        git curl ca-certificates unzip ripgrep \
    && rm -rf /var/lib/apt/lists/*

# Pin Bun and kodus-graph so rebuilds stay reproducible.
ARG BUN_VERSION=1.3.5
ARG KODUS_GRAPH_VERSION=0.3.4
RUN curl -fsSL https://bun.sh/install | bash -s "bun-v${BUN_VERSION}"
ENV PATH="/root/.bun/bin:${PATH}"
RUN bun --version && bun install -g "@kodus/kodus-graph@${KODUS_GRAPH_VERSION}"

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /uvx /bin/

WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY pr_agent pr_agent
COPY scripts/review_context scripts/review_context
COPY ai-review-agent ai-review-agent

WORKDIR /src/ai-review-agent
ENV UV_COMPILE_BYTECODE=1
ENV PYTHONPATH=/src/ai-review-agent:/src
RUN uv sync --frozen --no-dev
ENV PATH="/src/ai-review-agent/.venv/bin:${PATH}"

EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
