"""Read model IDs from operator-configured servers without loading a model."""

from __future__ import annotations

import os
from typing import Literal

import httpx
from fastapi import HTTPException
from moiraweave_shared.providers import provider_url


async def discover_models(provider: Literal["ollama", "openai"]) -> list[str]:
    try:
        base = provider_url(provider)
    except ValueError as exc:
        raise HTTPException(422, "Model server is not configured.") from exc

    headers = {}
    path, collection, field = "/api/tags", "models", "name"
    if provider == "openai":
        path, collection, field = "/models", "data", "id"
        if key := os.getenv("MOIRA_OPENAI_API_KEY"):
            headers["Authorization"] = f"Bearer {key}"

    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            response = await client.get(base + path, headers=headers)
            response.raise_for_status()
            entries = response.json()[collection]
        if not isinstance(entries, list):
            raise ValueError("Invalid catalog")
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "Model server timed out.") from exc
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(502, "Cannot read the model catalog.") from exc

    names = {
        name.strip()
        for item in entries
        if isinstance(item, dict)
        and isinstance(name := item.get(field), str)
        and 0 < len(name.strip()) <= 200
    }
    return sorted(names, key=lambda value: (value.casefold(), value))
