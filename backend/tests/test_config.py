"""
Tests for application configuration.

Validates that the Settings model loads environment variables
correctly and provides sensible defaults.
"""

import pytest


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings should provide sensible defaults for Vertex AI and shared warm Ollama."""
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("DEFAULT_MODEL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)

    from app.config import Settings

    s = Settings(
        _env_file=None,
        PLEX_URL="http://test:32400",
        PLEX_TOKEN="abc123",
    )
    assert s.OLLAMA_BASE_URL == "http://127.0.0.1:11434"
    assert s.DEFAULT_MODEL == "gemma4:e4b"
    assert s.CLIENT_NAME == "PlexPlaylist"
    assert s.PLEX_PREFER_VERTEX is True
    assert s.GOOGLE_CLOUD_LOCATION == "global"


def test_settings_override_via_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings should pick up overridden environment variables."""
    monkeypatch.setenv("PLEX_URL", "http://custom:32400")
    monkeypatch.setenv("PLEX_TOKEN", "custom-token")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://custom-ollama:11434")
    monkeypatch.setenv("DEFAULT_MODEL", "mistral:7b")
    monkeypatch.setenv("CLIENT_NAME", "CustomClient")

    from app.config import Settings

    s = Settings()
    assert s.PLEX_URL == "http://custom:32400"
    assert s.PLEX_TOKEN == "custom-token"
    assert s.OLLAMA_BASE_URL == "http://custom-ollama:11434"
    assert s.DEFAULT_MODEL == "mistral:7b"
    assert s.CLIENT_NAME == "CustomClient"


def test_settings_database_url_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings should provide a default DATABASE_URL for SQLite."""
    monkeypatch.delenv("DATABASE_URL", raising=False)

    from app.config import Settings

    s = Settings(
        PLEX_URL="http://test:32400",
        PLEX_TOKEN="abc123",
    )
    assert "sqlite" in s.DATABASE_URL
    assert "library_cache" in s.DATABASE_URL
