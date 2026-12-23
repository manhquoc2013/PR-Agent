from __future__ import annotations

from app.settings import load_settings


def test_load_settings_reads_missing_keys_from_dotenv(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("TOKEN_ENC_KEY=from-file-key\nADMIN_TOKEN=from-file-admin\n", encoding="utf-8")
    monkeypatch.delenv("TOKEN_ENC_KEY", raising=False)
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.setattr("app.settings.ENV_FILE", env_file)
    settings = load_settings()
    assert settings.token_enc_key == "from-file-key"
    assert settings.admin_token == "from-file-admin"


def test_environment_overrides_dotenv(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("TOKEN_ENC_KEY=from-file-key\n", encoding="utf-8")
    monkeypatch.setenv("TOKEN_ENC_KEY", "from-process")
    monkeypatch.setattr("app.settings.ENV_FILE", env_file)
    assert load_settings().token_enc_key == "from-process"
