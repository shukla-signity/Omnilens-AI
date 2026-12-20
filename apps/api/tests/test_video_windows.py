"""Pure tests for `window_segments`: no database, no model, no video."""

import pytest

from omnilens_api.ingest.transcribe import Segment
from omnilens_api.ingest.video import format_time, window_segments


def segs(n: int, length: float = 5.0, text: str = "word") -> list[Segment]:
    """n back-to-back segments of `length` seconds each, texts 'word0', 'word1', ..."""
    return [Segment(i * length, (i + 1) * length, f"{text}{i}") for i in range(n)]


def test_no_segments_means_no_chunks():
    assert window_segments([]) == []


def test_short_video_is_one_chunk_covering_everything():
    (chunk,) = window_segments(segs(4))
    assert chunk.content == "word0 word1 word2 word3"
    assert (chunk.start_s, chunk.end_s) == (0.0, 20.0)
    assert chunk.chunk_index == 0


def test_windows_never_exceed_the_target_duration():
    chunks = window_segments(segs(40), target_s=30)  # 40 x 5 s = 200 s
    assert len(chunks) > 1
    assert all(c.end_s - c.start_s <= 30 for c in chunks)


def test_consecutive_windows_overlap_by_exactly_one_segment():
    chunks = window_segments(segs(20), target_s=30)
    for a, b in zip(chunks, chunks[1:], strict=False):
        assert b.start_s == a.end_s - 5.0  # the next window re-starts at a's last segment
        assert a.content.split()[-1] == b.content.split()[0]


def test_every_segment_lands_in_at_least_one_chunk_and_the_ends_are_exact():
    segments = segs(33)
    chunks = window_segments(segments, target_s=25)
    covered = " ".join(c.content for c in chunks)
    assert all(s.text in covered.split() for s in segments)
    assert chunks[0].start_s == segments[0].start_s
    assert chunks[-1].end_s == segments[-1].end_s


def test_chunk_indexes_count_up_from_zero():
    chunks = window_segments(segs(30), target_s=20)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


def test_character_limit_cuts_a_window_before_the_time_limit():
    long_text = "x" * 400  # 3 of these exceed 1000 chars, but only 15 s of the 60 s target
    chunks = window_segments(segs(6, text=long_text), target_s=60, max_chars=1000)
    assert all(len(c.content) <= 1000 for c in chunks)
    assert len(chunks) > 1


def test_a_single_segment_longer_than_the_limits_still_becomes_a_chunk_and_progress_continues():
    segments = [Segment(0, 100, "y" * 3000), Segment(100, 105, "tail")]
    chunks = window_segments(segments, target_s=30, max_chars=1000)
    assert [c.content for c in chunks] == ["y" * 3000, "tail"]  # no overlap: it would not advance


def test_two_segment_windows_overlap_and_always_terminate():
    # Two 5 s segments span exactly 10 s, three span 15 s: every window holds exactly 2, the
    # worst case for the overlap rule (the second segment of one window starts the next).
    chunks = window_segments(segs(10), target_s=10)
    assert len(chunks) == 9  # (0,1) (1,2) ... (8,9)
    assert chunks[-1].end_s == 50.0


def test_a_target_shorter_than_one_segment_gives_one_chunk_per_segment_without_overlap():
    chunks = window_segments(segs(10), target_s=6)
    assert [c.content for c in chunks] == [f"word{i}" for i in range(10)]


def test_gaps_between_segments_count_towards_the_duration():
    # speech, 5 minutes of silence (VAD removed it), speech: the window must not span the gap
    segments = [Segment(0, 5, "before"), Segment(300, 305, "after")]
    chunks = window_segments(segments, target_s=60)
    assert [c.content for c in chunks] == ["before", "after"]


@pytest.mark.parametrize(
    ("seconds", "shown"),
    [(0, "00:00"), (9.9, "00:09"), (92.4, "01:32"), (3599, "59:59"), (3725, "1:02:05")],
)
def test_format_time(seconds, shown):
    assert format_time(seconds) == shown
