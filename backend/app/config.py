"""
Application configuration via environment variables.

Uses pydantic-settings to load and validate environment variables
with sensible defaults for Docker Compose networking.
"""

from typing import Optional
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Plex configuration
    PLEX_URL: str = "http://127.0.0.1:32400"
    # LAN URL used when dispatching playback to clients — must be the address
    # reachable by all LAN devices (not 127.0.0.1). Plex clients receive this
    # address so they can stream media locally without going via plex.tv relay.
    PLEX_LAN_URL: str = "http://127.0.0.1:32400"
    # Do not hard-code tokens in source; set `PLEX_TOKEN` in .env or environment.
    PLEX_TOKEN: str = ""
    CLIENT_NAME: str = "PlexPlaylist"

    # LLM configuration — Enterprise Vertex AI (primary) + shared hot Ollama (fallback)
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    DEFAULT_MODEL: str = "gemma4:e4b"
    GOOGLE_CLOUD_PROJECT: Optional[str] = None
    GOOGLE_CLOUD_LOCATION: str = "global"
    PLEX_PREFER_VERTEX: bool = True
    PLEX_GCP_IMPERSONATE_SA: Optional[str] = None
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_MODEL: str = "gemini-3-flash-preview"

    # ADB Bridge configuration
    ADB_BRIDGE_URL: str = "http://127.0.0.1:9001"
    SHIELD_IP: str = ""  # Optional Shield IP for ADB commands (e.g., 192.168.1.100)

    # Keep-alive configuration (prevent device from sleeping during playback)
    KEEP_ALIVE_ENABLED: bool = True
    KEEP_ALIVE_DURATION_MINUTES: int = 90
    KEEP_ALIVE_INTERVAL_MINUTES: int = 10

    # Database configuration
    DATABASE_URL: str = "sqlite+aiosqlite:///db/library_cache.db"

    # Tracing configuration
    TRACE_ID_LENGTH: int = 8

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": True,
        "extra": "ignore",  # Ignore unknown environment variables
    }


# Singleton settings instance
settings = Settings()
