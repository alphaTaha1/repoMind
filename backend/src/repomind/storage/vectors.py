"""Vector storage in an embedded ChromaDB database."""

from collections.abc import Sequence
from itertools import batched
from pathlib import Path
from threading import Lock
from typing import cast

import chromadb
from chromadb.api import ClientAPI
from chromadb.api.client import Client
from chromadb.api.types import Embeddings
from chromadb.config import Settings

_BATCH_SIZE = 1000


class VectorStore:
    """Vectors of one embedding model at a time, identified by chunk keys.

    All vectors can be computed again from SQLite, so nothing here is worth migrating.
    The lock makes ``close`` wait for an operation that is still running in a thread.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._client: ClientAPI | None = None
        self._closed = False
        self._lock = Lock()

    def select_collection(self, name: str) -> None:
        """Use the collection ``name`` and delete those of other embedding models."""
        with self._lock:
            client = self._open()
            for collection in client.list_collections():
                if collection.name != name:
                    client.delete_collection(collection.name)
            client.get_or_create_collection(
                name, embedding_function=None, configuration={"hnsw": {"space": "cosine"}}
            )

    def list_keys(self, repository_id: int) -> set[str]:
        with self._lock:
            collection = self._collection()
            if collection is None:
                return set()
            return set(collection.get(where={"repository_id": repository_id}, include=[])["ids"])

    def save(
        self, repository_id: int, keys: Sequence[str], vectors: Sequence[Sequence[float]]
    ) -> None:
        with self._lock:
            collection = self._collection()
            if collection is None:
                raise RuntimeError("select_collection must be called before save")
            collection.upsert(
                ids=list(keys),
                embeddings=cast(Embeddings, vectors),
                metadatas=[{"repository_id": repository_id} for _ in keys],
            )

    def delete(self, keys: Sequence[str]) -> None:
        with self._lock:
            collection = self._collection()
            if collection is not None:
                for batch in batched(keys, _BATCH_SIZE):
                    collection.delete(ids=list(batch))

    def close(self) -> None:
        with self._lock:
            self._closed = True
            # The interface returned by PersistentClient does not declare close.
            if isinstance(self._client, Client):
                self._client.close()
            self._client = None

    def _open(self) -> ClientAPI:
        if self._closed:
            raise RuntimeError("The vector store is closed")
        if self._client is None:
            self._path.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(
                path=self._path, settings=Settings(anonymized_telemetry=False)
            )
        return self._client

    def _collection(self) -> chromadb.Collection | None:
        client = self._open()
        collections = client.list_collections()
        if not collections:
            return None
        return client.get_collection(collections[0].name, embedding_function=None)
