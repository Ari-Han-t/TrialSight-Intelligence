"""The query-embedding cache returns equal vectors without re-running the model."""

from __future__ import annotations

import numpy as np

from app.services.embeddings import BGE_QUERY_PREFIX, FastEmbedEmbedder


class CountingModel:
    def __init__(self):
        self.calls: list[str] = []

    def embed(self, texts, batch_size=None):
        for t in texts:
            self.calls.append(t)
            yield np.array([float(len(t)), 1.0])


def make() -> tuple[FastEmbedEmbedder, CountingModel]:
    emb = FastEmbedEmbedder("fake", 2)
    emb._model = CountingModel()
    return emb, emb._model


def test_repeated_query_is_embedded_once():
    emb, model = make()
    a, b = emb.embed_query("dose of oxytocin"), emb.embed_query("dose of oxytocin")
    assert a == b and model.calls == [BGE_QUERY_PREFIX + "dose of oxytocin"]
    a.append(99.0)  # callers cannot corrupt the cache
    assert emb.embed_query("dose of oxytocin") == b


def test_cache_is_bounded():
    emb, model = make()
    emb._query_cache_size = 2
    for q in ("a", "b", "c"):
        emb.embed_query(q)
    emb.embed_query("a")  # evicted, so embedded again
    assert len(model.calls) == 4 and len(emb._query_cache) == 2
