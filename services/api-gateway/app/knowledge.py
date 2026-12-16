"""Bounded retrieval over one session document. Embeddings stay local."""

import asyncio
import re
from functools import lru_cache
from typing import Any

from fastapi import HTTPException
from fastembed import TextEmbedding
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings


class Document(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(
        min_length=1, max_length=120, pattern=r"^[^/\\\x00-\x1f]+\.(txt|md)$"
    )
    text: str = Field(min_length=1, max_length=32000, pattern=r"^[^\x00]+$")


@lru_cache(maxsize=1)
def encoder(model: str) -> TextEmbedding:
    return TextEmbedding(model, threads=2)


_slots = asyncio.Semaphore(2)


async def embed(
    model: str, texts: list[str], *, query: bool = False
) -> list[list[float]]:
    def compute() -> list[list[float]]:
        engine = encoder(model)
        vectors = engine.query_embed(texts) if query else engine.passage_embed(texts)
        return [v.tolist() for v in vectors]

    async with _slots:
        try:
            return await asyncio.to_thread(compute)
        except Exception as exc:
            raise HTTPException(503, "Document embedding model unavailable.") from exc


async def index_document(body: Document) -> dict[str, Any]:
    model = get_settings().embedding_model
    chunks = []
    for start in range(0, len(body.text), 800):
        chunks.append(body.text[start : start + 900])
        if start + 900 >= len(body.text):
            break
    return {
        "name": body.name,
        "chunks": chunks,
        "model": model,
        "vectors": await embed(model, chunks) if model else [],
    }


def summary(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doc:
        return None
    return {
        "name": doc["name"],
        "sections": len(doc["chunks"]),
        "mode": "semantic" if doc["model"] else "keyword",
    }


async def retrieve(doc: dict[str, Any], question: str) -> list[dict[str, Any]]:
    model = doc["model"]
    if model:
        if model != get_settings().embedding_model:
            raise HTTPException(409, "Embedding model changed. Replace the document.")
        vector = (await embed(model, [question], query=True))[0]
        scores = [
            sum(a * b for a, b in zip(vector, v, strict=True)) for v in doc["vectors"]
        ]
    else:
        words = set(re.findall(r"\w+", question.casefold()))
        scores = [
            float(len(words.intersection(re.findall(r"\w+", chunk.casefold()))))
            for chunk in doc["chunks"]
        ]
    best = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:3]
    return [{"section": i + 1, "text": doc["chunks"][i]} for i in best if scores[i] > 0]
