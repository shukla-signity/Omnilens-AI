"""Cut a transcript where the SUBJECT changes, not every N seconds (TextTiling, Hearst 1997).

Why: a fixed 60 s cut lands in the middle of an explanation about half the time, so the
beginning of an idea sits in one parent and its conclusion in the next. A topic boundary is a
place where the sentences before and the sentences after are about different things.

How, in four steps (each is a small function below, so each can be tested alone):
1. Embed every sentence (the caller does this; any embedder works).
2. For every gap between two sentences, compare the AVERAGE meaning of the few sentences before
   it with the few after it (cosine similarity). Averaging a window of sentences matters: a
   single short sentence ("Stage 1.", "Right.") has a meaningless embedding on its own.
3. A gap is a topic boundary when its similarity is a deep VALLEY: much lower than the peaks on
   both sides. The "depth" score (how far below the nearest peak on each side) beats a plain
   threshold, because speakers differ in how similar their sentences normally are.
4. Keep only strong valleys that fall BETWEEN sentences (never mid-sentence), and enforce
   sizes: no parent shorter than `min_s` (a runt is not enough context to read) and none longer
   than `max_s` / `max_chars` (cut those at their own deepest valley).

Pure functions: no I/O, no model. The pipeline passes in the vectors.
"""

import math
import statistics

from omnilens_api.ingest.transcribe import Segment

DEFAULT_MIN_S = 20.0
DEFAULT_MAX_S = 90.0
DEFAULT_MAX_CHARS = 2500
DEFAULT_WINDOW = 5  # sentences averaged on each side of a gap (about 25 s of speech)
DEFAULT_SENSITIVITY = 0.5  # boundary if depth > mean + this * std of all depths


def _mean_vector(vectors: list[list[float]]) -> list[float]:
    n = len(vectors)
    return [sum(column) / n for column in zip(*vectors, strict=True)]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def gap_similarities(vectors: list[list[float]], window: int = DEFAULT_WINDOW) -> list[float]:
    """sims[i] = how alike the `window` sentences before gap i are to the `window` after it.

    Gap i sits between sentence i-1 and sentence i, so it exists for i = 1 .. n-1. sims[0] is
    a placeholder (1.0) so that indexes line up with sentence numbers. Near the ends the
    window is simply shorter.
    """
    n = len(vectors)
    sims = [1.0] * n
    for i in range(1, n):
        left = _mean_vector(vectors[max(0, i - window) : i])
        right = _mean_vector(vectors[i : i + window])
        sims[i] = _cosine(left, right)
    return sims


def depth_scores(sims: list[float]) -> list[float]:
    """How deep each gap's similarity valley is: (left peak - here) + (right peak - here).

    From a gap, walk left while similarity keeps rising to find the top of the hill on that
    side; do the same to the right. A gap at the bottom of a deep valley scores high; a gap on
    a slope or a flat stretch scores about 0.
    """
    n = len(sims)
    depths = [0.0] * n
    for i in range(1, n):
        left = sims[i]
        j = i - 1
        while j >= 1 and sims[j] >= left:
            left = sims[j]
            j -= 1
        right = sims[i]
        j = i + 1
        while j < n and sims[j] >= right:
            right = sims[j]
            j += 1
        depths[i] = (left - sims[i]) + (right - sims[i])
    return depths


_SENTENCE_END = (".", "?", "!", '."', '?"', '!"', ".)", "…")


def sentence_ends(segments: list[Segment]) -> list[bool]:
    """ends[i] is True when a cut BEFORE segment i would not split a sentence.

    Whisper's segments are phrases: "...you'll get the complete picture." can arrive as the
    second half of a sentence. A parent that opens mid-sentence reads badly and cites badly,
    so cuts are only allowed after a segment that ends with . ? or !. If the transcript has no
    such punctuation at all (some ASR output), every gap is allowed rather than none.
    """
    ends = [False] + [
        segments[i - 1].text.rstrip().endswith(_SENTENCE_END) for i in range(1, len(segments))
    ]
    return ends if any(ends) else [True] * len(segments)


def topic_groups(
    segments: list[Segment],
    vectors: list[list[float]],
    min_s: float = DEFAULT_MIN_S,
    max_s: float = DEFAULT_MAX_S,
    max_chars: int = DEFAULT_MAX_CHARS,
    window: int = DEFAULT_WINDOW,
    sensitivity: float = DEFAULT_SENSITIVITY,
) -> list[list[Segment]]:
    """Split `segments` into consecutive, non-overlapping groups, one per topic.

    `vectors[i]` is the embedding of `segments[i].text`.
    """
    n = len(segments)
    if n != len(vectors):
        raise ValueError("need exactly one vector per segment")
    if n < 2:
        return [list(segments)] if segments else []

    sims = gap_similarities(vectors, window)
    depth = depth_scores(sims)
    allowed = sentence_ends(segments)
    gaps = depth[1:]
    threshold = statistics.fmean(gaps) + sensitivity * statistics.pstdev(gaps)

    def duration(a: int, b: int) -> float:  # segments[a:b]
        return segments[b - 1].end_s - segments[a].start_s

    def chars(a: int, b: int) -> int:
        return sum(len(s.text) + 1 for s in segments[a:b])

    def parts_ok(cuts: list[int]) -> bool:
        edges = [0, *cuts, n]
        return all(duration(a, b) >= min_s for a, b in zip(edges, edges[1:], strict=False))

    # Strongest valleys first; a cut is kept only if every part stays at least `min_s` long.
    cuts: list[int] = []
    for i in sorted(
        (i for i in range(1, n) if allowed[i] and depth[i] > threshold), key=lambda i: -depth[i]
    ):
        trial = sorted([*cuts, i])
        if parts_ok(trial):
            cuts = trial

    def split_long(a: int, b: int) -> list[tuple[int, int]]:
        """Cut an over-long part at its own deepest valley, repeatedly, until it fits."""
        if (duration(a, b) <= max_s and chars(a, b) <= max_chars) or b - a < 2:
            return [(a, b)]
        inside = [i for i in range(a + 1, b) if allowed[i]] or list(range(a + 1, b))
        balanced = [i for i in inside if duration(a, i) >= min_s and duration(i, b) >= min_s]
        best = max(balanced or inside, key=lambda i: depth[i])
        return split_long(a, best) + split_long(best, b)

    edges = [0, *cuts, n]
    spans = [part for a, b in zip(edges, edges[1:], strict=False) for part in split_long(a, b)]
    return [segments[a:b] for a, b in spans]
