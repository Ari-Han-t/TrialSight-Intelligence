"""Forest-plot series from the stored evidence table.

Per study the effect comes from the extracted 2x2 counts (computed here, deterministically) or, when no
counts are available, from the effect estimate the paper reports (same measure only). Fixed-effect
inverse-variance pooling is optional and returned with an explicit caution."""

from __future__ import annotations

import math

from app.agent.effects import compute_effect, pool_fixed_effect, se_from_ci
from app.extraction.export import study_label

RATIO = ("RR", "OR", "HR")
MEASURES = ("RR", "OR", "RD", "HR")
POOL_CAUTION = (
    "Fixed-effect inverse-variance pooling of the primary outcomes as extracted. It assumes the studies estimate the same "
    "effect with the same outcome definition, comparator and follow-up; check that before using the pooled value. "
    "No random-effects model or subgroup analysis is provided."
)


def _usable(cell: dict | None) -> bool:
    return bool(cell) and cell.get("status") != "not_reported" and cell.get("value") not in (None, {})


def build_forest(ev: dict, measure: str = "RR", pool: bool = False) -> dict:
    measure = measure.upper()
    if measure not in MEASURES:
        raise ValueError(f"measure must be one of {', '.join(MEASURES)}")
    studies: list[dict] = []
    excluded: list[dict] = []
    for row in ev["rows"]:
        label = study_label(row)
        counts, eff = row["cells"].get("primary_counts"), row["cells"].get("primary_effect")
        base = {"document_id": row["document_id"], "label": label}
        entry = None
        if _usable(counts) and measure != "HR":
            v = counts["value"]
            try:
                r = compute_effect(measure, v["intervention_events"], v["intervention_n"], v["comparator_events"], v["comparator_n"])
            except (ValueError, KeyError) as exc:
                excluded.append({**base, "reason": f"counts could not be used: {exc}"})
                continue
            entry = {**base, "estimate": r.estimate, "ci_low": r.ci_low, "ci_high": r.ci_high, "se_log": r.se_log, "source": "counts",
                     "events": {k: v[k] for k in ("intervention_events", "intervention_n", "comparator_events", "comparator_n")},
                     "outcome": v.get("outcome") or None, "notes": r.notes, "status": counts["status"], "citations": counts.get("citations", [])}
        elif _usable(eff):
            v = eff["value"]
            if v.get("measure") != measure:
                excluded.append({**base, "reason": f"reports {v.get('measure')}, not {measure}, and no usable counts"})
                continue
            se = None
            if measure in RATIO and v.get("ci_low") and v.get("ci_high"):
                try:
                    se = se_from_ci(v["ci_low"], v["ci_high"])
                except ValueError:
                    se = None
            entry = {**base, "estimate": v["estimate"], "ci_low": v.get("ci_low"), "ci_high": v.get("ci_high"), "se_log": se,
                     "source": "reported", "events": None, "outcome": None, "notes": [], "status": eff["status"],
                     "citations": eff.get("citations", [])}
        else:
            excluded.append({**base, "reason": "no primary outcome counts or effect estimate extracted"})
            continue
        studies.append(entry)

    pooled = None
    notes = ["Each study's estimate is computed from the extracted counts, or copied from the paper when no counts were extracted."]
    if pool:
        if measure not in RATIO:
            notes.append("Pooling is only offered for ratio measures (RR, OR, HR).")
        else:
            usable = [s for s in studies if s["se_log"] and s["estimate"] > 0]
            if len(usable) < 2:
                notes.append("Pooling needs at least two studies with a usable standard error.")
            else:
                p = pool_fixed_effect([math.log(s["estimate"]) for s in usable], [s["se_log"] for s in usable])
                for s, w in zip(usable, p.weights):
                    s["weight"] = w
                pooled = {"estimate": p.estimate, "ci_low": p.ci_low, "ci_high": p.ci_high, "q": p.q, "df": p.df, "i_squared": p.i_squared,
                          "k": p.k, "method": "fixed-effect inverse variance (log scale)", "caution": POOL_CAUTION}
    return {"measure": measure, "null_value": 1.0 if measure in RATIO else 0.0, "log_scale": measure in RATIO, "studies": studies,
            "excluded": excluded, "pooled": pooled, "notes": notes,
            "disclaimer": "Values are extracted by an AI-assisted pipeline; confirm them against the sources. No pooled estimate is computed unless requested."}
