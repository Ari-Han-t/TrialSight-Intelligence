"""Schemas for the evidence table and risk-of-bias work products.

A cell is {value, citations (chunk ids), confidence, status, edited}. Field definitions here drive the
extraction prompts, the validation, the exports and the API documentation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

Confidence = Literal["high", "medium", "low"]
CellStatus = Literal["extracted", "not_reported", "needs_review"]
Judgement = Literal["low", "some_concerns", "high", "no_information"]

DISCLAIMER = (
    "AI-assisted draft for reviewer confirmation. Values were extracted automatically from the cited passages and "
    "must be checked against the source documents before use. Not medical advice."
)


# ------------------------------------------------------------------------------ structured values

class PrimaryCounts(BaseModel):
    """Binary primary outcome as 2x2 counts. 'intervention' is the experimental arm, 'comparator' the control."""

    model_config = ConfigDict(extra="ignore")
    outcome: str = ""
    intervention_events: int = Field(ge=0)
    intervention_n: int = Field(gt=0)
    comparator_events: int = Field(ge=0)
    comparator_n: int = Field(gt=0)

    @field_validator("intervention_events", "intervention_n", "comparator_events", "comparator_n", mode="before")
    @classmethod
    def _int(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.replace(",", "").strip()
        if isinstance(v, float) and v.is_integer():
            return int(v)
        return v


class ReportedEffect(BaseModel):
    """An effect estimate as reported in the paper."""

    model_config = ConfigDict(extra="ignore")
    measure: Literal["RR", "OR", "HR", "RD", "MD", "other"] = "other"
    estimate: float
    ci_low: float | None = None
    ci_high: float | None = None
    p_value: str | None = None


# ------------------------------------------------------------------------------ field catalogue

@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    kind: Literal["text", "int", "counts", "effect"]
    group: str
    hint: str


FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("study_design", "Study design", "text", "design", "e.g. double-blind randomised controlled trial, parallel group, phase"),
    FieldSpec("setting", "Setting", "text", "design", "countries, centres, care setting"),
    FieldSpec("n_randomised", "N randomised", "int", "design", "total participants randomised (a single integer)"),
    FieldSpec("nct_id", "NCT ID", "text", "design", "trial registration number as printed"),
    FieldSpec("follow_up", "Follow-up", "text", "design", "duration of follow-up / timing of last assessment"),
    FieldSpec("population", "Population", "text", "pico", "one or two sentences summarising main inclusion and exclusion criteria"),
    FieldSpec("intervention", "Intervention", "text", "pico", "experimental arm: drug/dose/regimen/duration"),
    FieldSpec("comparator", "Comparator", "text", "pico", "control arm: placebo / active comparator / usual care, with dose"),
    FieldSpec("primary_outcome", "Primary outcome", "text", "pico", "definition of the primary outcome and its timepoint"),
    FieldSpec("primary_result", "Primary result", "text", "results", "primary outcome result as written: effect estimate, 95% CI and p-value, or group values"),
    FieldSpec("primary_effect", "Primary effect (structured)", "effect", "results",
              "ONLY if the paper reports a numeric effect estimate for the primary outcome: {measure: RR|OR|HR|RD|MD|other, estimate, ci_low, ci_high, p_value}"),
    FieldSpec("primary_counts", "Primary outcome counts", "counts", "results",
              "ONLY if the primary outcome is binary and per-arm counts are reported: {outcome, intervention_events, intervention_n, comparator_events, comparator_n}"),
    FieldSpec("secondary_results", "Key secondary results", "text", "results", "two or three main secondary outcome results with numbers"),
    FieldSpec("adverse_events", "Adverse events", "text", "safety", "serious adverse events per arm (counts), plus the most common adverse events"),
    FieldSpec("funding", "Funding and conflicts", "text", "funding", "funder(s), sponsor role, and declared conflicts of interest"),
)
FIELD_BY_KEY = {f.key: f for f in FIELDS}
GROUPS: tuple[str, ...] = ("design", "pico", "results", "safety", "funding")

# retrieval queries per group (hybrid search; a few passages per query)
GROUP_QUERIES: dict[str, list[str]] = {
    "design": [
        "randomised controlled trial design blinding setting centres countries",
        "number of participants randomised enrolled sample size",
        "follow-up duration trial registration number NCT",
    ],
    "pico": [
        "inclusion criteria exclusion criteria eligible participants",
        "intervention group received dose treatment regimen versus placebo comparator control",
        "primary outcome primary endpoint defined as assessed at",
    ],
    "results": [
        "primary outcome results difference between groups 95% confidence interval P value",
        "number of participants with the event in each group primary endpoint results",
        "secondary outcomes results",
    ],
    "safety": [
        "adverse events serious adverse events safety by group",
        "most common adverse events nausea vomiting number of patients",
    ],
    "funding": [
        "funding sponsor supported by grant role of the funder",
        "conflicts of interest competing interests disclosures",
    ],
}


class RawCell(BaseModel):
    """What the model returns for one field."""

    model_config = ConfigDict(extra="ignore")
    value: Any = None
    chunks: list[int] = Field(default_factory=list)
    confidence: Confidence = "medium"
    reported: bool = True

    @field_validator("chunks", mode="before")
    @classmethod
    def _ids(cls, v: Any) -> list[int]:
        if v is None:
            return []
        if not isinstance(v, list):
            v = [v]
        out: list[int] = []
        for x in v:
            m = re.search(r"\d+", str(x))
            if m:
                out.append(int(m.group()))
        return out

    @field_validator("confidence", mode="before")
    @classmethod
    def _conf(cls, v: Any) -> Any:
        v = str(v).strip().lower() if v is not None else "medium"
        return v if v in ("high", "medium", "low") else "medium"


class RawGroup(BaseModel):
    model_config = ConfigDict(extra="ignore")
    fields: dict[str, RawCell] = Field(default_factory=dict)

    @field_validator("fields", mode="before")
    @classmethod
    def _merge_lists(cls, v: Any) -> Any:
        """Models sometimes answer a multi-valued field with a list of cell objects: merge them into one cell."""
        if not isinstance(v, dict):
            return v
        out = {}
        for key, cell in v.items():
            if cell is None:
                cell = {"value": None, "reported": False}
            elif isinstance(cell, list):
                items = [c for c in cell if isinstance(c, dict)]
                values = [str(c["value"]) for c in items if c.get("value") not in (None, "")]
                chunks = [x for c in items for x in (c.get("chunks") if isinstance(c.get("chunks"), list) else [c.get("chunks")]) if x is not None]
                confs = [str(c.get("confidence", "medium")).lower() for c in items]
                conf = "low" if "low" in confs else ("medium" if "medium" in confs or not confs else "high")
                cell = {"value": "; ".join(values) or None, "chunks": chunks, "confidence": conf, "reported": bool(values)}
            out[key] = cell
        return out


class Cell(BaseModel):
    value: Any = None
    citations: list[int] = Field(default_factory=list)
    confidence: Confidence = "low"
    status: CellStatus = "not_reported"
    edited: bool = False
    note: str | None = None


# ------------------------------------------------------------------------------ cell validation

_NUM = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?![\d])")


def _norm_numbers(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.replace("−", "-").replace("–", "-"))


def numbers_in(value: Any) -> list[str]:
    """Numeric tokens worth grounding: 2+ digits or containing a decimal point."""
    if isinstance(value, dict):
        text = " ".join(str(v) for v in value.values() if not isinstance(v, str) or any(c.isdigit() for c in v))
    else:
        text = str(value)
    return [n for n in _NUM.findall(_norm_numbers(text)) if len(n) >= 2 or "." in n]


def numbers_grounded(value: Any, texts: list[str]) -> list[str]:
    """Numeric tokens of `value` that do not occur in any of `texts` (empty list = all grounded)."""
    hay = _norm_numbers(" ".join(texts))
    present = set(_NUM.findall(hay))
    return [n for n in dict.fromkeys(numbers_in(value)) if n not in present]


def coerce_value(spec: FieldSpec, value: Any) -> Any:
    """Validate and normalise a value for a field kind. Raises ValueError (or ValidationError) when it does not fit."""
    if spec.kind == "int":
        digits = re.sub(r"[^\d]", "", str(value).split(".")[0]) if not isinstance(value, int) else str(value)
        if not digits:
            raise ValueError("expected an integer")
        return int(digits)
    if spec.kind == "counts":
        v = PrimaryCounts.model_validate(value).model_dump()
        if v["intervention_events"] > v["intervention_n"] or v["comparator_events"] > v["comparator_n"]:
            raise ValueError("events exceed arm size")
        return v
    if spec.kind == "effect":
        return ReportedEffect.model_validate(value).model_dump()
    text = value if isinstance(value, str) else (", ".join(map(str, value)) if isinstance(value, list) else str(value))
    return re.sub(r"\s+", " ", text).strip()[:700]


def build_cell(spec: FieldSpec, raw: RawCell | None, chunk_texts: dict[int, str]) -> Cell:
    """Validate one model output against its field kind and ground it in the provided chunks."""
    if raw is None or not raw.reported or raw.value in (None, "", [], {}):
        return Cell(status="not_reported", confidence="high" if raw is not None else "low")
    note: list[str] = []
    status: CellStatus = "extracted"
    try:
        value = coerce_value(spec, raw.value)
    except (ValueError, ValidationError, TypeError):
        return Cell(value=raw.value if isinstance(raw.value, str | int | float) else str(raw.value), status="needs_review",
                    confidence="low", citations=[c for c in raw.chunks if c in chunk_texts], note="value did not match the expected format")
    cites = list(dict.fromkeys(c for c in raw.chunks if c in chunk_texts))
    confidence: Confidence = raw.confidence
    if not cites:
        status, confidence = "needs_review", "low"
        note.append("no valid citation")
    else:
        missing = numbers_grounded(value, [chunk_texts[c] for c in cites])
        if missing:
            status, confidence = "needs_review", "low"
            note.append(f"number(s) {', '.join(missing[:4])} not found in the cited passage")
    if confidence == "low" and status == "extracted":
        status = "needs_review"
    return Cell(value=value, citations=cites, confidence=confidence, status=status, note="; ".join(note) or None)


# ------------------------------------------------------------------------------ risk of bias

ROB_DOMAINS: tuple[tuple[str, str, str], ...] = (
    ("randomisation", "D1 Randomisation process",
     "random sequence generation, allocation concealment, baseline imbalances suggesting a problem with randomisation"),
    ("deviations", "D2 Deviations from intended interventions",
     "blinding of participants and carers, deviations from protocol, adherence, analysis population (intention-to-treat)"),
    ("missing_data", "D3 Missing outcome data",
     "completeness of follow-up, withdrawals/losses per arm and reasons, handling of missing data"),
    ("measurement", "D4 Measurement of the outcome",
     "how the outcome was measured, assessor blinding, objectivity of the measure, same method in both arms"),
    ("reporting", "D5 Selection of the reported result",
     "pre-specified protocol or analysis plan, registration, multiple outcomes/analyses, selective reporting"),
)
ROB_KEYS = tuple(k for k, _, _ in ROB_DOMAINS)
ROB_QUERIES: dict[str, str] = {
    "randomisation": "random sequence generation allocation concealment sealed opaque envelopes baseline characteristics",
    "deviations": "blinding double-blind masked participants investigators intention-to-treat per-protocol deviations adherence",
    "missing_data": "lost to follow-up withdrawals dropouts completed the study missing data participant flow",
    "measurement": "outcome assessment blinded assessor measured outcome ascertainment",
    "reporting": "trial registration protocol statistical analysis plan prespecified outcomes changes to outcomes",
}


class RobEvidence(BaseModel):
    model_config = ConfigDict(extra="ignore")
    chunk: int
    quote: str = ""

    @field_validator("chunk", mode="before")
    @classmethod
    def _id(cls, v: Any) -> Any:
        m = re.search(r"\d+", str(v))
        return int(m.group()) if m else v


class RawRobDomain(BaseModel):
    model_config = ConfigDict(extra="ignore")
    judgement: str = "no_information"
    rationale: str = ""
    evidence: list[RobEvidence] = Field(default_factory=list)

    @field_validator("judgement", mode="before")
    @classmethod
    def _j(cls, v: Any) -> str:
        s = re.sub(r"[\s\-]+", "_", str(v).strip().lower())
        return {"some_concern": "some_concerns", "moderate": "some_concerns", "unclear": "no_information"}.get(s, s) if s else "no_information"


class RawRob(BaseModel):
    model_config = ConfigDict(extra="ignore")
    domains: dict[str, RawRobDomain] = Field(default_factory=dict)


def derive_overall(judgements: list[str]) -> str:
    """Overall RoB 2 judgement from domain judgements (simplified): any high -> high; all low -> low;
    otherwise some concerns. The full algorithm also escalates several 'some concerns' domains to high;
    that step is left to the reviewer, and domains without information count as some concerns."""
    if any(j == "high" for j in judgements):
        return "high"
    if judgements and all(j == "low" for j in judgements):
        return "low"
    return "some_concerns"
