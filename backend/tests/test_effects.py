"""Effect measures against hand-calculated values (formulas in app/agent/effects.py)."""

import math

import pytest

from app.agent.effects import compute_effect, pool_fixed_effect, se_from_ci


def approx(x, tol=5e-4):
    return pytest.approx(x, abs=tol)


def test_risk_ratio_katz():
    # 20/100 vs 40/100: RR = 0.5; SE(ln RR) = sqrt(1/20 - 1/100 + 1/40 - 1/100) = 0.23452
    r = compute_effect("RR", 20, 100, 40, 100)
    assert r.estimate == approx(0.5) and r.se_log == approx(0.23452)
    assert (r.ci_low, r.ci_high) == (approx(0.3158), approx(0.7918))
    assert not r.continuity_correction


def test_odds_ratio_woolf():
    # [[10, 20], [5, 40]]: OR = (10*40)/(20*5) = 4; SE = sqrt(1/10 + 1/20 + 1/5 + 1/40) = 0.61237
    r = compute_effect("OR", 10, 30, 5, 45)
    assert r.estimate == approx(4.0) and r.se_log == approx(0.61237)
    assert (r.ci_low, r.ci_high) == (approx(1.2045), approx(13.2835))


def test_risk_difference_and_nnt():
    rd = compute_effect("RD", 20, 100, 40, 100)
    assert rd.estimate == approx(-0.2) and (rd.ci_low, rd.ci_high) == (approx(-0.3240), approx(-0.0760))
    nnt = compute_effect("NNT", 20, 100, 40, 100)
    assert nnt.estimate == approx(5.0) and (nnt.ci_low, nnt.ci_high) == (approx(3.0868), approx(13.1508))
    assert any("NNT" in n for n in nnt.notes)


def test_nnt_interval_not_finite_when_rd_ci_includes_zero():
    r = compute_effect("NNT", 10, 100, 14, 100)
    assert r.estimate == approx(25.0) and r.ci_low is None and r.ci_high is None
    assert any("not finite" in n for n in r.notes)


def test_nnh_note_when_more_events_on_treatment():
    assert any("NNH" in n for n in compute_effect("NNT", 40, 100, 20, 100).notes)


def test_zero_cell_continuity_correction_is_reported():
    r = compute_effect("RR", 0, 50, 3, 50)
    assert r.continuity_correction and r.estimate == approx((0.5 / 51) / (3.5 / 51), 1e-3)
    assert compute_effect("OR", 0, 50, 3, 50).continuity_correction


def test_invalid_input():
    with pytest.raises(ValueError):
        compute_effect("RR", 0, 50, 0, 50)  # no events: not estimable
    with pytest.raises(ValueError):
        compute_effect("RR", 60, 50, 3, 50)
    with pytest.raises(ValueError):
        compute_effect("HR", 1, 10, 1, 10)
    with pytest.raises(ValueError):
        compute_effect("RR", 1, 0, 1, 10)
    with pytest.raises(ValueError):
        compute_effect("RR", 1.5, 10, 1, 10)  # type: ignore[arg-type]


def test_confidence_level_changes_width():
    r90 = compute_effect("OR", 10, 30, 5, 45, confidence=0.90)
    r95 = compute_effect("OR", 10, 30, 5, 45)
    assert r90.ci_high - r90.ci_low < r95.ci_high - r95.ci_low


def test_se_from_reported_ci_round_trips():
    r = compute_effect("RR", 20, 100, 40, 100)
    assert se_from_ci(r.ci_low, r.ci_high) == approx(r.se_log, 1e-6)


def test_fixed_effect_pooling_two_equal_weight_studies():
    # Equal SE 0.2: pooled log = mean of the logs, SE = 0.2 / sqrt(2); Q = (t1 - t2)^2 / (2 * 0.04)
    t1, t2 = math.log(0.5), math.log(0.8)
    p = pool_fixed_effect([t1, t2], [0.2, 0.2])
    assert p.estimate == approx(math.sqrt(0.4), 1e-9)
    z, se = 1.959964, 0.2 / math.sqrt(2)
    assert p.ci_low == approx(math.exp((t1 + t2) / 2 - z * se), 1e-6)
    assert p.q == approx((t1 - t2) ** 2 / 0.08, 1e-9) and p.df == 1
    assert p.weights == [0.5, 0.5]
    assert p.i_squared == approx(max(0.0, (p.q - 1) / p.q), 1e-9)


def test_pooling_weights_follow_inverse_variance():
    p = pool_fixed_effect([0.0, math.log(2)], [0.1, 0.2])  # weights 100 and 25
    assert p.weights == [pytest.approx(0.8), pytest.approx(0.2)]
    assert p.estimate == approx(math.exp(0.2 * math.log(2)), 1e-9)
    with pytest.raises(ValueError):
        pool_fixed_effect([0.1], [0.1])
