"""The REAL decoder (PyAV) and the REAL Whisper model on a genuine MP4. Only runs where
faster-whisper is installed:   uv run --group whisper pytest tests/test_whisper_integration.py
CI skips it (it does not install the whisper group); everything else is covered by fakes.

Uses the `tiny` model (~75 MB) to keep it quick. The files are built here with PyAV, so no
test asset is checked into git and no ffmpeg binary is needed.

Why this test exists: faster-whisper 1.2.1 calls `av.open(..., metadata_errors=...)`, which PyAV
19 removed. A fake model never touches the decoder, so only this test would have caught it.
"""

import pytest

pytest.importorskip("faster_whisper")

import av  # noqa: E402
import numpy as np  # noqa: E402

from omnilens_api.config import embedding_cache_dir  # noqa: E402
from omnilens_api.ingest.transcribe import MediaError, WhisperTranscriber  # noqa: E402


def write_mp4(path, seconds: float, loud: bool = False) -> None:
    """A real MP4: a tiny black video track plus a 16 kHz mono AAC audio track."""
    rate = 16000
    with av.open(str(path), mode="w") as out:
        video = out.add_stream("libx264", rate=5)
        video.width, video.height, video.pix_fmt = 64, 64, "yuv420p"
        audio = out.add_stream("aac", rate=rate)
        audio.layout = "mono"
        for _ in range(int(seconds * 5)):
            for packet in video.encode(av.VideoFrame(64, 64, "yuv420p")):
                out.mux(packet)
        samples = np.random.default_rng(0).uniform(-1, 1, int(seconds * rate)) * (
            0.5 if loud else 0
        )
        for i in range(0, len(samples), 1024):
            block = samples[i : i + 1024].astype(np.float32)[None, :]
            frame = av.AudioFrame.from_ndarray(block, format="fltp", layout="mono")
            frame.sample_rate = rate
            for packet in audio.encode(frame):
                out.mux(packet)
        for stream in (video, audio):
            for packet in stream.encode():
                out.mux(packet)


@pytest.fixture(scope="module")
def transcriber():
    return WhisperTranscriber.load("tiny", embedding_cache_dir())


def test_a_real_mp4_is_decoded_and_its_duration_is_measured(transcriber, tmp_path):
    write_mp4(tmp_path / "silent.mp4", seconds=5)
    result = transcriber.transcribe(tmp_path / "silent.mp4")
    assert result.duration_s == pytest.approx(5.0, abs=0.5)
    assert result.segments == []  # silence: VAD removes it and Whisper invents nothing


def test_garbage_with_an_mp4_header_is_a_media_error_not_a_crash(transcriber, tmp_path):
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 200)
    with pytest.raises(MediaError, match="Could not read this video"):
        transcriber.transcribe(bad)


# ---- P3.5 step 6: audio-only files and WebM ------------------------------------------
# Each file is written by a REAL encoder, so these check two things fakes can't: that the
# upload check's byte signatures match what encoders actually produce, and that the
# decoder reads the format.


def write_audio(path, container: str, codec: str, seconds: float = 4.0, rate: int = 16000):
    """A real audio-only file: silence in the given container/codec."""
    options = {"brand": "M4A "} if container == "ipod" else {}
    with av.open(str(path), mode="w", format=container, options=options) as out:
        stream = out.add_stream(codec, rate=rate if codec != "libopus" else 48000)
        stream.layout = "mono"
        fmt = {"pcm_s16le": "s16", "libmp3lame": "s16p", "libopus": "s16"}.get(codec, "fltp")
        dtype = np.int16 if fmt.startswith("s16") else np.float32
        total = int(seconds * stream.rate)
        step = stream.codec_context.frame_size or 1024
        for i in range(0, total, step):
            n = min(step, total - i)
            frame = av.AudioFrame.from_ndarray(
                np.zeros((1, n), dtype=dtype), format=fmt, layout="mono"
            )
            frame.sample_rate = stream.rate
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)


@pytest.mark.parametrize(
    ("name", "container", "codec", "expected"),
    [
        ("a.mp3", "mp3", "libmp3lame", ("audio", "audio/mpeg")),
        ("a.wav", "wav", "pcm_s16le", ("audio", "audio/wav")),
        ("a.m4a", "ipod", "aac", ("audio", "audio/mp4")),
        ("a.webm", "webm", "libopus", ("video", "video/webm")),
    ],
    ids=["mp3", "wav", "m4a", "webm"],
)
def test_real_audio_files_are_recognised_and_decoded(
    transcriber, tmp_path, name, container, codec, expected
):
    from omnilens_api.routes.documents import _sniff

    path = tmp_path / name
    write_audio(path, container, codec)
    assert _sniff(path.read_bytes()[: 1024 * 1024]) == expected
    result = transcriber.transcribe(path)
    assert result.duration_s == pytest.approx(4.0, abs=0.5)
