from __future__ import annotations

from pathlib import Path

from cryptography.fernet import Fernet

from app.setup_cli import apply_setup, parse_env_file


def _example(root: Path) -> None:
    (root / ".env.example").write_text(
        "\n".join(
            [
                "TOKEN_ENC_KEY=",
                "ADMIN_TOKEN=",
                "SESSION_SECRET=",
                "REDIS_PASSWORD=change-me-redis",
                "REDIS_URL=redis://:change-me-redis@redis:6379/0",
                "DATABASE_URL=sqlite:////data/agent.db",
                "DATA_DIR=/data",
                "REPO_CACHE_DIR=/cache/repos",
                "DEEPSEEK_API_KEY=",
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_local_noninteractive_creates_secrets(tmp_path, monkeypatch):
    _example(tmp_path)
    monkeypatch.setattr("app.setup_cli.check_redis", lambda _url: True)
    result = apply_setup(tmp_path, mode="local", non_interactive=True)
    values = parse_env_file(tmp_path / ".env")
    assert result.created is True
    Fernet(values["TOKEN_ENC_KEY"].encode())
    assert values["ADMIN_TOKEN"]
    assert values["SESSION_SECRET"]
    assert values["DATA_DIR"] == "data"
    assert values["REDIS_URL"] == "redis://127.0.0.1:6379/0"
    assert values["DATABASE_URL"] == "sqlite:///data/agent.db"


def test_noninteractive_keeps_existing_secret(tmp_path, monkeypatch):
    _example(tmp_path)
    monkeypatch.setattr("app.setup_cli.check_redis", lambda _url: True)
    first = apply_setup(tmp_path, mode="local", non_interactive=True)
    original = parse_env_file(tmp_path / ".env")["TOKEN_ENC_KEY"]
    second = apply_setup(tmp_path, mode="local", non_interactive=True)
    assert first.created is True
    assert second.created is False
    assert parse_env_file(tmp_path / ".env")["TOKEN_ENC_KEY"] == original


def test_fills_missing_session_secret(tmp_path, monkeypatch):
    _example(tmp_path)
    (tmp_path / ".env").write_text("TOKEN_ENC_KEY=keep-me\nADMIN_TOKEN=keep-admin\n", encoding="utf-8")
    monkeypatch.setattr("app.setup_cli.check_redis", lambda _url: True)
    apply_setup(tmp_path, mode="local", non_interactive=True)
    values = parse_env_file(tmp_path / ".env")
    assert values["TOKEN_ENC_KEY"] == "keep-me"
    assert values["ADMIN_TOKEN"] == "keep-admin"
    assert values["SESSION_SECRET"]


def test_docker_mode_sets_compose_paths(tmp_path, monkeypatch):
    _example(tmp_path)
    monkeypatch.setattr("app.setup_cli.check_redis", lambda _url: True)
    apply_setup(tmp_path, mode="docker", non_interactive=True)
    values = parse_env_file(tmp_path / ".env")
    assert values["DATA_DIR"] == "/data"
    assert values["DATABASE_URL"] == "sqlite:////data/agent.db"
    assert values["REDIS_PASSWORD"]
    assert values["REDIS_PASSWORD"] != "change-me-redis"
    assert values["REDIS_URL"] == f"redis://:{values['REDIS_PASSWORD']}@redis:6379/0"


def test_redis_failure_still_succeeds_with_guidance(tmp_path, monkeypatch, capsys):
    _example(tmp_path)
    monkeypatch.setattr("app.setup_cli.check_redis", lambda _url: False)
    result = apply_setup(tmp_path, mode="local", non_interactive=True)
    captured = capsys.readouterr()
    assert result.redis_ok is False
    assert (tmp_path / ".env").is_file()
    assert "Redis" in captured.out
    assert "127.0.0.1:6379" in captured.out


def test_existing_comments_are_preserved(tmp_path, monkeypatch):
    _example(tmp_path)
    (tmp_path / ".env").write_text(
        "# keep this comment\nTOKEN_ENC_KEY=keep-me\nADMIN_TOKEN=keep-admin\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("app.setup_cli.check_redis", lambda _url: True)
    apply_setup(tmp_path, mode="local", non_interactive=True)
    text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "# keep this comment" in text
    assert "TOKEN_ENC_KEY=keep-me" in text
    assert "SESSION_SECRET=" in text
