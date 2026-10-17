from __future__ import annotations

import json
from typing import Any

from ollama import AsyncClient

from .settings import settings


class OllamaBridge:
    """Small reusable wrapper around the Ollama async client."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
    ) -> None:
        self.base_url = base_url or settings.OLLAMA_BASE_URL
        self.model = model or settings.OLLAMA_MODEL
        self.temperature = settings.OLLAMA_TEMPERATURE if temperature is None else temperature
        self.client = AsyncClient(host=self.base_url)

    async def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        """Generate JSON output constrained by the provided schema."""
        response = await self.client.chat(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            format=schema,
            options={"temperature": self.temperature},
            keep_alive="30m",
        )
        return json.loads(response.message.content)


ollama = OllamaBridge()


async def generate_structured(
    system_prompt: str,
    user_prompt: str,
    schema: dict[str, Any],
) -> dict[str, Any]:
    """Convenience function that uses the shared singleton instance."""
    return await ollama.generate_structured(system_prompt, user_prompt, schema)
