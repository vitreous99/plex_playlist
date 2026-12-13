"""Unit tests for the Vertex AI + Ollama async LLM gateway (llm_gateway.py)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import Settings
from app.services.llm_gateway import LLMClient, _resolve_vertex_credentials


def test_resolve_vertex_credentials_wraps_impersonation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Impersonated credentials wrapper is applied when PLEX_GCP_IMPERSONATE_SA is set."""
    source_creds = MagicMock(spec=["quota_project_id"])
    source_creds.quota_project_id = None
    wrapped_creds = MagicMock()
    wrapped_creds.service_account_email = "nyx-431@runtime-proj.iam.gserviceaccount.com"

    with patch("google.auth.default", return_value=(source_creds, None)), patch(
        "google.auth.impersonated_credentials.Credentials",
        return_value=wrapped_creds,
    ) as mock_imp:
        creds, proj = _resolve_vertex_credentials(
            "runtime-proj",
            "nyx-431@runtime-proj.iam.gserviceaccount.com",
        )

    assert proj == "runtime-proj"
    assert creds is wrapped_creds
    mock_imp.assert_called_once()
    assert (
        mock_imp.call_args.kwargs["target_principal"]
        == "nyx-431@runtime-proj.iam.gserviceaccount.com"
    )


def test_vertex_mode_initializes_vertex_client_and_ignores_api_key() -> None:
    """When PLEX_PREFER_VERTEX=True and project is set, Client uses vertexai=True."""
    cfg = Settings(
        _env_file=None,
        GOOGLE_CLOUD_PROJECT="runtime-proj",
        GOOGLE_CLOUD_LOCATION="global",
        PLEX_PREFER_VERTEX=True,
        GEMINI_API_KEY="AIzaShouldNotBeUsed",
        GEMINI_MODEL="gemini-3-flash-preview",
    )
    fake_creds = MagicMock()

    with patch(
        "app.services.llm_gateway._resolve_vertex_credentials",
        return_value=(fake_creds, "runtime-proj"),
    ), patch("app.services.llm_gateway._google_genai.Client") as mock_client_cls:
        gateway = LLMClient(cfg=cfg)

    assert gateway.use_gemini is True
    kwargs = mock_client_cls.call_args.kwargs
    assert kwargs["vertexai"] is True
    assert kwargs["project"] == "runtime-proj"
    assert kwargs["location"] == "global"
    assert kwargs["credentials"] is fake_creds
    assert "api_key" not in kwargs


def test_prefer_vertex_without_project_falls_back_to_ollama_not_ai_studio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When PLEX_PREFER_VERTEX=True and no GCP project exists, AI Studio is NOT called."""
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    cfg = Settings(
        _env_file=None,
        GOOGLE_CLOUD_PROJECT=None,
        PLEX_PREFER_VERTEX=True,
        GEMINI_API_KEY="AIzaShouldBeBlocked",
    )

    with patch(
        "app.services.llm_gateway._resolve_vertex_credentials",
        return_value=(None, None),
    ), patch("app.services.llm_gateway._google_genai.Client") as mock_client_cls:
        gateway = LLMClient(cfg=cfg)

    assert gateway.use_gemini is False
    mock_client_cls.assert_not_called()


@pytest.mark.asyncio
async def test_generate_structured_uses_async_aio_and_system_instruction() -> None:
    """generate_structured awaits client.aio.models.generate_content with system_instruction."""
    cfg = Settings(
        _env_file=None,
        GOOGLE_CLOUD_PROJECT="runtime-proj",
        PLEX_PREFER_VERTEX=True,
        GEMINI_MODEL="models/gemini-3-flash-preview",
    )
    mock_client = MagicMock()
    mock_client.vertexai = True
    mock_client.aio.models.generate_content = AsyncMock(
        return_value=SimpleNamespace(text='{"mood": "chill", "tempo": "slow"}')
    )

    with patch(
        "app.services.llm_gateway._resolve_vertex_credentials",
        return_value=(MagicMock(), "runtime-proj"),
    ), patch(
        "app.services.llm_gateway._google_genai.Client", return_value=mock_client
    ):
        gateway = LLMClient(cfg=cfg)
        result = await gateway.generate_structured(
            system_prompt="STATIC SYSTEM INSTRUCTIONS",
            user_prompt="rainy jazz",
            schema={"type": "object"},
            temperature=0.1,
        )

    assert result == {"mood": "chill", "tempo": "slow"}
    mock_client.aio.models.generate_content.assert_awaited_once()
    call_kwargs = mock_client.aio.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-3-flash-preview"
    assert call_kwargs["contents"] == "User Request: rainy jazz"
    gen_cfg = call_kwargs["config"]
    sys_instr = (
        gen_cfg.system_instruction
        if hasattr(gen_cfg, "system_instruction")
        else gen_cfg["system_instruction"]
    )
    assert sys_instr == "STATIC SYSTEM INSTRUCTIONS"
