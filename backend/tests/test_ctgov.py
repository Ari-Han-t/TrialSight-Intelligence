import json
from pathlib import Path

import pytest

from app.core.errors import AppError
from app.services.ctgov import normalize_nct, parse_study

FIXTURE = Path(__file__).parent / "fixtures" / "ctgov_NCT04280705.json"


@pytest.fixture(scope="module")
def study():
    return parse_study(json.loads(FIXTURE.read_text(encoding="utf-8")))


def test_identity_and_extra(study):
    assert study.nct_id == "NCT04280705"
    assert study.year == 2020
    assert study.extra["enrollment"] == 1062
    assert study.extra["has_results"] is True
    assert study.sponsor and "NIAID" in study.sponsor


def test_sections_present(study):
    keys = [s.key for s in study.sections]
    for expected in ("summary", "design", "arms_interventions", "eligibility", "primary_outcomes", "results", "adverse_events"):
        assert expected in keys


def test_results_contain_posted_numbers(study):
    results = next(s for s in study.sections if s.key == "results").text
    assert "Time to Recovery" in results
    assert "Placebo: 15 (13 to 18); Remdesivir: 10 (9 to 11)" in results
    assert "p <0.001" in results


def test_adverse_events_counts(study):
    ae = next(s for s in study.sections if s.key == "adverse_events").text
    assert "Placebo: deaths 77/521" in ae
    assert "Remdesivir: deaths 59/541" in ae


def test_normalize_nct():
    assert normalize_nct(" nct04280705 ") == "NCT04280705"
    for bad in ("NCT123", "04280705", "NCT0428070X"):
        with pytest.raises(AppError):
            normalize_nct(bad)


def test_study_without_results_has_no_result_sections():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data.pop("resultsSection")
    data["hasResults"] = False
    keys = [s.key for s in parse_study(data).sections]
    assert "results" not in keys and "adverse_events" not in keys
