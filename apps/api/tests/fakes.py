"""Test doubles. Tests never load the real embedding model or call a real LLM."""

import hashlib
import math
import re

from omnilens_api.embeddings import EMBEDDING_DIM


class FakeEmbedder:
    """Deterministic bag-of-words embedder: texts that share words get similar vectors.

    Each word is hashed to one of 384 buckets and the vector is length-normalised, so
    cosine distance behaves sensibly (identical text = 0, no shared words = ~1) without
    needing the real model. Good enough to test plumbing and retrieval ordering.
    """

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * EMBEDDING_DIM
        for word in re.findall(r"\w+", text.lower()):
            bucket = int(hashlib.sha256(word.encode()).hexdigest(), 16) % EMBEDDING_DIM
            v[bucket] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        if norm == 1.0 and not any(v):
            v[0] = 1.0
        return [x / norm for x in v]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)
