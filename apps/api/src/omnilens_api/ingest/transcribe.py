"""Speech-to-text: turn a video file into timestamped text segments (ADR 0024).

`Transcriber` is a tiny interface, like `PdfParser`. The worker uses the real Whisper
implementation; tests use a fake that returns scripted segments, so the test suite never
loads a 480 MB model.
"""

import logging
from collections.abc import Callable, Iterable, Iterator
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


@dataclass(frozen=True)
class Piece:
    """Up to PIECE_S seconds of a recording, transcribed. Times count from the recording's start."""

    end_s: float  # where this piece ends: resume from here
    language: str | None
    segments: list[Segment]
    last: bool


class Transcriber(Protocol):
    def pieces(
        self, path: Path, start_s: float = 0.0, language: str | None = None
    ) -> Iterator[Piece]:
        """The recording from `start_s` on, one piece at a time. Each step is blocking and
        CPU-heavy: take it in a worker thread. Raises MediaError if unreadable."""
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


def _decode(path: Path) -> Iterator[np.ndarray]:
    """The audio as mono 16 kHz float blocks of about 30 s, decoded as we go.

    faster-whisper's `decode_audio` does the same steps but returns the whole recording as
    one array: about 690 MB for three hours, on top of the model.
    """
    import av

    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    fifo = av.audio.fifo.AudioFifo()

    def resampled(frame) -> Iterator[np.ndarray]:
        for out in resampler.resample(frame):  # None flushes what the resampler still holds
            yield out.to_ndarray().reshape(-1).astype(np.float32) / 32768.0

    with av.open(str(path), mode="r", metadata_errors="ignore") as container:
        frames = container.decode(audio=0)
        while True:
            try:
                frame = next(frames)
            except StopIteration:
                break
            except av.error.InvalidDataError:  # one broken packet: skip it
                continue
            frame.pts = None  # ignore broken timestamps
            fifo.write(frame)
            if fifo.samples >= 500_000:
                yield from resampled(fifo.read())
        if fifo.samples:
            yield from resampled(fifo.read())
        yield from resampled(None)


def _cut(blocks: Iterable[np.ndarray], skip: int) -> Iterator[tuple[int, np.ndarray, bool]]:
    """Regroup decoded blocks into (first sample, audio, is it the last) pieces, leaving out
    the first `skip` samples. Only about one piece is in memory at a time."""
    size = PIECE_S * SAMPLE_RATE
    held: list[np.ndarray] = []
    length, start = 0, skip
    for block in blocks:
        if skip:
            dropped = min(skip, len(block))
            block, skip = block[dropped:], skip - dropped
        held.append(block)
        length += len(block)
        while length > size:
            audio = np.concatenate(held)
            end = split_points(audio, PIECE_S)[0][1]
            yield start, audio[:end], False
            held, length, start = [audio[end:]], len(audio) - end, start + end
    if length:
        yield start, np.concatenate(held), True


class WhisperTranscriber:
    """faster-whisper: Whisper re-implemented on CTranslate2, int8-quantised for CPU."""

    def __init__(self, model, decode: Callable[[Path], Iterable[np.ndarray]] = _decode) -> None:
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
        """The whole recording at once (the integration tests and one-off use)."""
        pieces = list(self.pieces(path))
        return Transcript(
            round(pieces[-1].end_s, 2) if pieces else 0.0,
            next((p.language for p in pieces if p.language), None),
            [s for p in pieces for s in p.segments],
        )

    def pieces(
        self, path: Path, start_s: float = 0.0, language: str | None = None
    ) -> Iterator[Piece]:
        def blocks():  # so that a failure to even open the file happens inside the `try`
            yield from self._decode(path)

        cut = _cut(blocks(), round(start_s * SAMPLE_RATE))
        while True:
            try:
                item = next(cut, None)
            except Exception as exc:
                # PyAV raises av.error.* (InvalidDataError, FileNotFoundError...). We do not
                # name them: anything from av that fails while decoding means "not usable".
                if type(exc).__module__.startswith("av"):
                    raise MediaError(f"Could not read this video: {exc}") from exc
                raise
            if item is None:
                return
            first, audio, last = item
            segments, info = self._model.transcribe(
                audio,
                # Detected in the first piece that has speech, then kept: a short or noisy
                # piece on its own could be mistaken for another language.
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
            offset, limit = first / SAMPLE_RATE, (first + len(audio)) / SAMPLE_RATE
            found = [
                Segment(*_clamp(offset + s.start, offset + s.end, limit), s.text.strip())
                for s in segments
                if s.text.strip()
            ]
            if found:
                language = info.language
            log.info("transcribed up to %.0f s (%d segments)", limit, len(found))
            yield Piece(limit, language, found, last)


def _clamp(start: float, end: float, duration: float) -> tuple[float, float]:
    start = min(max(start, 0.0), duration)
    end = min(max(end, start), duration)
    return round(start, 2), round(end, 2)
