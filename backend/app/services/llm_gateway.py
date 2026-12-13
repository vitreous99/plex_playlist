"""Universal async LLM gateway for Vertex AI Gemini (primary) and Ollama (fallback)."""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Optional, Tuple

try:
    from google import genai as _google_genai
    from google.genai import types as _genai_types

    _GEMINI_AVAILABLE = True
except ImportError:
    _google_genai = None  # type: ignore[assignment]
    _genai_types = None  # type: ignore[assignment]
    _GEMINI_AVAILABLE = False

from ollama import AsyncClient as OllamaAsyncClient

from app.config import Settings, settings

logger = logging.getLogger(__name__)


def _resolve_vertex_credentials(
    project_id: Optional[str],
    impersonate_sa: Optional[str],
) -> Tuple[Optional[Any], Optional[str]]:
    """Resolve Application Default Credentials and runtime project ID for Vertex AI.

    Supports keyless service-account impersonation via ``PLEX_GCP_IMPERSONATE_SA``
    and attaches ``quota_project_id`` for human ``authorized_user`` credentials.
    """
    effective_project: Optional[str] = (
        (project_id or "").strip()
        or os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
        or os.environ.get("GCLOUD_PROJECT", "").strip()
        or None
    )
    creds: Optional[Any] = None

    try:
        import google.auth

        creds, adc_project = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        if not effective_project and isinstance(adc_project, str) and adc_project.strip():
            effective_project = adc_project.strip()

        target_sa = (
            (impersonate_sa or "").strip()
            or os.environ.get("PLEX_GCP_IMPERSONATE_SA", "").strip()
            or os.environ.get("NYX_GCP_IMPERSONATE_SA", "").strip()
        )
        if creds is not None and target_sa:
            if getattr(creds, "service_account_email", None) != target_sa:
                from google.auth import impersonated_credentials

                creds = impersonated_credentials.Credentials(
                    source_credentials=creds,
                    target_principal=target_sa,
                    target_scopes=["https://www.googleapis.com/auth/cloud-platform"],
                    lifetime=3600,
                )

        if (
            creds is not None
            and effective_project
            and not getattr(creds, "quota_project_id", None)
            and not hasattr(creds, "service_account_email")
            and hasattr(creds, "with_quota_project")
        ):
            creds = creds.with_quota_project(effective_project)
    except Exception as exc:
        logger.debug("Vertex ADC credential resolution returned no credentials: %s", exc)

    return creds, effective_project


class LLMClient:
    """Unified async client for Vertex AI Gemini (primary) and Ollama (fallback)."""

    def __init__(self, cfg: Optional[Settings] = None) -> None:
        self._cfg = cfg or settings
        self.use_gemini: bool = False
        self.gemini_client: Optional[Any] = None
        self.ollama_client = OllamaAsyncClient(host=self._cfg.OLLAMA_BASE_URL)

        if not _GEMINI_AVAILABLE:
            if self._cfg.GOOGLE_CLOUD_PROJECT or self._cfg.GEMINI_API_KEY:
                logger.warning("google-genai is not installed; falling back to Ollama.")
            return

        if self._cfg.PLEX_PREFER_VERTEX:
            creds, project_id = _resolve_vertex_credentials(
                self._cfg.GOOGLE_CLOUD_PROJECT,
                self._cfg.PLEX_GCP_IMPERSONATE_SA,
            )
            if not project_id:
                logger.info(
                    "PLEX_PREFER_VERTEX=True and no GOOGLE_CLOUD_PROJECT configured; "
                    "using Ollama (%s).",
                    self._cfg.DEFAULT_MODEL,
                )
                return
            try:
                location = (self._cfg.GOOGLE_CLOUD_LOCATION or "global").strip() or "global"
                client_kwargs: dict[str, Any] = {
                    "vertexai": True,
                    "project": project_id,
                    "location": location,
                }
                if creds is not None:
                    client_kwargs["credentials"] = creds
                self.gemini_client = _google_genai.Client(**client_kwargs)
                self.use_gemini = True
                logger.info(
                    "Initialized Vertex AI Gemini client: project=%s location=%s model=%s",
                    project_id,
                    location,
                    self._cfg.GEMINI_MODEL,
                )
            except Exception as exc:
                logger.error(
                    "Failed to initialize Vertex AI client (%s). Falling back to Ollama.",
                    exc,
                )
                self.use_gemini = False
        elif self._cfg.GEMINI_API_KEY:
            try:
                self.gemini_client = _google_genai.Client(api_key=self._cfg.GEMINI_API_KEY)
                self.use_gemini = True
                logger.info(
                    "Initialized AI Studio fallback client [PLEX_PREFER_VERTEX=False]: model=%s",
                    self._cfg.GEMINI_MODEL,
                )
            except Exception as exc:
                logger.error(
                    "Failed to initialize AI Studio client (%s). Falling back to Ollama.",
                    exc,
                )
                self.use_gemini = False

    async def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: dict[str, Any],
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        """Generate structured JSON output asynchronously via Vertex AI or Ollama fallback."""
        if self.use_gemini and self.gemini_client is not None:
            try:
                target_model = (
                    self._cfg.GEMINI_MODEL.removeprefix("models/")
                    if getattr(self.gemini_client, "vertexai", False)
                    else self._cfg.GEMINI_MODEL
                )
                gen_config: Any = {
                    "system_instruction": system_prompt,
                    "response_mime_type": "application/json",
                    "response_json_schema": schema,
                    "temperature": temperature,
                }
                if _genai_types is not None and hasattr(
                    _genai_types, "GenerateContentConfig"
                ):
                    gen_config = _genai_types.GenerateContentConfig(**gen_config)

                response = await self.gemini_client.aio.models.generate_content(
                    model=target_model,
                    contents=f"User Request: {user_prompt}",
                    config=gen_config,
                )
                return json.loads(response.text)
            except Exception as exc:
                logger.error(
                    "Vertex AI / Gemini generation failed (%s). Falling back to Ollama.",
                    exc,
                )

        # Shared warm Ollama fallback (gemma4:e4b)
        try:
            response = await self.ollama_client.chat(
                model=self._cfg.DEFAULT_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                format=schema,
                options={"temperature": temperature},
            )
            return json.loads(response.message.content)
        except Exception as exc:
            logger.error("Ollama generation failed: %s", exc)
            raise RuntimeError(f"All LLM providers failed: {exc}") from exc


# Global singleton instance
llm = LLMClient()
