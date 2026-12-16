"""Bounded retrieval over a session library. Embeddings stay local."""

import asyncio
import math
import re
from functools import lru_cache
from typing import Any

from fastapi import HTTPException
from fastembed import TextEmbedding
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.config import get_settings


class Document(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(
        min_length=1, max_length=120, pattern=r"(?i)^[^/\\\x00-\x1f]+\.(txt|md|pdf)$"
    )
    text: str = Field(min_length=1, max_length=32000, pattern=r"^[^\x00]+$")


class Library(BaseModel):
    model_config = ConfigDict(extra="forbid")
    documents: list[Document] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def check_files(self) -> "Library":
        if sum(len(d.text) for d in self.documents) > 32000:
            raise ValueError("Use up to 32,000 characters across all documents.")
        if len({d.name.casefold() for d in self.documents}) != len(self.documents):
            raise ValueError("Use unique file names.")
        return self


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


async def index_document(body: Document | Library) -> dict[str, Any]:
    model = get_settings().embedding_model
    documents = body.documents if isinstance(body, Library) else [body]
    chunks = []
    passages = []
    sources = []
    for doc in documents:
        title = re.sub(r"[-_]+", " ", doc.name.rsplit(".", 1)[0]).strip()
        for start in range(0, len(doc.text), 800):
            chunks.append(doc.text[start : start + 900])
            sources.append(doc.name)
            passages.append(f"{title}\n{chunks[-1]}" if title else chunks[-1])
            if start + 900 >= len(doc.text):
                break
    return {
        "name": documents[0].name
        if len(documents) == 1
        else f"{len(documents)} documents",
        "sources": sources,
        "chunks": chunks,
        "model": model,
        "vectors": await embed(model, passages) if model else [],
    }


def summary(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doc:
        return None
    names = list(dict.fromkeys(doc.get("sources", [])))
    return {
        **({"files": names} if len(names) > 1 else {}),
        "name": doc["name"],
        "sections": len(doc["chunks"]),
        "mode": "semantic" if doc["model"] else "keyword",
    }


def cosine(left: list[float], right: list[float]) -> float:
    # FastEmbed encoders do not all return unit vectors.
    scale = math.hypot(*left) * math.hypot(*right)
    return (
        sum(a * b for a, b in zip(left, right, strict=True)) / scale if scale else 0.0
    )


async def retrieve(doc: dict[str, Any], question: str) -> list[dict[str, Any]]:
    model = doc["model"]
    if model:
        if model != get_settings().embedding_model:
            raise HTTPException(409, "Embedding model changed. Replace the document.")
        vector = (await embed(model, [question], query=True))[0]
        scores = [cosine(vector, v) for v in doc["vectors"]]
    else:
        words = set(re.findall(r"\w+", question.casefold()))
        scores = [
            float(len(words.intersection(re.findall(r"\w+", chunk.casefold()))))
            for chunk in doc["chunks"]
        ]
    best = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:3]
    multiple = len(set(doc.get("sources", []))) > 1
    return [
        {
            "section": i + 1,
            "text": doc["chunks"][i],
            **({"file": doc["sources"][i]} if multiple else {}),
        }
        for i in best
        if scores[i] > 0
    ]
