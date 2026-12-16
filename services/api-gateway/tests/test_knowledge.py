"""Ranking and empty results without network model downloads."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app import knowledge

if TYPE_CHECKING:
    import pytest


async def test_semantic_ranking(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(knowledge.get_settings(), "embedding_model", "test-model")

    async def vectors(
        model: str, texts: list[str], *, query: bool = False
    ) -> list[list[float]]:
        assert model == "test-model"
        if query:
            return [[0.0, 1.0]]
        assert len(texts) == 4
        assert all(text.startswith("manual\n") for text in texts)
        return [[0.0, 0.0], [8.0, 6.0], [0.0, 1.0], [0.6, 0.8]]

    monkeypatch.setattr(knowledge, "embed", vectors)
    doc = await knowledge.index_document(
        knowledge.Document(name="manual.txt", text="x" * 3300)
    )
    assert knowledge.summary(doc) == {
        "mode": "semantic",
        "name": "manual.txt",
        "sections": 4,
    }
    assert doc["chunks"][0] == "x" * 900
    results = await knowledge.retrieve(doc, "question")
    assert [r["section"] for r in results] == [3, 4, 2]


async def test_no_keyword_match() -> None:
    assert (
        await knowledge.retrieve(
            {"model": "", "chunks": ["No relevant text"]}, "Mercurio"
        )
        == []
    )
