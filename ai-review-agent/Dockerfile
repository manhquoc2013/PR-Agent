FROM python:3.12-slim-bookworm

RUN apt-get update && apt-get install --no-install-recommends -y \
        git curl ca-certificates unzip ripgrep \
    && rm -rf /var/lib/apt/lists/*

# Pin Bun and kodus-graph so rebuilds stay reproducible.
# Fetch the Bun zip from GitHub Releases; bun.sh is not reachable on every network.
ARG BUN_VERSION=1.3.5
ARG KODUS_GRAPH_VERSION=0.3.4
RUN set -eux; \
    arch="$(uname -m)"; \
    case "$arch" in \
        x86_64) bun_arch="x64" ;; \
        aarch64) bun_arch="aarch64" ;; \
        *) echo "unsupported architecture: $arch"; exit 1 ;; \
    esac; \
    bun_zip="bun-linux-${bun_arch}.zip"; \
    bun_base="https://github.com/oven-sh/bun/releases/download/bun-v${BUN_VERSION}"; \
    curl -fsSL --retry 5 --retry-all-errors --connect-timeout 20 \
        -o "/tmp/${bun_zip}" "${bun_base}/${bun_zip}"; \
    curl -fsSL --retry 5 --retry-all-errors --connect-timeout 20 \
        -o /tmp/SHASUMS256.txt "${bun_base}/SHASUMS256.txt"; \
    cd /tmp; \
    grep "  ${bun_zip}$" SHASUMS256.txt | sha256sum -c -; \
    unzip -q "${bun_zip}" -d /tmp; \
    mkdir -p /root/.bun/bin; \
    mv "/tmp/bun-linux-${bun_arch}/bun" /root/.bun/bin/bun; \
    chmod +x /root/.bun/bin/bun; \
    rm -rf "/tmp/${bun_zip}" /tmp/SHASUMS256.txt "/tmp/bun-linux-${bun_arch}"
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
ENV PATH="/src/ai-review-agent/.venv/bin:/opt/bun/bin:${PATH}"

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin hub \
    && mkdir -p /data /cache/repos /opt/bun/bin \
    && mv /root/.bun /opt/bun/install \
    && ln -s /opt/bun/install/bin/bun /opt/bun/bin/bun \
    && ln -s /opt/bun/install/bin/kodus-graph /usr/local/bin/kodus-graph \
    && chown -R hub:hub /data /cache /opt/bun /home/hub

ENV PATH="/src/ai-review-agent/.venv/bin:/opt/bun/install/bin:${PATH}"
USER hub

EXPOSE 8080
CMD ["python", "-m", "app.main"]
