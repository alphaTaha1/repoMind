"""Keep the vector index in step with the chunks in SQLite.

SQLite is the source of truth. A chunk counts as indexed when a vector with its key exists,
so there is no separate marker that could be wrong after a crash: whatever an interrupted run
did not finish is simply still missing, and the next run adds it.
"""

import asyncio
import hashlib
import logging
from dataclasses import dataclass, field
from itertools import batched

from repomind.core.models import IndexFailure, IndexState, IndexStatus, StoredChunk
from repomind.generation.ollama import (
    InputTooLongError,
    OllamaClient,
    OllamaError,
    normalise_model_name,
)
from repomind.storage.repositories import RepositoryStore
from repomind.storage.vectors import VectorStore

logger = logging.getLogger(__name__)

# Increase this whenever the text given to the embedding model changes.
EMBEDDING_FORMAT = 1
# Small enough for frequent progress and cancellation; larger batches were not much faster.
BATCH_SIZE = 16
# nomic-embed-text is trained to receive this prefix for texts that will be searched.
_DOCUMENT_PREFIX = "search_document: "


class ImportRequiredError(Exception):
    """The stored chunks come from an older version of RepoMind."""


@dataclass(slots=True)
class _Run:
    task: asyncio.Task[None] | None = None
    failures: dict[str, IndexFailure] = field(default_factory=dict)
    error: str | None = None


class IndexService:
    def __init__(
        self,
        store: RepositoryStore,
        vectors: VectorStore,
        ollama: OllamaClient,
        model: str,
        timeout_seconds: float,
    ) -> None:
        self._store = store
        self._vectors = vectors
        self._ollama = ollama
        self._model = model
        self._timeout_seconds = timeout_seconds
        self._runs: dict[int, _Run] = {}
        # Repositories are indexed one after another, because they share one GPU.
        self._lock = asyncio.Lock()

    async def start(self, repository_id: int) -> None:
        """Index in the background. A run that is already active continues."""
        if await asyncio.to_thread(self._store.has_unparsed_files, repository_id):
            raise ImportRequiredError("Import this repository again before indexing it")
        run = self._runs.get(repository_id)
        if run is not None and run.task is not None and not run.task.done():
            return
        run = _Run()
        self._runs[repository_id] = run
        run.task = asyncio.create_task(self._execute(repository_id, run))

    async def status(self, repository_id: int) -> IndexStatus:
        run = self._runs.get(repository_id, _Run())
        # Read before counting, so a run that ends meanwhile is not reported as incomplete.
        running = run.task is not None and not run.task.done()
        keys = set(await asyncio.to_thread(self._store.list_chunk_keys, repository_id))
        indexed = keys & await asyncio.to_thread(self._vectors.list_keys, repository_id)
        if running:
            state = IndexState.RUNNING
        elif run.error is not None:
            state = IndexState.FAILED
        elif len(indexed) == len(keys):
            state = IndexState.COMPLETE
        else:
            state = IndexState.INCOMPLETE
        failures = [failure for key, failure in run.failures.items() if key in keys]
        return IndexStatus(state, len(keys), len(indexed), failures, run.error)

    async def close(self) -> None:
        """Cancel active runs. The next run continues where they stopped."""
        tasks = [run.task for run in self._runs.values() if run.task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _execute(self, repository_id: int, run: _Run) -> None:
        try:
            async with self._lock:
                await self._synchronise(repository_id, run)
        except OllamaError as exc:
            run.error = str(exc)
            logger.warning("Indexing repository %s stopped: %s", repository_id, exc)
        except Exception as exc:
            run.error = f"Indexing stopped because of an internal error ({type(exc).__name__})"
            logger.exception("Indexing repository %s failed", repository_id)

    async def _synchronise(self, repository_id: int, run: _Run) -> None:
        collection = await self._collection_name()
        await asyncio.to_thread(self._vectors.select_collection, collection)
        # Repeats because an import can change the chunks while this is running.
        while True:
            keys = await asyncio.to_thread(self._store.list_chunk_keys, repository_id)
            indexed = await asyncio.to_thread(self._vectors.list_keys, repository_id)
            outdated = indexed.difference(keys)
            if outdated:
                await asyncio.to_thread(self._vectors.delete, list(outdated))
            missing = [key for key in keys if key not in indexed and key not in run.failures]
            if not missing:
                return
            for batch in batched(missing, BATCH_SIZE):
                chunks = await asyncio.to_thread(self._store.get_chunks, batch)
                await self._index(repository_id, chunks, run)

    async def _collection_name(self) -> str:
        """Name the collection after everything that influences the vectors."""
        models = await self._ollama.list_models()
        digest = models.get(normalise_model_name(self._model))
        if digest is None:
            raise OllamaError(
                f"The model {self._model} is not installed. Run: ollama pull {self._model}"
            )
        identity = f"{EMBEDDING_FORMAT}:{self._model}:{digest}"
        return "chunks-" + hashlib.sha256(identity.encode()).hexdigest()[:32]

    async def _index(self, repository_id: int, chunks: list[StoredChunk], run: _Run) -> None:
        if not chunks:
            return
        try:
            vectors = await self._embed([_describe(chunk) for chunk in chunks])
        except InputTooLongError:
            if len(chunks) > 1:
                for chunk in chunks:
                    await self._index(repository_id, [chunk], run)
                return
            try:
                # Without its description, even very dense code normally fits.
                vectors = await self._embed([_DOCUMENT_PREFIX + chunks[0].content])
            except InputTooLongError as exc:
                failure = IndexFailure(chunks[0].path, chunks[0].start_line, str(exc))
                run.failures[chunks[0].key] = failure
                logger.warning("Not indexed: %s:%s (%s)", failure.path, failure.start_line, exc)
                return
        keys = [chunk.key for chunk in chunks]
        await asyncio.to_thread(self._vectors.save, repository_id, keys, vectors)

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        return await self._ollama.embed(self._model, texts, self._timeout_seconds)


def _describe(chunk: StoredChunk) -> str:
    """Give the model the names around the code, which often answer "where is ..."."""
    heading = f"{chunk.path} {chunk.symbol}" if chunk.symbol else chunk.path
    return f"{_DOCUMENT_PREFIX}{heading}\n{chunk.content}"
