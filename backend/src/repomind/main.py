"""FastAPI application factory. Run with ``uvicorn repomind.main:create_app --factory``."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from repomind import __version__
from repomind.api import health
from repomind.core.config import Settings, get_settings
from repomind.generation.ollama import OllamaClient


def create_app(
    settings: Settings | None = None,
    ollama_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Build the application. ``ollama_transport`` lets tests replace the network."""
    config = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # trust_env=False keeps proxy variables from routing local traffic elsewhere.
        async with httpx.AsyncClient(
            base_url=str(config.ollama_base_url),
            timeout=config.ollama_timeout_seconds,
            transport=ollama_transport,
            trust_env=False,
        ) as http:
            app.state.settings = config
            app.state.ollama = OllamaClient(http)
            yield

    app = FastAPI(title="RepoMind API", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type"],
    )
    app.include_router(health.router)
    return app
