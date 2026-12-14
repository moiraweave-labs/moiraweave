"""Provider catalog permissions, normalization and failure handling."""

from typing import Any

import httpx
import pytest


@pytest.mark.parametrize(
    ("provider", "suffix", "body", "expected"),
    [
        (
            "ollama",
            "/api/tags",
            {
                "models": [
                    {"name": "z:2"},
                    {"name": "A:1"},
                    {"name": "z:2"},
                    None,
                    {"name": ""},
                ]
            },
            ["A:1", "z:2"],
        ),
        (
            "openai",
            "/models",
            {"data": [{"id": "model-b"}, {"id": "model-a"}]},
            ["model-a", "model-b"],
        ),
        ("ollama", "/api/tags", {"models": []}, []),
    ],
)
async def test_catalog(
    auth_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    suffix: str,
    body: dict[str, Any],
    expected: list[str],
) -> None:
    monkeypatch.setenv(f"MOIRA_{provider.upper()}_URL", "https://models.test/base/")
    monkeypatch.setenv("MOIRA_OPENAI_API_KEY", "test-key")

    async def respond(self: Any, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://models.test/base" + suffix
        assert request.headers.get("authorization") == (
            "Bearer test-key" if provider == "openai" else None
        )
        return httpx.Response(200, json=body)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    resp = await auth_client.get(f"/v1/model-providers/{provider}/models")
    assert resp.status_code == 200
    assert resp.json() == expected


async def test_catalog_access(client: httpx.AsyncClient) -> None:
    assert (await client.get("/v1/model-providers/ollama/models")).status_code in (
        401,
        403,
    )


async def test_catalog_errors(
    auth_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = "/v1/model-providers/ollama/models"
    monkeypatch.delenv("MOIRA_OLLAMA_URL", raising=False)
    assert (await auth_client.get(path)).status_code == 422
    assert (await auth_client.get(path.replace("ollama", "unknown"))).status_code == 422
    monkeypatch.setenv("MOIRA_OLLAMA_URL", "http://models.test")

    async def respond(self: Any, request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="secret upstream detail")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    response = await auth_client.get(path)
    assert response.status_code == 502 and "secret" not in response.text
