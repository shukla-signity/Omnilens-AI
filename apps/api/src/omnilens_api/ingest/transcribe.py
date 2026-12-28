"""Speech-to-text: turn a video file into timestamped text segments (ADR 0024).

`Transcriber` is a tiny interface, like `PdfParser`. The worker uses the real Whisper
implementation; tests use a fake that returns scripted segments, so the test suite never
loads a 480 MB model.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from omnilens_api.ingest.safe_text import db_safe

log = logging.getLogger(__name__)


SAMPLE_RATE = 16000  # what Whisper was trained on; the decoder converts everything to it
# Whisper's frequency analysis takes the audio it is given in one go, so its RAM grows with the
# length: a 25-minute video needed about 1.4 GB on top of the model. Ten minutes at a time keeps
# it flat, however long the recording is.
PIECE_S = 600
CUT_SEARCH_S = 30  # look for a quiet moment in the last 30 s of a piece, so no word is cut


class MediaError(Exception):
    """The file is not audio/video we can read. Retrying cannot help."""


@dataclass(frozen=True)
class Segment:
    start_s: float  # seconds from the start of the video
    end_s: float
    text: str  # one phrase or sentence, usually 2-8 seconds of speech

    def __post_init__(self) -> None:
        object.__setattr__(self, "text", db_safe(self.text))


@dataclass(frozen=True)
class Transcript:
    duration_s: float  # length of the whole recording
    language: str | None
    segments: list[Segment]


class Transcriber(Protocol):
    def transcribe(self, path: Path) -> Transcript:
        """Blocking and CPU-heavy: call from a worker thread. Raises MediaError if unreadable."""
        ...


def split_points(audio: np.ndarray, piece_s: int = PIECE_S) -> list[tuple[int, int]]:
    """(start, end) sample positions of pieces of at most `piece_s` seconds, each cut at the
    quietest tenth of a second near its end: most likely a pause between two sentences."""
    frame = SAMPLE_RATE // 10
    size, search = piece_s * SAMPLE_RATE, min(CUT_SEARCH_S, piece_s // 2) * SAMPLE_RATE
    pieces, start = [], 0
    while len(audio) - start > size:
        window = audio[start + size - search : start + size]
        loudness = np.abs(window).reshape(-1, frame).mean(axis=1)
        quietest = int(loudness.argmin())
        end = start + size - search + quietest * frame + frame // 2
        pieces.append((start, end))
        start = end
    return [*pieces, (start, len(audio))]


def _decode(path: Path) -> np.ndarray:
    from faster_whisper.audio import decode_audio  # PyAV underneath

    return decode_audio(str(path), sampling_rate=SAMPLE_RATE)


class WhisperTranscriber:
    """faster-whisper: Whisper re-implemented on CTranslate2, int8-quantised for CPU."""

    def __init__(self, model, decode: Callable[[Path], np.ndarray] = _decode) -> None:
        self._model = model
        self._decode = decode

    @classmethod
    def load(cls, size: str, cache_dir: Path) -> "WhisperTranscriber":
        # Imported here so the API image and CI, which do not install the `whisper`
        # dependency group, can still import this module.
        from faster_whisper import WhisperModel
        from huggingface_hub.errors import LocalEntryNotFoundError

        # int8: weights stored as 8-bit integers instead of 32-bit floats. About 4x smaller and
        # 2-4x faster on a CPU, with a small accuracy loss. cpu_threads=0 means "use all cores".
        def load(local_files_only: bool):
            return WhisperModel(
                size,
                device="cpu",
                compute_type="int8",
                download_root=str(cache_dir / "whisper"),
                local_files_only=local_files_only,
            )

        # The worker loads Whisper many times a day now (ADR 0038), so use the files we have
        # without asking Hugging Face first: faster, and it works offline.
        try:
            return cls(load(local_files_only=True))
        except (LocalEntryNotFoundError, RuntimeError):  # RuntimeError: a half-finished download
            log.info("speech-to-text model not on disk yet: downloading %s", size)
            return cls(load(local_files_only=False))

    def transcribe(self, path: Path) -> Transcript:
        try:
            audio = self._decode(path)
        except Exception as exc:
            # PyAV raises av.error.* (InvalidDataError, FileNotFoundError...). We do not import
            # av just to name them: anything that fails while decoding means "not usable media".
            if type(exc).__module__.startswith("av"):
                raise MediaError(f"Could not read this video: {exc}") from exc
            raise
        duration = len(audio) / SAMPLE_RATE
        out: list[Segment] = []
        language: str | None = None
        for start, end in split_points(audio):
            segments, info = self._model.transcribe(
                audio[start:end],
                # Detected in the first piece that has speech, then kept: a short or noisy piece
                # on its own could be mistaken for another language.
                language=language,
                # VAD (voice activity detection) removes silence and music before Whisper
                # hears them. Without it Whisper invents text ("Thanks for watching!") there.
                vad_filter=True,
                # Each 30 s window starts fresh instead of being primed with the previous text.
                # A little less fluent, but one bad window cannot make later ones repeat it.
                condition_on_previous_text=False,
            )
            # `segments` is a lazy generator: the audio is transcribed WHILE we loop.
            # Whisper predicts timestamps, and the last one can land past the end of the audio
            # (seen: a segment ending at 45.2 s in a 44.2 s video). Clamp to the real length.
            # Its times count from the start of the piece: add where the piece starts.
            offset, limit = start / SAMPLE_RATE, end / SAMPLE_RATE
            found = [
                Segment(*_clamp(offset + s.start, offset + s.end, limit), s.text.strip())
                for s in segments
                if s.text.strip()
            ]
            if found:
                language = info.language
            out += found
        log.info(
            "transcribed %.0f s of audio into %d segments (language=%s)",
            duration,
            len(out),
            language,
        )
        return Transcript(round(duration, 2), language, out)


def _clamp(start: float, end: float, duration: float) -> tuple[float, float]:
    start = min(max(start, 0.0), duration)
    end = min(max(end, start), duration)
    return round(start, 2), round(end, 2)
