"""Group Whisper's short segments into time windows that are worth embedding.

Whisper returns one segment per phrase (2-8 s). "Yes, let's do that." embedded alone means
nothing, so consecutive segments are merged into windows of about 30 seconds. Each window keeps
the start of its first segment and the end of its last, so a citation can say "at 02:15" and
the player can seek to it (step 7).

Rules (mirror the PDF chunker in chunking.py):
- A window is cut only BETWEEN segments, never in the middle of a phrase.
- A window stops growing when it would pass `target_s` seconds or `max_chars` characters,
  whichever comes first. A fast speaker fills 1,000 characters well before a minute.
- Consecutive windows share one segment (the overlap), so an idea that crosses a cut still
  appears whole in at least one window.
- Every window contains at least one segment the previous window did not, so this always ends.
"""

from dataclasses import dataclass

from omnilens_api.ingest.transcribe import Segment

# 30 s, not 60: a citation seeks the player to the START of a chunk, so a window's length is
# how early the jump can land. ~30 s is ~75 spoken words: still enough context to embed.
# Starting value; step 8 measures it against seeking to the best segment inside a chunk.
DEFAULT_TARGET_S = 30.0
DEFAULT_MAX_CHARS = 1000


@dataclass(frozen=True)
class VideoChunk:
    chunk_index: int  # position in the video, 0-based
    content: str
    start_s: float
    end_s: float
    # The sentences this window was built from, each with its own time. start_s/end_s only say
    # where the WINDOW is; these say where each sentence is, which is what a citation needs.
    segments: list[Segment]


def window_segments(
    segments: list[Segment],
    target_s: float = DEFAULT_TARGET_S,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> list[VideoChunk]:
    """Merge `segments` (in time order) into overlapping windows. Pure: no I/O."""
    chunks: list[VideoChunk] = []
    n = len(segments)
    start = 0
    while start < n:
        # A window always takes its first segment, even one longer than the limits.
        end = start + 1
        chars = len(segments[start].text)
        while end < n:
            chars_with_next = chars + 1 + len(segments[end].text)  # +1 for the joining space
            span = segments[end].end_s - segments[start].start_s
            if span > target_s or chars_with_next > max_chars:
                break
            chars = chars_with_next
            end += 1

        window = segments[start:end]
        chunks.append(
            VideoChunk(
                chunk_index=len(chunks),
                content=" ".join(s.text for s in window),
                start_s=window[0].start_s,
                end_s=window[-1].end_s,
                segments=window,
            )
        )
        if end >= n:
            break
        # Next window starts at the last segment of this one (the overlap). A one-segment
        # window cannot overlap, or it would never advance.
        start = end - 1 if end - start > 1 else end
    return chunks


def format_time(seconds: float) -> str:
    """92.4 -> '01:32'; 3725 -> '1:02:05'. What a citation shows to a human."""
    total = int(seconds)
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
