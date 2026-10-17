from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Environment-driven settings for the reusable Ollama bridge."""

    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "gemma:latest"
    OLLAMA_TEMPERATURE: float = 0.0

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": True,
        "extra": "ignore",
    }


settings = Settings()
