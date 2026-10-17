"""
Universal LLM client for Gemini and Ollama fallback.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

try:
    from google import genai as _google_genai
    _GEMINI_AVAILABLE = True
except ImportError:
    _google_genai = None  # type: ignore[assignment]
    _GEMINI_AVAILABLE = False

from ollama import AsyncClient as OllamaAsyncClient

from app.config import settings

logger = logging.getLogger(__name__)


class LLMClient:
    """Unified client for interacting with Gemini (primary) and Ollama (fallback)."""

    def __init__(self):
        self.use_gemini = bool(settings.GEMINI_API_KEY) and _GEMINI_AVAILABLE
        self.gemini_client = None
        self.ollama_client = OllamaAsyncClient(host=settings.OLLAMA_BASE_URL)

        if self.use_gemini:
            try:
                self.gemini_client = _google_genai.Client(api_key=settings.GEMINI_API_KEY)
                logger.info(f"Initialized Gemini client with model: {settings.GEMINI_MODEL}")
            except Exception as e:
                logger.error(f"Failed to initialize Gemini client: {e}. Falling back to Ollama.")
                self.use_gemini = False
        elif settings.GEMINI_API_KEY and not _GEMINI_AVAILABLE:
            logger.warning(
                "GEMINI_API_KEY is set but google-generativeai is not installed. "
                "Falling back to Ollama."
            )

    async def generate_structured(
        self, 
        system_prompt: str, 
        user_prompt: str, 
        schema: dict[str, Any],
        temperature: float = 0.0
    ) -> dict[str, Any]:
        """Generate structured JSON output from LLM."""
        
        if self.use_gemini:
            try:
                # Combine system and user prompts for Gemini
                combined_prompt = f"{system_prompt}\n\nUser Request: {user_prompt}"
                
                response = self.gemini_client.models.generate_content(
                    model=settings.GEMINI_MODEL,
                    contents=combined_prompt,
                    config={
                        "response_mime_type": "application/json",
                        "temperature": temperature,
                    }
                )
                
                # Parse JSON response
                return json.loads(response.text)
                
            except Exception as e:
                logger.error(f"Gemini generation failed: {e}. Falling back to Ollama.")
                # Fall through to Ollama fallback
        
        # Ollama Fallback
        try:
            response = await self.ollama_client.chat(
                model=settings.DEFAULT_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                format=schema,
                options={"temperature": temperature},
            )
            return json.loads(response.message.content)
        except Exception as e:
            logger.error(f"Ollama generation failed: {e}")
            raise RuntimeError(f"All LLM providers failed: {e}")

# Global instance
llm = LLMClient()
