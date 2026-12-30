from pathlib import Path

import pytest
from pydantic import ValidationError

from repomind.core.config import BACKEND_DIR, Settings


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.mark.parametrize(
    "url", ["http://localhost:11434", "http://127.0.0.1:11434", "http://[::1]:11434"]
)
def test_accepts_local_ollama(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("REPOMIND_OLLAMA_BASE_URL", url)
    assert str(Settings().ollama_base_url).rstrip("/") == url


@pytest.mark.parametrize(
    "url",
    ["https://api.openai.com", "http://192.168.1.10:11434", "http://localhost.example.com"],
)
def test_rejects_remote_ollama(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("REPOMIND_OLLAMA_BASE_URL", url)
    with pytest.raises(ValidationError, match="must run on this machine"):
        Settings()


def test_rejects_non_positive_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOMIND_OLLAMA_TIMEOUT_SECONDS", "0")
    with pytest.raises(ValidationError):
        Settings()


def test_relative_data_dir_does_not_depend_on_working_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("REPOMIND_DATA_DIR", "../data")
    monkeypatch.chdir(tmp_path)
    assert Settings().data_dir == BACKEND_DIR.parent / "data"


@pytest.mark.parametrize("name", ["gemma4:cloud", "gpt-oss:120b-cloud", "Gemma4:CLOUD"])
@pytest.mark.parametrize("variable", ["REPOMIND_EMBEDDING_MODEL", "REPOMIND_GENERATION_MODEL"])
def test_rejects_cloud_models(monkeypatch: pytest.MonkeyPatch, variable: str, name: str) -> None:
    monkeypatch.setenv(variable, name)
    with pytest.raises(ValidationError, match="Cloud models are not allowed"):
        Settings()
