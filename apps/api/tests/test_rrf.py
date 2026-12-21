"""Reciprocal Rank Fusion is a pure function: test it with hand-computed ranks."""

from omnilens_api.retrieval import Hit, fuse_rrf


def hit(chunk_id: int) -> Hit:
    return Hit(chunk_id, 1, "a.pdf", 1, chunk_id, f"c{chunk_id}", 0.5)


def ids(hits: list[Hit]) -> list[int]:
    return [h.chunk_id for h in hits]


def test_chunk_found_by_both_lists_beats_chunks_found_by_one():
    # dense: 1,2,3   keyword: 3,4,1.  Chunk 1: 1/61+1/63, chunk 3: 1/63+1/61 (tie, 1 seen first)
    fused = fuse_rrf([[hit(1), hit(2), hit(3)], [hit(3), hit(4), hit(1)]])
    assert ids(fused)[:2] == [1, 3]
    assert set(ids(fused)) == {1, 2, 3, 4}


def test_single_list_keeps_its_order():
    assert ids(fuse_rrf([[hit(5), hit(6), hit(7)]])) == [5, 6, 7]


def test_scores_match_the_formula():
    # chunk 2 is rank 2 in one list and rank 1 in the other: 1/62 + 1/61 > chunk 1 at 1/61
    fused = fuse_rrf([[hit(1), hit(2)], [hit(2)]])
    assert ids(fused) == [2, 1]


def test_limit_and_empty_inputs():
    assert fuse_rrf([]) == []
    assert fuse_rrf([[], []]) == []
    assert ids(fuse_rrf([[hit(1), hit(2), hit(3)]], limit=2)) == [1, 2]


def test_duplicates_are_returned_once():
    assert ids(fuse_rrf([[hit(1)], [hit(1)], [hit(1)]])) == [1]
