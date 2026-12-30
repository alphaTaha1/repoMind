"""Health endpoint: reports whether the API and its local AI dependencies are usable."""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from repomind import __version__
from repomind.core.config import Settings
from repomind.generation.ollama import OllamaClient, OllamaError, normalise_model_name

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["health"])


class OllamaHealth(BaseModel):
    reachable: bool
    missing_models: list[str]
    error: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    ollama: OllamaHealth


def get_ollama(request: Request) -> OllamaClient:
    client: OllamaClient = request.app.state.ollama
    return client


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


@router.get("/health")
async def health(
    ollama: Annotated[OllamaClient, Depends(get_ollama)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> HealthResponse:
    """Return 200 whenever the API runs; ``degraded`` means AI features cannot work yet."""
    required = [settings.generation_model, settings.embedding_model]
    try:
        installed = await ollama.list_models()
    except OllamaError as exc:
        logger.warning("Ollama health check failed: %s", exc)
        state = OllamaHealth(reachable=False, missing_models=[], error=str(exc))
    else:
        missing = [name for name in required if normalise_model_name(name) not in installed]
        state = OllamaHealth(reachable=True, missing_models=missing)

    ready = state.reachable and not state.missing_models
    return HealthResponse(status="ok" if ready else "degraded", version=__version__, ollama=state)
