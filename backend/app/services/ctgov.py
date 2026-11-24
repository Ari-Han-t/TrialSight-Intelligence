"""ClinicalTrials.gov API v2: fetch a study and turn it into registry sections."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.errors import AppError, NotFoundError
from app.services.http import get_http

API = "https://clinicaltrials.gov/api/v2/studies/{nct}"
NCT_ID = re.compile(r"^NCT\d{8}$")
MAX_SERIOUS_EVENTS = 25


@dataclass
class RegistrySection:
    key: str  # machine name, also used as chunk "section"
    title: str
    text: str


@dataclass
class RegistryStudy:
    nct_id: str
    title: str
    year: int | None
    sponsor: str | None
    extra: dict = field(default_factory=dict)
    sections: list[RegistrySection] = field(default_factory=list)


def normalize_nct(value: str) -> str:
    nct = value.strip().upper()
    if not NCT_ID.match(nct):
        raise AppError("NCT ID must look like NCT01234567", code="invalid_nct")
    return nct


def fetch_study(nct_id: str) -> dict:
    nct = normalize_nct(nct_id)
    try:
        return get_http().get_json(API.format(nct=nct))
    except NotFoundError:
        raise NotFoundError(f"{nct} was not found on ClinicalTrials.gov") from None


def _g(d: dict | None, *path, default=None):
    cur = d
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return default
        cur = cur[p]
    return cur


def _year(date_struct: dict | None) -> int | None:
    m = re.match(r"(\d{4})", (date_struct or {}).get("date", "") or "")
    return int(m.group(1)) if m else None


def _kv(label: str, value) -> str:
    if value in (None, "", []):
        return ""
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value)
    return f"{label}: {value}"


def _outcome_list(items: list[dict]) -> str:
    lines = []
    for i, o in enumerate(items, 1):
        line = f"{i}. {o.get('measure', '').strip()}"
        if o.get("timeFrame"):
            line += f" (time frame: {o['timeFrame']})"
        lines.append(line)
        if o.get("description"):
            lines.append(o["description"].strip())
    return "\n".join(lines)


def _result_outcomes(measures: list[dict]) -> str:
    blocks = []
    for om in measures:
        groups = {g["id"]: g.get("title", g["id"]) for g in om.get("groups", [])}
        head = f"{om.get('type', 'OUTCOME').title()} outcome: {om.get('title', '')}"
        parts = [head]
        if om.get("timeFrame"):
            parts.append(f"Time frame: {om['timeFrame']}")
        unit = om.get("unitOfMeasure", "")
        param = om.get("paramType", "")
        denoms = _g(om, "denoms", 0, "counts", default=[]) or []
        if denoms:
            parts.append("Analysed: " + "; ".join(f"{groups.get(c['groupId'], c['groupId'])} n={c.get('value')}" for c in denoms))
        for cls in om.get("classes", []):
            label = cls.get("title")
            for cat in cls.get("categories", []):
                cl = " ".join(x for x in [label, cat.get("title")] if x)
                vals = []
                for m in cat.get("measurements", []):
                    v = f"{groups.get(m['groupId'], m['groupId'])}: {m.get('value')}"
                    if m.get("lowerLimit") is not None:
                        v += f" ({m['lowerLimit']} to {m.get('upperLimit')})"
                    vals.append(v)
                if vals:
                    parts.append(f"{cl + ' - ' if cl else ''}{param} {unit}: " + "; ".join(vals))
        for a in om.get("analyses", []):
            bits = [a.get("statisticalMethod"), a.get("paramType") and f"{a['paramType']} {a.get('paramValue')}"]
            if a.get("ciLowerLimit") is not None:
                bits.append(f"{a.get('ciPctValue')}% CI {a['ciLowerLimit']} to {a.get('ciUpperLimit')}")
            if a.get("pValue"):
                bits.append(f"p {a['pValue']}")
            parts.append("Analysis: " + ", ".join(str(b) for b in bits if b))
        blocks.append("\n".join(parts))
    return "\n\n".join(blocks)


def _adverse_events(ae: dict) -> str:
    groups = {g["id"]: g for g in ae.get("eventGroups", [])}
    lines = []
    if ae.get("timeFrame"):
        lines.append(f"Time frame: {ae['timeFrame']}")
    for g in groups.values():
        lines.append(
            f"{g.get('title')}: deaths {g.get('deathsNumAffected')}/{g.get('deathsNumAtRisk')}, "
            f"serious adverse events {g.get('seriousNumAffected')}/{g.get('seriousNumAtRisk')}, "
            f"other adverse events {g.get('otherNumAffected')}/{g.get('otherNumAtRisk')}"
        )
    for ev in (ae.get("seriousEvents") or [])[:MAX_SERIOUS_EVENTS]:
        stats = "; ".join(
            f"{groups.get(s['groupId'], {}).get('title', s['groupId'])} {s.get('numAffected')}/{s.get('numAtRisk')}"
            for s in ev.get("stats", [])
        )
        lines.append(f"Serious event - {ev.get('term')}: {stats}")
    return "\n".join(lines)


def parse_study(data: dict) -> RegistryStudy:
    ps = data.get("protocolSection") or {}
    ident = ps.get("identificationModule", {})
    nct = ident.get("nctId", "")
    title = ident.get("officialTitle") or ident.get("briefTitle") or nct
    status = ps.get("statusModule", {})
    design = ps.get("designModule", {})
    sponsor = _g(ps, "sponsorCollaboratorsModule", "leadSponsor", "name")
    study = RegistryStudy(
        nct_id=nct,
        title=title,
        year=_year(status.get("startDateStruct")) or _year(status.get("studyFirstPostDateStruct")),
        sponsor=sponsor,
        extra={
            "brief_title": ident.get("briefTitle"),
            "overall_status": status.get("overallStatus"),
            "phases": design.get("phases"),
            "study_type": design.get("studyType"),
            "enrollment": _g(design, "enrollmentInfo", "count"),
            "has_results": bool(data.get("hasResults")),
            "sponsor": sponsor,
        },
    )

    def add(key: str, title_: str, text: str) -> None:
        if text.strip():
            study.sections.append(RegistrySection(key, title_, text.strip()))

    desc = ps.get("descriptionModule", {})
    add("summary", "Summary", "\n".join(filter(None, [
        f"{nct}: {title}", desc.get("briefSummary", ""), _kv("Conditions", _g(ps, "conditionsModule", "conditions")),
        desc.get("detailedDescription", "")])))

    di = design.get("designInfo", {})
    add("design", "Design", "\n".join(filter(None, [
        _kv("Study type", design.get("studyType")), _kv("Phases", design.get("phases")),
        _kv("Allocation", di.get("allocation")), _kv("Intervention model", di.get("interventionModel")),
        _kv("Primary purpose", di.get("primaryPurpose")), _kv("Masking", _g(di, "maskingInfo", "masking")),
        _kv("Who is masked", _g(di, "maskingInfo", "whoMasked")),
        _kv("Enrollment", f"{_g(design, 'enrollmentInfo', 'count')} ({_g(design, 'enrollmentInfo', 'type')})"
            if _g(design, "enrollmentInfo", "count") is not None else None),
        _kv("Overall status", status.get("overallStatus")), _kv("Sponsor", sponsor),
        _kv("Start", _g(status, "startDateStruct", "date")), _kv("Primary completion", _g(status, "primaryCompletionDateStruct", "date")),
    ])))

    ai = ps.get("armsInterventionsModule", {})
    arm_lines = [f"Arm - {a.get('label')} ({a.get('type', '')}): {a.get('description', '')}".strip() for a in ai.get("armGroups", [])]
    int_lines = [f"Intervention - {i.get('name')} ({i.get('type', '')}): {i.get('description', '')}".strip() for i in ai.get("interventions", [])]
    add("arms_interventions", "Arms and interventions", "\n".join(arm_lines + int_lines))

    el = ps.get("eligibilityModule", {})
    add("eligibility", "Eligibility", "\n".join(filter(None, [
        _kv("Sex", el.get("sex")), _kv("Minimum age", el.get("minimumAge")), _kv("Maximum age", el.get("maximumAge")),
        _kv("Healthy volunteers", el.get("healthyVolunteers")), el.get("eligibilityCriteria", "")])))

    oc = ps.get("outcomesModule", {})
    add("primary_outcomes", "Primary outcomes", _outcome_list(oc.get("primaryOutcomes", [])))
    add("secondary_outcomes", "Secondary outcomes", _outcome_list(oc.get("secondaryOutcomes", [])))

    rs = data.get("resultsSection") or {}
    if rs:
        flow = rs.get("participantFlowModule", {})
        if flow.get("groups"):
            add("participant_flow", "Participant flow", "\n".join(
                [flow.get("recruitmentDetails", "")] + [f"{g.get('title')}: {g.get('description', '')}" for g in flow["groups"]]))
        add("results", "Results", _result_outcomes(_g(rs, "outcomeMeasuresModule", "outcomeMeasures", default=[]) or []))
        add("adverse_events", "Adverse events", _adverse_events(rs.get("adverseEventsModule", {})))
    return study
