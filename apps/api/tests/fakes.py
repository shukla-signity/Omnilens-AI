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


class FakeReranker:
    """Scores a passage by how many distinct question words it contains.

    Deterministic and different from the fake embedder's ordering, so a test can tell
    that the reranker (not the retrieval order) decided the result.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []  # (query, number of passages) per call

    def score(self, query: str, passages: list[str]) -> list[float]:
        self.calls.append((query, len(passages)))
        words = set(re.findall(r"\w+", query.lower()))
        return [float(len(words & set(re.findall(r"\w+", p.lower())))) for p in passages]


class FakeLLM:
    """Streams scripted fragments and records what it was asked. Never touches a network."""

    def __init__(
        self,
        tokens: list[str] | None = None,
        fail_after: int | None = None,
        error: Exception | None = None,
    ) -> None:
        self.error = error or RuntimeError("boom: secret-detail")
        self.tokens = tokens if tokens is not None else ["Hello ", "[page 1]."]
        self.fail_after = fail_after  # raise after yielding this many tokens
        self.calls: list[tuple[str, str]] = []  # (system, user) per call
        self.image_calls: list[tuple[int, str]] = []  # (image size, prompt) per describe_image
        self.image_replies: list[str | Exception] = []  # consumed one per call; empty = default
        # Per-call scripts for stream(): consumed one per call, then `tokens` again. An
        # Exception entry makes that call fail. Lets a test tell condense/answer/summary apart.
        self.stream_replies: list[list[str] | Exception] = []

    async def describe_image(self, image: bytes, prompt: str, mime_type: str = "image/png") -> str:
        self.image_calls.append((len(image), prompt))
        reply = self.image_replies.pop(0) if self.image_replies else "A described image."
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def stream(self, system: str, user: str):
        self.calls.append((system, user))
        if self.stream_replies:
            reply = self.stream_replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            for t in reply:
                yield t
            return
        for i, t in enumerate(self.tokens):
            if self.fail_after is not None and i == self.fail_after:
                raise self.error
            yield t
        if self.fail_after is not None and self.fail_after >= len(self.tokens):
            raise self.error


class FakeTranscriber:
    """Returns scripted segments instead of running Whisper. Records what it was given."""

    def __init__(
        self, segments=None, duration_s: float | None = None, error: Exception | None = None
    ):
        from omnilens_api.ingest.transcribe import Segment

        self.segments = (
            segments
            if segments is not None
            else [
                Segment(0.0, 6.0, "Welcome everyone to the quarterly planning meeting."),
                Segment(6.0, 14.0, "First topic is the refund policy: customers have thirty days."),
                Segment(
                    14.0, 22.0, "Second topic is shipping, which now takes five business days."
                ),
            ]
        )
        self.duration_s = (
            duration_s
            if duration_s is not None
            else self.segments[-1].end_s
            if self.segments
            else 0.0
        )
        self.error = error
        self.paths: list = []

    def pieces(self, path, start_s: float = 0.0, language: str | None = None):
        from omnilens_api.ingest.transcribe import Piece

        self.paths.append(path)
        if self.error:
            raise self.error
        yield Piece(self.duration_s, "en", self.segments, last=True)
