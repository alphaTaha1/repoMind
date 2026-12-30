"""Import local repositories and inspect the result."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from repomind.core.models import (
    FileOutline,
    ImportedFile,
    ImportReport,
    IndexStatus,
    Repository,
    SkippedPath,
)
from repomind.indexing.service import ImportRequiredError, IndexService
from repomind.ingestion.service import ImportService, InvalidRepositoryPathError
from repomind.storage.repositories import RepositoryStore

router = APIRouter(prefix="/api/repositories", tags=["repositories"])


class ImportRequest(BaseModel):
    path: str = Field(min_length=1, description="Absolute path of a folder on this machine")


def get_store(request: Request) -> RepositoryStore:
    store: RepositoryStore = request.app.state.store
    return store


def get_importer(request: Request) -> ImportService:
    importer: ImportService = request.app.state.importer
    return importer


def get_indexer(request: Request) -> IndexService:
    indexer: IndexService = request.app.state.indexer
    return indexer


Store = Annotated[RepositoryStore, Depends(get_store)]
Indexer = Annotated[IndexService, Depends(get_indexer)]
Limit = Annotated[int, Query(ge=1, le=1000)]
Offset = Annotated[int, Query(ge=0, le=2**62)]


def get_repository(repository_id: int, store: Store) -> Repository:
    # SQLite integers have 64 bits; larger numbers cannot be valid ids.
    repository = store.get_repository(repository_id) if abs(repository_id) < 2**63 else None
    if repository is None:
        raise HTTPException(404, "Repository not found")
    return repository


ExistingRepository = Annotated[Repository, Depends(get_repository)]


# These are plain functions so that FastAPI runs their blocking work in a thread.
@router.post("")
def import_repository(
    body: ImportRequest, importer: Annotated[ImportService, Depends(get_importer)]
) -> ImportReport:
    """Import a folder, or update it if it was imported before."""
    try:
        return importer.import_repository(body.path)
    except InvalidRepositoryPathError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("")
def list_repositories(store: Store) -> list[Repository]:
    return store.list_repositories()


@router.get("/{repository_id}/files")
def list_files(
    repository: ExistingRepository, store: Store, limit: Limit = 200, offset: Offset = 0
) -> list[ImportedFile]:
    return store.list_files(repository.id, limit, offset)


@router.get("/{repository_id}/outline")
def get_outline(repository: ExistingRepository, store: Store, path: str) -> FileOutline:
    """Show the symbols and chunks of one file. ``path`` is relative to the repository."""
    outline = store.get_outline(repository.id, path)
    if outline is None:
        raise HTTPException(404, "File not found in this repository")
    return outline


@router.get("/{repository_id}/skipped")
def list_skipped(
    repository: ExistingRepository, store: Store, limit: Limit = 200, offset: Offset = 0
) -> list[SkippedPath]:
    """List what the latest import left out, and why."""
    return store.list_skipped(repository.id, limit, offset)


@router.post("/{repository_id}/index", status_code=202)
async def start_indexing(repository: ExistingRepository, indexer: Indexer) -> IndexStatus:
    """Embed new and changed chunks in the background. Does nothing if already running."""
    try:
        await indexer.start(repository.id)
    except ImportRequiredError as exc:
        raise HTTPException(409, str(exc)) from exc
    return await indexer.status(repository.id)


@router.get("/{repository_id}/index")
async def get_index_status(repository: ExistingRepository, indexer: Indexer) -> IndexStatus:
    return await indexer.status(repository.id)
