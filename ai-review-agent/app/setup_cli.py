"""Create or fill ai-review-agent/.env for local or Docker Compose."""

from __future__ import annotations

import argparse
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from cryptography.fernet import Fernet
from redis import Redis

HUB_ROOT = Path(__file__).resolve().parents[1]
ENV_NAME = ".env"
EXAMPLE_NAME = ".env.example"
PLACEHOLDER_VALUES = frozenset({"", "change-me-redis"})
GENERATED_SECRET_KEYS = ("TOKEN_ENC_KEY", "ADMIN_TOKEN", "SESSION_SECRET")
REDIS_CONNECT_TIMEOUT_SECONDS = 2
TOKEN_BYTES = 32

LOCAL_DEFAULTS = {
    "DATA_DIR": "data",
    "REPO_CACHE_DIR": "data/cache",
    "DATABASE_URL": "sqlite:///data/agent.db",
    "REDIS_URL": "redis://127.0.0.1:6379/0",
}
DOCKER_DEFAULTS = {
    "DATA_DIR": "/data",
    "REPO_CACHE_DIR": "/cache/repos",
    "DATABASE_URL": "sqlite:////data/agent.db",
}


@dataclass(frozen=True)
class SetupResult:
    created: bool
    redis_ok: bool
    env_path: Path


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def _needs_fill(value: str | None) -> bool:
    return value is None or value.strip() in PLACEHOLDER_VALUES


def _mode_defaults(mode: str, redis_password: str) -> dict[str, str]:
    if mode == "local":
        return dict(LOCAL_DEFAULTS)
    password = redis_password or secrets.token_urlsafe(TOKEN_BYTES)
    defaults = dict(DOCKER_DEFAULTS)
    defaults["REDIS_PASSWORD"] = password
    defaults["REDIS_URL"] = f"redis://:{password}@redis:6379/0"
    return defaults


def _generated_secrets() -> dict[str, str]:
    return {
        "TOKEN_ENC_KEY": Fernet.generate_key().decode(),
        "ADMIN_TOKEN": secrets.token_urlsafe(TOKEN_BYTES),
        "SESSION_SECRET": secrets.token_urlsafe(TOKEN_BYTES),
    }


def _merge_existing_env(original: str, values: dict[str, str]) -> str:
    seen: set[str] = set()
    lines: list[str] = []
    for raw_line in original.splitlines():
        stripped = raw_line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            seen.add(key)
            lines.append(f"{key}={values.get(key, '')}")
        else:
            lines.append(raw_line)
    for key, value in values.items():
        if key not in seen:
            lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def _render_env(example_text: str, values: dict[str, str]) -> str:
    seen: set[str] = set()
    lines: list[str] = []
    for raw_line in example_text.splitlines():
        stripped = raw_line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            seen.add(key)
            lines.append(f"{key}={values.get(key, '')}")
        else:
            lines.append(raw_line)
    for key, value in values.items():
        if key not in seen:
            lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def check_redis(redis_url: str) -> bool:
    try:
        client = Redis.from_url(redis_url, socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS)
        return bool(client.ping())
    except Exception:
        return False


def _redis_guidance(mode: str, redis_url: str) -> str:
    parsed = urlparse(redis_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 6379
    if mode == "docker":
        return (
            f"Redis is not reachable at {host}:{port}. "
            "Start Compose with: docker compose up --build"
        )
    return (
        f"Redis is not reachable at {host}:{port}. "
        "Start a local Redis on 127.0.0.1:6379, or use Docker Compose."
    )


def apply_setup(root: Path, *, mode: str, non_interactive: bool = True) -> SetupResult:
    if mode not in {"local", "docker"}:
        raise ValueError("mode must be local or docker")
    example_path = root / EXAMPLE_NAME
    env_path = root / ENV_NAME
    if not example_path.is_file():
        raise FileNotFoundError(f"{EXAMPLE_NAME} is required")
    created = not env_path.is_file()
    current = parse_env_file(env_path) if not created else parse_env_file(example_path)
    example_text = example_path.read_text(encoding="utf-8")
    values = dict(current)
    generated = _generated_secrets()
    for key in GENERATED_SECRET_KEYS:
        if _needs_fill(values.get(key)):
            values[key] = generated[key]
    redis_password = values.get("REDIS_PASSWORD", "")
    if mode == "docker" and _needs_fill(redis_password):
        redis_password = secrets.token_urlsafe(TOKEN_BYTES)
        values["REDIS_PASSWORD"] = redis_password
    for key, default in _mode_defaults(mode, values.get("REDIS_PASSWORD", "")).items():
        if created or _needs_fill(values.get(key)):
            values[key] = default
    if created:
        env_path.write_text(_render_env(example_text, values), encoding="utf-8")
    else:
        env_path.write_text(_merge_existing_env(env_path.read_text(encoding="utf-8"), values), encoding="utf-8")
    redis_ok = check_redis(values.get("REDIS_URL", ""))
    print(f"Wrote {env_path}")
    print("Generated missing secrets." if created else "Filled missing keys and kept existing values.")
    if redis_ok:
        print("Redis is reachable.")
    else:
        print(_redis_guidance(mode, values.get("REDIS_URL", "")))
    if mode == "local":
        print("Next: uv run ai-review-agent")
        print("Then open http://127.0.0.1:8080/setup")
    else:
        print("Next: docker compose up --build")
        print("Then open http://127.0.0.1:8080/setup")
    return SetupResult(created=created, redis_ok=redis_ok, env_path=env_path)


def _confirm_overwrite(key: str) -> bool:
    answer = input(f"{key} is already set. Replace it? [y/N] ").strip().lower()
    return answer in {"y", "yes"}


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create or fill the hub .env file.")
    parser.add_argument("--mode", choices=("local", "docker"))
    parser.add_argument("--non-interactive", action="store_true")
    parser.add_argument("--root", type=Path, default=HUB_ROOT)
    args = parser.parse_args(argv)
    mode = args.mode
    if not mode:
        if args.non_interactive:
            print("--mode is required with --non-interactive", file=sys.stderr)
            return 2
        raw = input("Run mode [local/docker]: ").strip().lower()
        if raw not in {"local", "docker"}:
            print("Mode must be local or docker.", file=sys.stderr)
            return 2
        mode = raw
    root = args.root.resolve()
    env_path = root / ENV_NAME
    if env_path.is_file() and not args.non_interactive:
        current = parse_env_file(env_path)
        for key, value in current.items():
            if value and not _needs_fill(value) and key in GENERATED_SECRET_KEYS:
                if _confirm_overwrite(key):
                    current[key] = ""
        # Empty confirmed keys so apply_setup regenerates them.
        example_path = root / EXAMPLE_NAME
        if example_path.is_file():
            env_path.write_text(_render_env(example_path.read_text(encoding="utf-8"), current), encoding="utf-8")
    apply_setup(root, mode=mode, non_interactive=args.non_interactive)
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
