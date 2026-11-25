import pytest
from pydantic import ValidationError

from app.extraction.rob import build_domains, overall_from, quote_in_text
from app.extraction.schema import (
    FIELD_BY_KEY,
    FIELDS,
    GROUP_QUERIES,
    GROUPS,
    PrimaryCounts,
    RawCell,
    RawGroup,
    RawRob,
    build_cell,
    coerce_value,
    derive_overall,
    numbers_grounded,
)

TEXTS = {10: "A total of 1,240 patients were randomised. The primary outcome occurred in 12.5% versus 18.0% (RR 0.69; 95% CI 0.51 to 0.94; P=0.02).",
         11: "Funding was provided by the National Institute.",
         12: "Events occurred in 12 of 100 patients in the intervention arm and 18 of 100 in the comparator arm."}


def cell(key, **raw):
    return build_cell(FIELD_BY_KEY[key], RawCell(**raw), TEXTS)


def test_every_field_belongs_to_a_group_with_queries():
    assert {f.group for f in FIELDS} <= set(GROUPS) and set(GROUPS) == set(GROUP_QUERIES)
    assert len({f.key for f in FIELDS}) == len(FIELDS)


def test_grounded_integer_with_thousands_separator():
    c = cell("n_randomised", value="1,240", chunks=[10], confidence="high")
    assert c.value == 1240 and c.status == "extracted" and c.citations == [10] and c.confidence == "high"


def test_number_not_in_the_cited_chunk_needs_review():
    c = cell("n_randomised", value=1300, chunks=[10], confidence="high")
    assert c.status == "needs_review" and c.confidence == "low" and "1300" in c.note


def test_missing_or_unknown_citation_needs_review():
    assert cell("funding", value="National Institute", chunks=[]).status == "needs_review"
    c = cell("funding", value="National Institute", chunks=[999])
    assert c.status == "needs_review" and c.citations == []
    assert cell("funding", value="National Institute", chunks=[11]).status == "extracted"


def test_not_reported_and_low_confidence():
    assert cell("funding", reported=False, value=None).status == "not_reported"
    assert cell("funding", value="", chunks=[]).status == "not_reported"
    assert cell("funding", value="National Institute", chunks=[11], confidence="low").status == "needs_review"


def test_structured_counts_validation():
    value = {"outcome": "event", "intervention_events": 12, "intervention_n": 100, "comparator_events": 18, "comparator_n": 100}
    assert cell("primary_counts", value=value, chunks=[12]).status == "extracted"
    assert cell("primary_counts", value=value, chunks=[11]).status == "needs_review"  # counts not in the cited passage
    bad = cell("primary_counts", value={"intervention_events": 120, "intervention_n": 100, "comparator_events": 1, "comparator_n": 10}, chunks=[10])
    assert bad.status == "needs_review" and bad.note == "value did not match the expected format"
    with pytest.raises(ValidationError):
        PrimaryCounts(intervention_events=1, intervention_n=0, comparator_events=1, comparator_n=5)
    assert PrimaryCounts(intervention_events="1", intervention_n="1,200", comparator_events=1.0, comparator_n=5).intervention_n == 1200


def test_effect_value_and_grounding():
    c = cell("primary_effect", value={"measure": "RR", "estimate": 0.69, "ci_low": 0.51, "ci_high": 0.94, "p_value": "0.02"}, chunks=[10], confidence="high")
    assert c.status == "extracted" and c.value["measure"] == "RR"
    assert cell("primary_effect", value={"measure": "RR", "estimate": 0.55, "ci_low": 0.51, "ci_high": 0.94}, chunks=[10]).status == "needs_review"


def test_numbers_grounded_helper():
    assert numbers_grounded("12.5% versus 18.0%", [TEXTS[10]]) == []
    assert numbers_grounded("12.7% and 18.0%", [TEXTS[10]]) == ["12.7"]
    assert numbers_grounded("1 of 3", [TEXTS[10]]) == []  # single digits are not checked


def test_coerce_value_by_kind():
    assert coerce_value(FIELD_BY_KEY["n_randomised"], "N = 240 participants") == 240
    with pytest.raises(ValueError):
        coerce_value(FIELD_BY_KEY["n_randomised"], "many")
    assert coerce_value(FIELD_BY_KEY["setting"], ["UK", "France"]) == "UK, France"


def test_raw_group_tolerates_messy_model_output():
    g = RawGroup.model_validate({"fields": {"n_randomised": {"value": 5, "chunks": ["c:10", 11, "x"], "confidence": "HIGH"},
                                            "setting": {"value": "UK", "confidence": "very sure"}}, "extra": 1})
    assert g.fields["n_randomised"].chunks == [10, 11] and g.fields["n_randomised"].confidence == "high"
    assert g.fields["setting"].confidence == "medium"


def test_derive_overall():
    assert derive_overall(["low"] * 5) == "low"
    assert derive_overall(["low", "some_concerns", "low", "low", "low"]) == "some_concerns"
    assert derive_overall(["low", "high", "some_concerns", "low", "low"]) == "high"
    assert derive_overall(["low", "no_information", "low", "low", "low"]) == "some_concerns"


def test_rob_domains_need_a_verbatim_quote():
    raw = RawRob.model_validate({"domains": {
        "randomisation": {"judgement": "Low", "rationale": "Sealed envelopes", "evidence": [{"chunk": 10, "quote": "A total of 1240 patients were randomised"}]},
        "deviations": {"judgement": "some concern", "rationale": "x", "evidence": [{"chunk": 10, "quote": "invented sentence that is not there"}]},
        "missing_data": {"judgement": "high", "rationale": "y", "evidence": []}}})
    d = build_domains(raw, TEXTS)
    assert d["randomisation"]["status"] == "extracted" and d["randomisation"]["evidence"][0]["chunk_id"] == 10
    assert d["deviations"]["judgement"] == "some_concerns" and d["deviations"]["evidence"] == [] and d["deviations"]["status"] == "needs_review"
    assert d["measurement"]["judgement"] == "no_information" and d["reporting"]["status"] == "needs_review"
    o = overall_from(d)
    assert o["judgement"] == "high" and o["derived"] is True


def test_quote_matching_is_case_and_punctuation_insensitive():
    assert quote_in_text("a total of 1240 PATIENTS were randomised", TEXTS[10])
    assert not quote_in_text("too short", TEXTS[10])


def test_raw_group_merges_a_list_of_cells_into_one():
    g = RawGroup.model_validate({"fields": {"secondary_results": [
        {"value": "A 5%", "chunks": ["41"], "confidence": "high"}, {"value": "B 7%", "chunks": [42], "confidence": "medium"}],
        "primary_effect": None}})
    c = g.fields["secondary_results"]
    assert c.value == "A 5%; B 7%" and c.chunks == [41, 42] and c.confidence == "medium" and c.reported
