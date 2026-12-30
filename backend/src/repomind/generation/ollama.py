"""Minimal client for the local Ollama server."""

import httpx
from pydantic import BaseModel, ValidationError


class OllamaError(Exception):
    """Ollama could not be reached or returned an unusable response."""


class _Model(BaseModel):
    name: str


class _TagsResponse(BaseModel):
    models: list[_Model]


def normalise_model_name(name: str) -> str:
    """Ollama treats a name without a tag as ``:latest``."""
    return name if ":" in name else f"{name}:latest"


class OllamaClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def list_models(self) -> set[str]:
        """Return the names of installed models, or raise :class:`OllamaError`."""
        try:
            response = await self._http.get("/api/tags")
            response.raise_for_status()
            tags = _TagsResponse.model_validate_json(response.content)
        except httpx.HTTPStatusError as exc:
            raise OllamaError(f"Ollama returned HTTP {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Cannot reach Ollama ({type(exc).__name__})") from exc
        except ValidationError as exc:
            raise OllamaError("Ollama returned an unexpected response") from exc
        return {model.name for model in tags.models}
