"""Embedding interface + local fastembed implementation (BAAI/bge-small-en-v1.5, 384-d, ONNX/CPU)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from typing import Protocol

from app.core.config import get_settings

log = logging.getLogger(__name__)

# bge models are trained with this instruction on the *query* side only.
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class Embedder(Protocol):
    dim: int

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedEmbedder:
    """Lazy-loads the ONNX model once per process (thread-safe)."""

    def __init__(self, model_name: str, dim: int, batch_size: int = 16):
        self.model_name = model_name
        self.dim = dim
        self.batch_size = batch_size
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from fastembed import TextEmbedding

                    log.info("loading embedding model", extra={"model": self.model_name})
                    self._model = TextEmbedding(model_name=self.model_name)
        return self._model

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._load()
        return [v.tolist() for v in model.embed(list(texts), batch_size=self.batch_size)]

    def embed_query(self, text: str) -> list[float]:
        model = self._load()
        return next(iter(model.embed([BGE_QUERY_PREFIX + text]))).tolist()


_embedder: Embedder | None = None
_embedder_lock = threading.Lock()


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        with _embedder_lock:
            if _embedder is None:
                s = get_settings()
                _embedder = FastEmbedEmbedder(s.embedding_model, s.embedding_dim, s.embedding_batch_size)
    return _embedder


def set_embedder(embedder: Embedder | None) -> None:
    """Swap the embedder (tests use a deterministic fake)."""
    global _embedder
    _embedder = embedder
