"""Gemini through Google's official `google-genai` SDK (ADR 0015)."""

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager

from google import genai
from google.genai import errors, types

from omnilens_api.llm.base import RateLimited


def _retry_after(details: object) -> float | None:
    """Google puts the wait it wants into a RetryInfo entry, as a string such as "37s"."""
    try:
        for entry in details["error"]["details"]:  # type: ignore[index]
            if entry.get("@type", "").endswith("RetryInfo"):
                return float(entry["retryDelay"].removesuffix("s"))
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return None


@contextmanager
def _our_errors() -> Iterator[None]:
    """Translate the SDK's 429, so nothing outside this file knows about Google's errors."""
    try:
        yield
    except errors.APIError as exc:
        if exc.code == 429:
            raise RateLimited(_retry_after(exc.details)) from exc
        raise


class GeminiProvider:
    def __init__(self, api_key: str, model: str, client: genai.Client | None = None) -> None:
        self._model = model
        # `client` is injectable so a unit test can use a fake and never touch the network.
        # The timeout (ms) turns a stalled request into an error event instead of a hung page.
        self._client = client or genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=60_000)
        )

    async def describe_image(self, image: bytes, prompt: str, mime_type: str = "image/png") -> str:
        """One image + one instruction in, plain text out (ADR 0023)."""
        with _our_errors():
            response = await self._client.aio.models.generate_content(
                model=self._model,
                contents=[types.Part.from_bytes(data=image, mime_type=mime_type), prompt],
                # Temperature 0: a transcription should be the same every time, not creative.
                config=types.GenerateContentConfig(temperature=0.0),
            )
        return (response.text or "").strip()

    async def stream(self, system: str, user: str) -> AsyncIterator[str]:
        config = types.GenerateContentConfig(
            system_instruction=system,
            # Low temperature: we want the model to stick to the sources, not be creative.
            temperature=0.2,
        )
        with _our_errors():
            response = await self._client.aio.models.generate_content_stream(
                model=self._model, contents=user, config=config
            )
            async for chunk in response:
                if chunk.text:  # some chunks carry only metadata (finish reason, usage)
                    yield chunk.text
