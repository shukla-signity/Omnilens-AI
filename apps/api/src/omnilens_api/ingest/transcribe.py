"""Speech-to-text: turn a video file into timestamped text segments (ADR 0024).

`Transcriber` is a tiny interface, like `PdfParser`. The worker uses the real Whisper
implementation; tests use a fake that returns scripted segments, so the test suite never
loads a 480 MB model.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)


class MediaError(Exception):
    """The file is not audio/video we can read. Retrying cannot help."""


@dataclass(frozen=True)
class Segment:
    start_s: float  # seconds from the start of the video
    end_s: float
    text: str  # one phrase or sentence, usually 2-8 seconds of speech


@dataclass(frozen=True)
class Transcript:
    duration_s: float  # length of the whole recording
    language: str | None
    segments: list[Segment]


class Transcriber(Protocol):
    def transcribe(self, path: Path) -> Transcript:
        """Blocking and CPU-heavy: call from a worker thread. Raises MediaError if unreadable."""
        ...


class WhisperTranscriber:
    """faster-whisper: Whisper re-implemented on CTranslate2, int8-quantised for CPU."""

    def __init__(self, model) -> None:
        self._model = model

    @classmethod
    def load(cls, size: str, cache_dir: Path) -> "WhisperTranscriber":
        # Imported here so the API image and CI, which do not install the `whisper`
        # dependency group, can still import this module.
        from faster_whisper import WhisperModel

        # int8: weights stored as 8-bit integers instead of 32-bit floats. About 4x smaller and
        # 2-4x faster on a CPU, with a small accuracy loss. cpu_threads=0 means "use all cores".
        model = WhisperModel(
            size, device="cpu", compute_type="int8", download_root=str(cache_dir / "whisper")
        )
        return cls(model)

    def transcribe(self, path: Path) -> Transcript:
        try:
            segments, info = self._model.transcribe(
                str(path),  # faster-whisper decodes the file itself, with PyAV
                # VAD (voice activity detection) removes silence and music before Whisper
                # hears them. Without it Whisper invents text ("Thanks for watching!") there.
                vad_filter=True,
                # Each 30 s window starts fresh instead of being primed with the previous text.
                # A little less fluent, but one bad window cannot make later ones repeat it.
                condition_on_previous_text=False,
            )
            # `segments` is a lazy generator: the audio is decoded and transcribed WHILE we
            # loop. Decoding errors therefore surface here, not in the call above.
            # Whisper predicts timestamps, and the last one can land past the end of the audio
            # (seen: a segment ending at 45.2 s in a 44.2 s video). Clamp to the real length.
            out = [
                Segment(*_clamp(s.start, s.end, info.duration), s.text.strip())
                for s in segments
                if s.text.strip()
            ]
        except Exception as exc:
            # PyAV raises av.error.* (InvalidDataError, FileNotFoundError...). We do not import
            # av just to name them: anything that fails while decoding means "not usable media".
            if type(exc).__module__.startswith("av"):
                raise MediaError(f"Could not read this video: {exc}") from exc
            raise
        log.info(
            "transcribed %.0f s of audio into %d segments (language=%s)",
            info.duration,
            len(out),
            info.language,
        )
        return Transcript(round(info.duration, 2), info.language, out)


def _clamp(start: float, end: float, duration: float) -> tuple[float, float]:
    start = min(max(start, 0.0), duration)
    end = min(max(end, start), duration)
    return round(start, 2), round(end, 2)
