"""FastAPI application factory. Run with ``uvicorn repomind.main:create_app --factory``."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from repomind import __version__
from repomind.api import health, repositories
from repomind.core.config import Settings, get_settings
from repomind.generation.ollama import OllamaClient
from repomind.indexing.service import IndexService
from repomind.ingestion.service import ImportService
from repomind.storage.database import Database
from repomind.storage.repositories import RepositoryStore
from repomind.storage.vectors import VectorStore


def create_app(
    settings: Settings | None = None,
    ollama_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Build the application. ``ollama_transport`` lets tests replace the network."""
    config = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = Database(config.database_path)
        database.migrate()
        store = RepositoryStore(database)
        app.state.store = store
        app.state.importer = ImportService(store, config.max_file_bytes)
        # trust_env=False keeps proxy variables from routing local traffic elsewhere.
        async with httpx.AsyncClient(
            base_url=str(config.ollama_base_url),
            timeout=config.ollama_timeout_seconds,
            transport=ollama_transport,
            trust_env=False,
        ) as http:
            app.state.settings = config
            ollama = OllamaClient(http)
            vectors = VectorStore(config.vector_path)
            indexer = IndexService(
                store,
                vectors,
                ollama,
                config.embedding_model,
                config.embedding_timeout_seconds,
            )
            app.state.ollama = ollama
            app.state.indexer = indexer
            try:
                yield
            finally:
                await indexer.close()
                vectors.close()

    app = FastAPI(title="RepoMind API", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type"],
    )
    # Stops websites from reaching this API by pointing their own domain at 127.0.0.1.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.include_router(health.router)
    app.include_router(repositories.router)
    return app
