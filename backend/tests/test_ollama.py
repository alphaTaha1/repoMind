import asyncio
import json
from typing import Any

import httpx
import pytest

from repomind.generation.ollama import InputTooLongError, OllamaClient, OllamaError


def embed(response: httpx.Response, texts: list[str]) -> tuple[list[list[float]], dict[str, Any]]:
    sent: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return response

    async def run() -> list[list[float]]:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(base_url="http://localhost", transport=transport) as http:
            return await OllamaClient(http).embed("m", texts, 1)

    return asyncio.run(run()), sent


def test_embed_never_asks_for_truncation() -> None:
    vectors, sent = embed(httpx.Response(200, json={"embeddings": [[1], [2]]}), ["a", "b"])
    assert vectors == [[1.0], [2.0]]
    assert sent == {"model": "m", "input": ["a", "b"], "truncate": False}


def test_too_long_input_has_its_own_error() -> None:
    message = "the input length exceeds the context length"
    with pytest.raises(InputTooLongError):
        embed(httpx.Response(400, json={"error": message}), ["a"])


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(200, json={"embeddings": []}), "one embedding per text"),
        (httpx.Response(200, json={"embeddings": [[]]}), "one embedding per text"),
        (httpx.Response(200, text='{"embeddings": [[1e999]]}'), "invalid numbers|unexpected"),
        (httpx.Response(200, text="?"), "unexpected response"),
        (httpx.Response(404, json={"error": "model not found"}), "HTTP 404: model not found"),
        (httpx.Response(500, text="?"), "HTTP 500"),
    ],
)
def test_unusable_embed_responses_are_errors(response: httpx.Response, message: str) -> None:
    with pytest.raises(OllamaError, match=message):
        embed(response, ["a"])


def test_models_that_forward_to_another_server_are_not_listed() -> None:
    models = [
        {"name": "local:latest", "digest": "1"},
        {"name": "alias:latest", "digest": "2", "remote_host": "https://ollama.com"},
    ]

    async def run() -> dict[str, str]:
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"models": models}))
        async with httpx.AsyncClient(base_url="http://localhost", transport=transport) as http:
            return await OllamaClient(http).list_models()

    assert asyncio.run(run()) == {"local:latest": "1"}
