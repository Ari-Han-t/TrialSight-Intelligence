import pytest

from app.services.retrieval import RRF_K, rrf_fuse, to_or_query


def test_rrf_scores_match_formula():
    fused = dict(rrf_fuse([[1, 2, 3], [3, 1, 4]]))
    assert fused[1] == pytest.approx(1 / (RRF_K + 1) + 1 / (RRF_K + 2))
    assert fused[3] == pytest.approx(1 / (RRF_K + 3) + 1 / (RRF_K + 1))
    assert fused[2] == pytest.approx(1 / (RRF_K + 2))
    assert fused[4] == pytest.approx(1 / (RRF_K + 3))


def test_rrf_order_and_ties_deterministic():
    fused = rrf_fuse([[10, 20], [20, 10]])
    assert [i for i, _ in fused] == [10, 20]  # equal scores keep first-seen order
    assert [i for i, _ in rrf_fuse([[1, 2, 3], [3, 1]])][0] == 1


def test_rrf_single_and_empty():
    assert rrf_fuse([]) == []
    assert [i for i, _ in rrf_fuse([[5, 6]])] == [5, 6]


def test_to_or_query():
    assert to_or_query("What was the primary outcome?") == "what or was or the or primary or outcome"
    assert to_or_query("  ") == ""
    assert to_or_query("hazard ratio (95% CI) 0.72, hazard") == "hazard or ratio or 95 or ci or 0 or 72"


def test_weighted_rrf_matches_formula_and_equal_weights_equal_rrf_order():
    from app.services.retrieval import rank_norm_fuse, weighted_rrf_fuse

    r = [[1, 2, 3], [3, 1, 4]]
    w = dict(weighted_rrf_fuse(r, [2.0, 1.0]))
    assert w[1] == pytest.approx(2 / (RRF_K + 1) + 1 / (RRF_K + 2))
    assert w[3] == pytest.approx(2 / (RRF_K + 3) + 1 / (RRF_K + 1))
    assert [i for i, _ in weighted_rrf_fuse(r, [1.0, 1.0])] == [i for i, _ in rrf_fuse(r)]
    assert [i for i, _ in weighted_rrf_fuse(r, [10.0, 0.1])][0] == 1  # the heavily weighted ranker decides
    n = dict(rank_norm_fuse([[1, 2], [2, 3]], [1.0, 1.0]))
    assert n[1] == pytest.approx(1.0) and n[2] == pytest.approx(0.5 + 1.0) and n[3] == pytest.approx(0.5)
