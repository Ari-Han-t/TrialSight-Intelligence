"""Effect measures for two-arm binary outcomes. Deterministic Python: the model never does arithmetic.

Methods (95% CI unless `confidence` says otherwise):
- RR  : risk ratio, Katz log method. SE(ln RR) = sqrt(1/a - 1/n1 + 1/c - 1/n2).
- OR  : odds ratio, Woolf (Wald on the log scale). SE(ln OR) = sqrt(1/a + 1/b + 1/c + 1/d).
- RD  : risk difference, Wald. SE = sqrt(p1(1-p1)/n1 + p2(1-p2)/n2).
- NNT : 1 / |RD|; the CI is the reciprocal of the RD CI and is only finite when the RD CI excludes 0.
a, c = events in the intervention / comparator arm; n1, n2 = arm sizes; b = n1 - a; d = n2 - c.
Zero cells: a Haldane-Anscombe 0.5 continuity correction is applied (and reported)."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from statistics import NormalDist

KINDS = ("RR", "OR", "RD", "NNT")


@dataclass(frozen=True)
class EffectResult:
    kind: str
    estimate: float
    ci_low: float | None
    ci_high: float | None
    confidence: float = 0.95
    method: str = ""
    se_log: float | None = None  # SE of ln(estimate) for ratio measures
    risk_intervention: float | None = None
    risk_comparator: float | None = None
    continuity_correction: bool = False
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = asdict(self)
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}


def _z(confidence: float) -> float:
    return NormalDist().inv_cdf(0.5 + confidence / 2)


def _validate(events_i: int, n_i: int, events_c: int, n_c: int) -> None:
    for name, v in (("events_intervention", events_i), ("n_intervention", n_i), ("events_comparator", events_c), ("n_comparator", n_c)):
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError(f"{name} must be an integer count")
    if n_i <= 0 or n_c <= 0:
        raise ValueError("arm sizes must be positive")
    if not (0 <= events_i <= n_i) or not (0 <= events_c <= n_c):
        raise ValueError("events must be between 0 and the arm size")


def compute_effect(
    kind: str, events_intervention: int, n_intervention: int, events_comparator: int, n_comparator: int, confidence: float = 0.95
) -> EffectResult:
    kind = kind.upper()
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if not 0.5 < confidence < 1:
        raise ValueError("confidence must be between 0.5 and 1")
    a, n1, c, n2 = events_intervention, n_intervention, events_comparator, n_comparator
    _validate(a, n1, c, n2)
    z = _z(confidence)
    p1, p2 = a / n1, c / n2
    notes: list[str] = []

    if kind in ("RD", "NNT"):
        rd = p1 - p2
        se = math.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2)
        lo, hi = rd - z * se, rd + z * se
        if kind == "RD":
            return EffectResult("RD", rd, lo, hi, confidence, "Wald", risk_intervention=p1, risk_comparator=p2)
        if rd == 0:
            return EffectResult("NNT", math.inf, None, None, confidence, "1/|RD|", risk_intervention=p1, risk_comparator=p2,
                                notes=["risk difference is 0: NNT is infinite"])
        nnt = 1 / abs(rd)
        if lo > 0 or hi < 0:
            ci = sorted((1 / abs(lo), 1 / abs(hi)))
            ci_low, ci_high = ci[0], ci[1]
        else:
            ci_low = ci_high = None
            notes.append("the confidence interval of the risk difference includes 0, so the NNT interval is not finite")
        notes.append("fewer events with the intervention (NNT)" if rd < 0 else "more events with the intervention (NNH)")
        return EffectResult("NNT", nnt, ci_low, ci_high, confidence, "1/|RD|, interval from the Wald RD interval",
                            risk_intervention=p1, risk_comparator=p2, notes=notes)

    if a == 0 and c == 0:
        raise ValueError("no events in either arm: the ratio is not estimable")
    corrected = False
    if kind == "RR":
        if a == 0 or c == 0:
            a_, c_, n1_, n2_ = a + 0.5, c + 0.5, n1 + 1, n2 + 1
            corrected = True
            notes.append("0.5 continuity correction applied (zero events in an arm)")
        else:
            a_, c_, n1_, n2_ = a, c, n1, n2
        est = (a_ / n1_) / (c_ / n2_)
        se = math.sqrt(1 / a_ - 1 / n1_ + 1 / c_ - 1 / n2_)
        method = "Katz log method"
    else:
        b, d = n1 - a, n2 - c
        if min(a, b, c, d) == 0:
            a_, b_, c_, d_ = a + 0.5, b + 0.5, c + 0.5, d + 0.5
            corrected = True
            notes.append("0.5 continuity correction applied (zero cell)")
        else:
            a_, b_, c_, d_ = a, b, c, d
        est = (a_ * d_) / (b_ * c_)
        se = math.sqrt(1 / a_ + 1 / b_ + 1 / c_ + 1 / d_)
        method = "Woolf (Wald on the log scale)"
    log_est = math.log(est)
    return EffectResult(kind, est, math.exp(log_est - z * se), math.exp(log_est + z * se), confidence, method, se_log=se,
                        risk_intervention=p1, risk_comparator=p2, continuity_correction=corrected, notes=notes)


# ------------------------------------------------------------------------ pooling

@dataclass(frozen=True)
class PooledResult:
    estimate: float
    ci_low: float
    ci_high: float
    q: float
    df: int
    i_squared: float
    k: int
    weights: list[float]  # share of total weight per study, same order as the input


def se_from_ci(ci_low: float, ci_high: float, confidence: float = 0.95) -> float:
    """SE on the log scale from a reported ratio CI."""
    if ci_low <= 0 or ci_high <= ci_low:
        raise ValueError("a ratio CI must satisfy 0 < low < high")
    return (math.log(ci_high) - math.log(ci_low)) / (2 * _z(confidence))


def pool_fixed_effect(log_estimates: list[float], ses: list[float], confidence: float = 0.95) -> PooledResult:
    """Fixed-effect inverse-variance pooling on the log scale. Q is Cochran's Q, I^2 = max(0, (Q - df) / Q)."""
    if len(log_estimates) != len(ses) or len(ses) < 2:
        raise ValueError("pooling needs at least two studies")
    if any(se <= 0 for se in ses):
        raise ValueError("standard errors must be positive")
    w = [1 / se**2 for se in ses]
    total = sum(w)
    pooled = sum(wi * th for wi, th in zip(w, log_estimates)) / total
    se_p = math.sqrt(1 / total)
    q = sum(wi * (th - pooled) ** 2 for wi, th in zip(w, log_estimates))
    df = len(ses) - 1
    i2 = max(0.0, (q - df) / q) if q > 0 else 0.0
    z = _z(confidence)
    return PooledResult(math.exp(pooled), math.exp(pooled - z * se_p), math.exp(pooled + z * se_p), q, df, i2, len(ses), [wi / total for wi in w])
