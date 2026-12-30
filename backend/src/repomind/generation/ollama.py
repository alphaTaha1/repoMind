"""Minimal client for the local Ollama server."""

import math
from collections.abc import Sequence

import httpx
from pydantic import BaseModel, ValidationError


class OllamaError(Exception):
    """Ollama could not be reached or returned an unusable response."""


class InputTooLongError(OllamaError):
    """The input does not fit into the context window of the model."""


class _Model(BaseModel):
    name: str
    digest: str
    remote_host: str | None = None
    remote_model: str | None = None


class _TagsResponse(BaseModel):
    models: list[_Model]


class _EmbedResponse(BaseModel):
    embeddings: list[list[float]]


class _ErrorResponse(BaseModel):
    error: str


def normalise_model_name(name: str) -> str:
    """Ollama treats a name without a tag as ``:latest``."""
    return name if ":" in name else f"{name}:latest"


class OllamaClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def list_models(self) -> dict[str, str]:
        """Map the names of installed models to their digests.

        Models that Ollama would forward to another server are left out.
        """
        response = await self._request("GET", "/api/tags")
        try:
            tags = _TagsResponse.model_validate_json(response.content)
        except ValidationError as exc:
            raise OllamaError("Ollama returned an unexpected response") from exc
        return {
            model.name: model.digest
            for model in tags.models
            if not model.remote_host and not model.remote_model
        }

    async def embed(
        self, model: str, texts: Sequence[str], timeout_seconds: float
    ) -> list[list[float]]:
        """Return one vector per text. Raises instead of cutting off text that is too long."""
        body = {"model": model, "input": list(texts), "truncate": False}
        response = await self._request("POST", "/api/embed", body, timeout_seconds)
        try:
            vectors = _EmbedResponse.model_validate_json(response.content).embeddings
        except ValidationError as exc:
            raise OllamaError("Ollama returned an unexpected response") from exc
        if len(vectors) != len(texts) or not all(vectors):
            raise OllamaError("Ollama did not return one embedding per text")
        if not all(math.isfinite(value) for vector in vectors for value in vector):
            raise OllamaError("Ollama returned an embedding with invalid numbers")
        return vectors

    async def _request(
        self,
        method: str,
        path: str,
        body: dict[str, object] | None = None,
        timeout_seconds: float | None = None,
    ) -> httpx.Response:
        timeout = httpx.USE_CLIENT_DEFAULT if timeout_seconds is None else timeout_seconds
        try:
            response = await self._http.request(method, path, json=body, timeout=timeout)
        except httpx.HTTPError as exc:
            raise OllamaError(f"Cannot reach Ollama ({type(exc).__name__})") from exc
        if response.is_success:
            return response
        try:
            detail = _ErrorResponse.model_validate_json(response.content).error
        except ValidationError:
            raise OllamaError(f"Ollama returned HTTP {response.status_code}") from None
        if "exceeds the context length" in detail:
            raise InputTooLongError(detail)
        raise OllamaError(f"Ollama returned HTTP {response.status_code}: {detail}")
