"""Turn text into vectors (ADR 0014).

The rest of the app talks to the `Embedder` protocol, not to fastembed directly, so
tests can plug in a fast fake and no test needs the real model.
"""

from pathlib import Path
from typing import Protocol

from fastapi import Request

# Must match vector(384) in migration 0001. A different model needs a new migration
# and re-embedding every stored chunk.
EMBEDDING_DIM = 384
MODEL_NAME = "BAAI/bge-small-en-v1.5"


class Embedder(Protocol):
    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        """Vectors for document chunks. Blocking: call from a worker thread."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """Vector for a user question. Blocking: call from a worker thread."""
        ...


class FastEmbedEmbedder:
    """bge-small-en-v1.5 running locally on CPU through ONNX Runtime."""

    def __init__(self, model) -> None:  # noqa: ANN001  (fastembed's TextEmbedding)
        self._model = model

    @classmethod
    def load(cls, cache_dir: Path) -> "FastEmbedEmbedder":
        # Imported here so importing this module stays cheap and tests never pay for it.
        from fastembed import TextEmbedding

        cache_dir.mkdir(parents=True, exist_ok=True)
        model = TextEmbedding(model_name=MODEL_NAME, cache_dir=str(cache_dir))
        embedder = cls(model)
        dim = len(embedder.embed_query("dimension check"))
        if dim != EMBEDDING_DIM:
            raise RuntimeError(f"{MODEL_NAME} gives {dim} dims, the schema expects {EMBEDDING_DIM}")
        return embedder

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        # passage_embed: bge was trained to match short *questions* to longer *passages*,
        # so documents and questions are embedded differently (questions get a prefix).
        return [v.tolist() for v in self._model.passage_embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed(text))).tolist()


def get_embedder(request: Request) -> Embedder:
    """FastAPI dependency: the embedder created at startup."""
    return request.app.state.embedder
