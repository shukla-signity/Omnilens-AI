"""The seam between our app and whichever LLM answers (ADR 0015).

Routes depend on `LLMProvider`, never on a vendor SDK. Swapping Gemini for Groq (when
free-tier daily limits bite) means writing one new class; tests plug in `FakeLLM`.
"""

from collections.abc import AsyncIterator
from typing import Protocol

from fastapi import HTTPException, Request


class RateLimited(Exception):
    """The provider refused because too many requests were made (HTTP 429). Nothing is wrong
    with the request: the same call works after a while."""

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__("The language model's rate limit was reached")
        self.retry_after = retry_after  # seconds, when the provider says


class LLMProvider(Protocol):
    def stream(self, system: str, user: str) -> AsyncIterator[str]:
        """Yield the answer as text fragments, in order, as the model produces them."""
        ...

    async def describe_image(self, image: bytes, prompt: str, mime_type: str = "image/png") -> str:
        """Send one image plus an instruction to a vision-capable model; return its text."""
        ...


def get_llm(request: Request) -> LLMProvider:
    """FastAPI dependency: the provider created at startup, or a clear 503."""
    llm = request.app.state.llm
    if llm is None:
        raise HTTPException(
            status_code=503,
            detail="No LLM configured: set GEMINI_API_KEY in .env and restart the API.",
        )
    return llm
