"""Score how well each chunk answers a question (ADR 0028).

Like `Embedder`, the rest of the app talks to the `Reranker` protocol, so tests can plug in
a fake and no test needs the real model.
"""

from pathlib import Path
from typing import Protocol

from fastapi import Request

MODEL_NAME = "Xenova/ms-marco-MiniLM-L-6-v2"


class Reranker(Protocol):
    def score(self, query: str, passages: list[str]) -> list[float]:
        """One relevance score per passage, in input order, higher = better answer.

        Scores are only comparable within one call (they are not calibrated across
        questions). Blocking: call from a worker thread.
        """
        ...


class FastEmbedReranker:
    """A cross-encoder running locally on CPU through ONNX Runtime.

    A bi-encoder (our embedder) turns the question and each chunk into vectors separately.
    A cross-encoder feeds `question + chunk` through the network together, so every
    question word can attend to every chunk word. Better ranking, but one forward pass per
    candidate and nothing can be precomputed, so it only runs on the few hybrid candidates.
    Input is cut at ~512 tokens: the tail of a long chunk is never scored.
    """

    def __init__(self, model) -> None:  # noqa: ANN001  (fastembed's TextCrossEncoder)
        self._model = model

    @classmethod
    def load(cls, cache_dir: Path) -> "FastEmbedReranker":
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        cache_dir.mkdir(parents=True, exist_ok=True)
        return cls(TextCrossEncoder(model_name=MODEL_NAME, cache_dir=str(cache_dir)))

    def score(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        return [float(s) for s in self._model.rerank(query, passages)]


def get_reranker(request: Request) -> Reranker:
    """FastAPI dependency: the reranker created at startup."""
    return request.app.state.reranker
