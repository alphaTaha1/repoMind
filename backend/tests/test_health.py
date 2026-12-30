from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from repomind.core.config import Settings
from repomind.main import create_app

Handler = Callable[[httpx.Request], httpx.Response]


def get_health(handler: Handler) -> dict[str, Any]:
    settings = Settings(generation_model="qwen2.5:3b-instruct", embedding_model="nomic-embed-text")
    app = create_app(settings, httpx.MockTransport(handler))
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def tags(*names: str) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [{"name": name} for name in names]})

    return handler


def test_ok_when_all_models_are_installed() -> None:
    body = get_health(tags("qwen2.5:3b-instruct", "nomic-embed-text:latest"))
    assert body["status"] == "ok"
    assert body["ollama"] == {"reachable": True, "missing_models": [], "error": None}


def test_degraded_and_names_missing_models() -> None:
    body = get_health(tags("qwen2.5:7b"))
    assert body["status"] == "degraded"
    assert body["ollama"]["missing_models"] == ["qwen2.5:3b-instruct", "nomic-embed-text"]


def refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


@pytest.mark.parametrize(
    ("handler", "message"),
    [
        (refuse, "Cannot reach Ollama (ConnectError)"),
        (lambda _: httpx.Response(500), "Ollama returned HTTP 500"),
        (lambda _: httpx.Response(200, text="not json"), "Ollama returned an unexpected response"),
    ],
)
def test_ollama_failures_are_reported(handler: Handler, message: str) -> None:
    body = get_health(handler)
    assert body["status"] == "degraded"
    assert body["ollama"]["reachable"] is False
    assert body["ollama"]["error"] == message
