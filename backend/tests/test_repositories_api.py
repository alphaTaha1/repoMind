from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from helpers import write
from repomind.core.config import Settings
from repomind.main import create_app


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(Settings(data_dir=tmp_path / "data"))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    write(root, {"a.py": "a", "src/b.ts": "b", "c.js": "c", "logo.png": b"\0"})
    return root


def run_import(client: TestClient, path: Path) -> dict[str, Any]:
    response = client.post("/api/repositories", json={"path": str(path)})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def counts(report: dict[str, Any]) -> tuple[int, int, int, int]:
    return report["added"], report["modified"], report["removed"], report["unchanged"]


def test_reimport_reports_only_real_changes(client: TestClient, project: Path) -> None:
    first = run_import(client, project)
    assert counts(first) == (3, 0, 0, 0)
    assert first["skipped"] == {"unsupported_type": 1}

    second = run_import(client, project)
    assert counts(second) == (0, 0, 0, 3)
    assert second["repository"]["id"] == first["repository"]["id"]

    write(project, {"a.py": "changed", "new.py": ""})
    (project / "c.js").unlink()
    assert counts(run_import(client, project)) == (1, 1, 1, 1)


def test_lists_results(client: TestClient, project: Path) -> None:
    repository = run_import(client, project)["repository"]
    assert client.get("/api/repositories").json() == [repository]
    base = f"/api/repositories/{repository['id']}"
    files = client.get(f"{base}/files", params={"limit": 1, "offset": 1}).json()
    assert [(file["path"], file["language"]) for file in files] == [("c.js", "javascript")]
    assert client.get(f"{base}/skipped").json() == [
        {"path": "logo.png", "reason": "unsupported_type", "detail": None}
    ]


def test_outline_follows_the_source(client: TestClient, project: Path) -> None:
    write(project, {"a.py": "def f():\n    pass\n", "src/b.ts": "class {{\n"})
    report = run_import(client, project)
    assert (report["parsed"], report["files_with_syntax_errors"]) == (3, 1)
    url = f"/api/repositories/{report['repository']['id']}/outline"
    body = client.get(url, params={"path": "a.py"}).json()
    assert body["symbols"] == [
        {"name": "f", "qualified_name": "f", "kind": "function", "start_line": 1, "end_line": 2}
    ]
    assert body["chunks"] == [
        {"content": "def f():\n    pass", "start_line": 1, "end_line": 2, "symbol": "f"}
    ]
    broken = client.get(url, params={"path": "src/b.ts"}).json()
    assert broken["file"]["syntax_error_line"] == 1

    write(project, {"a.py": "\ndef g():\n    pass\n"})
    second = run_import(client, project)
    assert (second["parsed"], second["files_with_syntax_errors"]) == (1, 1)
    body = client.get(url, params={"path": "a.py"}).json()
    assert [(s["name"], s["start_line"]) for s in body["symbols"]] == [("g", 2)]
    assert client.get(url, params={"path": "missing.py"}).status_code == 404


def test_same_folder_written_differently_is_one_repository(
    client: TestClient, project: Path
) -> None:
    run_import(client, project)
    run_import(client, project / "src" / "..")
    assert len(client.get("/api/repositories").json()) == 1


def test_vanished_folder_keeps_the_stored_repository(client: TestClient, project: Path) -> None:
    repository = run_import(client, project)["repository"]
    project.rename(project.with_name("moved"))
    response = client.post("/api/repositories", json={"path": str(project)})
    assert (response.status_code, response.json()["detail"]) == (400, "The folder does not exist")
    assert len(client.get(f"/api/repositories/{repository['id']}/files").json()) == 3


def test_rejects_unusable_paths(client: TestClient, project: Path) -> None:
    cases = {
        "relative/path": "The path must be absolute",
        str(project / "a.py"): "The path is not a folder",
        project.anchor: "Choose a project folder, not a whole drive",
    }
    for path, message in cases.items():
        response = client.post("/api/repositories", json={"path": path})
        assert (response.status_code, response.json()["detail"]) == (400, message)
    nul = client.post("/api/repositories", json={"path": f"{project}\0"})
    assert nul.status_code == 400


@pytest.mark.parametrize("repository_id", [999, 2**63])
def test_unknown_repository(client: TestClient, repository_id: int) -> None:
    assert client.get(f"/api/repositories/{repository_id}/files").status_code == 404
    assert client.get(f"/api/repositories/{repository_id}/skipped").status_code == 404


def test_rejects_foreign_host_names(client: TestClient) -> None:
    response = client.get("/api/repositories", headers={"Host": "attacker.example"})
    assert response.status_code == 400
