"""WhisperTranscriber's own logic, with a fake model object (no model download, no audio)."""

from types import SimpleNamespace as NS

import numpy as np
import pytest

from omnilens_api.ingest.transcribe import (
    SAMPLE_RATE,
    MediaError,
    WhisperTranscriber,
    split_points,
)


class FakeModel:
    def __init__(self, segments, duration=30.0, error=None):
        self.segments, self.duration, self.error = segments, duration, error
        self.kwargs = None
        self.lengths_s = []  # seconds of audio per call

    def transcribe(self, audio, **kwargs):
        self.kwargs = kwargs
        self.lengths_s.append(len(audio) / SAMPLE_RATE)
        if self.error:
            raise self.error
        return iter(self.segments), NS(duration=self.duration, language="en")


def seg(start, end, text):
    return NS(start=start, end=end, text=text)


def run(model, decode_error=None):
    from pathlib import Path

    def decode(path):
        if decode_error:
            raise decode_error
        return [np.zeros(round(model.duration * SAMPLE_RATE), dtype=np.float32)]

    return WhisperTranscriber(model, decode).transcribe(Path("x.mp4"))


def test_segments_are_trimmed_stripped_and_empty_ones_dropped():
    out = run(
        FakeModel([seg(0.0, 4.123, "  Hello there. "), seg(4.2, 6.0, "   "), seg(6, 9, "Bye")])
    )
    assert [(s.start_s, s.end_s, s.text) for s in out.segments] == [
        (0.0, 4.12, "Hello there."),
        (6.0, 9.0, "Bye"),
    ]
    assert out.duration_s == 30.0 and out.language == "en"


def test_timestamps_past_the_end_of_the_audio_are_clamped_to_the_duration():
    # Real Whisper output: a last segment ending at 45.2 s in a 44.16 s video.
    out = run(FakeModel([seg(31.5, 45.2, "Finally the office move.")], duration=44.16))
    assert out.segments[0].end_s == 44.16


def test_negative_or_inverted_timestamps_are_repaired():
    out = run(FakeModel([seg(-0.3, 2.0, "a"), seg(10.0, 8.0, "b")]))
    assert (out.segments[0].start_s, out.segments[0].end_s) == (0.0, 2.0)
    assert out.segments[1].end_s >= out.segments[1].start_s


def test_voice_activity_detection_is_on_and_previous_text_conditioning_is_off():
    model = FakeModel([seg(0, 1, "x")])
    run(model)
    assert model.kwargs["vad_filter"] is True
    assert model.kwargs["condition_on_previous_text"] is False


def test_pyav_errors_become_a_permanent_media_error():
    pyav_error = type("InvalidDataError", (Exception,), {"__module__": "av.error"})
    with pytest.raises(MediaError, match="Could not read this video"):
        run(FakeModel([]), decode_error=pyav_error("moov atom not found"))


def test_other_errors_are_not_disguised_as_bad_media():
    # A bug or a transient failure must stay retryable, not be reported as "bad file".
    with pytest.raises(RuntimeError):
        run(FakeModel([], error=RuntimeError("out of memory")))


def test_a_long_recording_is_transcribed_in_pieces_with_times_from_its_start():
    # 25 minutes: 3 pieces. The fake finds one phrase 1-2 s into each.
    model = FakeModel([seg(1.0, 2.0, "Hi.")], duration=1500.0)
    out = run(model)
    assert len(model.lengths_s) == 3 and max(model.lengths_s) <= 600
    assert sum(model.lengths_s) == pytest.approx(1500)
    second = model.lengths_s[0]
    assert [s.start_s for s in out.segments] == pytest.approx(
        [1.0, 1.0 + second, 1.0 + second + model.lengths_s[1]], abs=0.01
    )
    assert out.duration_s == 1500.0
    assert model.kwargs["language"] == "en"  # detected in the first piece, then kept


def test_pieces_are_cut_at_a_pause_and_lose_no_audio():
    audio = np.full(25 * SAMPLE_RATE, 0.5, dtype=np.float32)
    audio[int(8.0 * SAMPLE_RATE) : int(8.2 * SAMPLE_RATE)] = 0  # a pause at 8 s
    pieces = split_points(audio, piece_s=10)
    assert 8.0 <= pieces[0][1] / SAMPLE_RATE <= 8.2
    assert pieces[0][0] == 0 and pieces[-1][1] == len(audio)
    assert all(a[1] == b[0] for a, b in zip(pieces, pieces[1:], strict=False))
    assert all(end - start <= 10 * SAMPLE_RATE for start, end in pieces)


def test_a_short_or_empty_recording_is_one_piece():
    assert split_points(np.zeros(5, dtype=np.float32)) == [(0, 5)]
    assert split_points(np.zeros(0, dtype=np.float32)) == [(0, 0)]
