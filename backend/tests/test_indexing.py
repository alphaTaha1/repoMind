import json
import shutil
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from helpers import write
from repomind.core.config import Settings
from repomind.main import create_app
from repomind.storage.database import Database

MODEL = "nomic-embed-text:latest"


class FakeOllama:
    """Answers like Ollama and records every text it embeds successfully."""

    def __init__(self) -> None:
        self.digest = "1"
        self.installed = True
        self.max_chars = 10_000
        self.fail_after: int | None = None
        self.embedded: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            models = [{"name": MODEL, "digest": self.digest}] if self.installed else []
            return httpx.Response(200, json={"models": models})
        assert request.url.path == "/api/embed"
        texts = json.loads(request.content)["input"]
        if self.fail_after is not None and len(self.embedded) >= self.fail_after:
            raise httpx.ConnectError("refused", request=request)
        if any(len(text) > self.max_chars for text in texts):
            error = "the input length exceeds the context length"
            return httpx.Response(400, json={"error": error})
        self.embedded += texts
        vectors = [[1.0, len(text) / 100, float(len(self.embedded))] for text in texts]
        return httpx.Response(200, json={"embeddings": vectors})

    def take(self) -> list[str]:
        texts, self.embedded = self.embedded, []
        return texts


@pytest.fixture
def ollama() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    write(
        root, {"a.py": "def first(): pass\n\ndef second(): pass\n", "b.py": "def third(): pass\n"}
    )
    return root


@contextmanager
def running_app(tmp_path: Path, ollama: FakeOllama) -> Iterator[TestClient]:
    app = create_app(Settings(data_dir=tmp_path / "data"), httpx.MockTransport(ollama))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client


@pytest.fixture
def client(tmp_path: Path, ollama: FakeOllama) -> Iterator[TestClient]:
    with running_app(tmp_path, ollama) as client:
        yield client


def import_project(client: TestClient, project: Path) -> str:
    response = client.post("/api/repositories", json={"path": str(project)})
    assert response.status_code == 200
    return f"/api/repositories/{response.json()['repository']['id']}/index"


def run_index(client: TestClient, url: str) -> dict[str, Any]:
    response = client.post(url)
    assert response.status_code == 202, response.text
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        status: dict[str, Any] = client.get(url).json()
        if status["state"] != "running":
            return status
        time.sleep(0.02)
    raise AssertionError("Indexing did not finish")


def summary(status: dict[str, Any]) -> tuple[str, int, int]:
    return status["state"], status["indexed_chunks"], status["total_chunks"]


def test_indexes_everything_once(client: TestClient, project: Path, ollama: FakeOllama) -> None:
    url = import_project(client, project)
    assert summary(client.get(url).json()) == ("incomplete", 0, 3)
    assert summary(run_index(client, url)) == ("complete", 3, 3)
    assert ollama.take() == [
        "search_document: a.py first\ndef first(): pass",
        "search_document: a.py second\ndef second(): pass",
        "search_document: b.py third\ndef third(): pass",
    ]
    assert summary(run_index(client, url)) == ("complete", 3, 3)
    assert ollama.take() == []


def test_only_changed_code_is_embedded_again(
    client: TestClient, project: Path, ollama: FakeOllama
) -> None:
    url = import_project(client, project)
    run_index(client, url)
    ollama.take()

    # "second" moves down but does not change; "third" disappears.
    write(project, {"a.py": "def first(): return 1\n\n\n\ndef second(): pass\n"})
    (project / "b.py").unlink()
    import_project(client, project)
    assert summary(client.get(url).json()) == ("incomplete", 1, 2)
    assert summary(run_index(client, url)) == ("complete", 2, 2)
    assert ollama.take() == ["search_document: a.py first\ndef first(): return 1"]


def test_identical_chunks_all_get_a_vector(client: TestClient, tmp_path: Path) -> None:
    write(
        tmp_path / "same", {"a.py": "def f(): pass\n\ndef f(): pass\n", "b.py": "def f(): pass\n"}
    )
    url = import_project(client, tmp_path / "same")
    assert summary(run_index(client, url)) == ("complete", 3, 3)


def test_interrupted_run_continues(client: TestClient, tmp_path: Path, ollama: FakeOllama) -> None:
    write(tmp_path / "many", {"a.py": "\n".join(f"def f{i}(): pass" for i in range(40))})
    url = import_project(client, tmp_path / "many")
    ollama.fail_after = 16
    status = run_index(client, url)
    assert summary(status) == ("failed", 16, 40)
    assert status["error"] == "Cannot reach Ollama (ConnectError)"
    first = ollama.take()

    ollama.fail_after = None
    status = run_index(client, url)
    assert summary(status) == ("complete", 40, 40)
    assert status["error"] is None
    assert len(set(first + ollama.take())) == 40


def test_lost_vectors_are_rebuilt_after_restart(
    tmp_path: Path, project: Path, ollama: FakeOllama
) -> None:
    with running_app(tmp_path, ollama) as client:
        run_index(client, import_project(client, project))
    with running_app(tmp_path, ollama) as client:
        url = import_project(client, project)
        assert summary(client.get(url).json()) == ("complete", 3, 3)
    shutil.move(tmp_path / "data" / "chroma", tmp_path / "moved")
    ollama.take()
    with running_app(tmp_path, ollama) as client:
        assert summary(client.get(url).json()) == ("incomplete", 0, 3)
        assert summary(run_index(client, url)) == ("complete", 3, 3)
    assert len(ollama.take()) == 3


def test_new_model_version_replaces_all_vectors(
    client: TestClient, project: Path, ollama: FakeOllama
) -> None:
    url = import_project(client, project)
    run_index(client, url)
    ollama.take()
    ollama.digest = "2"
    assert summary(run_index(client, url)) == ("complete", 3, 3)
    assert len(ollama.take()) == 3


def test_repositories_do_not_affect_each_other(
    client: TestClient, project: Path, tmp_path: Path, ollama: FakeOllama
) -> None:
    first = import_project(client, project)
    run_index(client, first)
    write(tmp_path / "other", {"a.py": "def first(): pass\n"})
    assert summary(run_index(client, import_project(client, tmp_path / "other")))[1:] == (1, 1)
    assert summary(client.get(first).json()) == ("complete", 3, 3)


def test_too_long_chunk_is_embedded_without_its_description(
    client: TestClient, project: Path, ollama: FakeOllama
) -> None:
    ollama.max_chars = len("search_document: def second(): pass")
    url = import_project(client, project)
    assert summary(run_index(client, url)) == ("complete", 3, 3)
    assert "search_document: def first(): pass" in ollama.take()


def test_chunk_that_cannot_be_embedded_is_reported(
    client: TestClient, project: Path, ollama: FakeOllama
) -> None:
    ollama.max_chars = len("search_document: def second(): pass") - 1
    status = run_index(client, import_project(client, project))
    assert summary(status) == ("incomplete", 2, 3)
    error = "the input length exceeds the context length"
    assert status["failures"] == [{"path": "a.py", "start_line": 3, "error": error}]


def test_missing_model_explains_what_to_do(
    client: TestClient, project: Path, ollama: FakeOllama
) -> None:
    ollama.installed = False
    status = run_index(client, import_project(client, project))
    assert status["state"] == "failed"
    assert "ollama pull nomic-embed-text" in status["error"]


def test_data_from_an_older_version_needs_an_import(
    client: TestClient, project: Path, tmp_path: Path
) -> None:
    url = import_project(client, project)
    with Database(tmp_path / "data" / "repomind.sqlite3").connect() as connection:
        connection.execute("UPDATE files SET parser_version = 0")
    assert client.post(url).status_code == 409
    import_project(client, project)
    assert client.post(url).status_code == 202


def test_unknown_repository(client: TestClient) -> None:
    assert client.get("/api/repositories/9/index").status_code == 404
    assert client.post("/api/repositories/9/index").status_code == 404


def test_full_text_index_follows_imports(client: TestClient, project: Path, tmp_path: Path) -> None:
    def search(query: str) -> list[str]:
        with Database(tmp_path / "data" / "repomind.sqlite3").connect() as connection:
            connection.execute("INSERT INTO chunks_fts (chunks_fts) VALUES ('integrity-check')")
            rows = connection.execute(
                """
                SELECT chunks.symbol FROM chunks_fts JOIN chunks ON chunks.id = chunks_fts.rowid
                WHERE chunks_fts MATCH ? ORDER BY chunks.id
                """,
                (query,),
            ).fetchall()
        return [row["symbol"] for row in rows]

    write(project, {"c.ts": "function getUserName() {}\n", "d.py": "def load_user_name(): pass\n"})
    import_project(client, project)
    assert search("third") == ["third"]
    assert search("getUserName") == ["getUserName"]
    assert search("user name") == ["getUserName", "load_user_name"]

    write(project, {"b.py": "def fourth(): pass\n"})
    (project / "c.ts").unlink()
    import_project(client, project)
    assert search("third") == []
    assert search("fourth") == ["fourth"]
    assert search("user name") == ["load_user_name"]
