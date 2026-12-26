"""Topic segmentation: pure functions on hand-made vectors, no model."""

import pytest

from omnilens_api.ingest.topics import depth_scores, gap_similarities, topic_groups
from omnilens_api.ingest.transcribe import Segment

A, B, C = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]


def talk(*topics: tuple[list[float], int], length: float = 5.0):
    """Sentences of `length` s; each (vector, count) is a run of sentences on one topic."""
    segments, vectors = [], []
    for vector, count in topics:
        for _ in range(count):
            i = len(segments)
            segments.append(Segment(i * length, (i + 1) * length, f"sentence {i}"))
            vectors.append(vector)
    return segments, vectors


def test_similarity_is_one_inside_a_topic_and_drops_at_the_change():
    _, vectors = talk((A, 6), (B, 6))
    sims = gap_similarities(vectors, window=3)
    assert sims[3] == pytest.approx(1.0)  # both sides are topic A
    assert sims[6] < 0.1  # the gap between A and B
    assert sims[6] == min(sims[1:])


def test_depth_is_highest_at_the_valley_and_zero_on_flat_ground():
    _, vectors = talk((A, 6), (B, 6))
    depth = depth_scores(gap_similarities(vectors, window=3))
    assert depth[6] == max(depth) > 0.5
    assert depth[2] == pytest.approx(0.0)


def test_two_topics_are_cut_exactly_where_the_subject_changes():
    segments, vectors = talk((A, 8), (B, 8))
    groups = topic_groups(segments, vectors, min_s=10, window=3)
    assert [len(g) for g in groups] == [8, 8]
    assert groups[0][-1].text == "sentence 7" and groups[1][0].text == "sentence 8"


def test_three_topics_give_three_groups_covering_every_sentence_once():
    segments, vectors = talk((A, 8), (B, 8), (C, 8))
    groups = topic_groups(segments, vectors, min_s=10, window=3)
    assert [len(g) for g in groups] == [8, 8, 8]
    assert [s for g in groups for s in g] == segments


def test_a_single_topic_stays_in_one_group_when_it_fits():
    segments, vectors = talk((A, 12))
    assert len(topic_groups(segments, vectors, min_s=10, max_s=90)) == 1


def test_no_group_is_shorter_than_min_s():
    # A topic change after only 3 sentences (15 s) would leave a 15 s runt: it is not cut.
    segments, vectors = talk((A, 3), (B, 12))
    groups = topic_groups(segments, vectors, min_s=20, window=2)
    assert all(g[-1].end_s - g[0].start_s >= 20 for g in groups)


def test_an_over_long_topic_is_split_at_its_deepest_valley_instead_of_kept_whole():
    segments, vectors = talk((A, 60))  # 300 s of one topic
    groups = topic_groups(segments, vectors, min_s=20, max_s=90)
    assert len(groups) >= 4
    assert all(20 <= g[-1].end_s - g[0].start_s <= 90 for g in groups)  # split parts are no runts
    assert [s for g in groups for s in g] == segments


def test_the_character_limit_also_forces_a_split():
    segments, vectors = talk((A, 20))
    groups = topic_groups(segments, vectors, min_s=5, max_s=1000, max_chars=100)
    assert len(groups) > 1 and all(sum(len(s.text) + 1 for s in g) <= 100 for g in groups)


def test_edge_cases():
    assert topic_groups([], []) == []
    one = [Segment(0, 5, "hi")]
    assert topic_groups(one, [A]) == [one]
    with pytest.raises(ValueError):
        topic_groups(one, [A, B])


def test_a_cut_never_lands_in_the_middle_of_a_sentence():
    segments, vectors = talk((A, 8), (B, 8))
    # The topic really changes before segment 8, but segment 7 ends mid-sentence (no full stop):
    # the cut must move to the nearest allowed gap instead of splitting the sentence.
    segments = [
        Segment(s.start_s, s.end_s, s.text + ("." if i != 7 else " and"))
        for i, s in enumerate(segments)
    ]
    groups = topic_groups(segments, vectors, min_s=10, window=3)
    assert len(groups) >= 1
    for g in groups[:-1]:
        assert g[-1].text.endswith(".")


def test_a_transcript_with_no_punctuation_at_all_can_still_be_cut():
    segments, vectors = talk((A, 8), (B, 8))
    assert all(not s.text.endswith(".") for s in segments)
    assert [len(g) for g in topic_groups(segments, vectors, min_s=10, window=3)] == [8, 8]
