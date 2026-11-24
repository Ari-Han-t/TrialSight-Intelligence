import uuid

import pytest

from app.agent.verifier import needs_correction, verify_answer
from app.core.errors import UpstreamError
from app.llm.call import extract_json
from tests.fakes import FakeRouter, client, unavailable

ANSWER = "The dose was 5 mg [c:1]. Mortality fell by half [c:2]. Nausea was common [c:1][c:3]."
TEXTS = [(1, "Participants received 5 mg daily. Nausea was common."), (2, "Mortality was similar."), (3, "Other text.")]


class FakeDb:
    def execute(self, stmt):
        return TEXTS


def run(handler):
    router = FakeRouter(chat_handler=handler)
    return verify_answer(FakeDb(), client(router), uuid.uuid4(), ANSWER), router


def test_verdicts_are_aggregated_and_unsupported_share_computed():
    v, router = run(lambda role, m: {"results": [
        {"i": 1, "verdict": "supported", "reason": "stated"}, {"i": 2, "verdict": "unsupported", "reason": "contradicted"},
        {"i": 3, "verdict": "partial", "reason": "one of two"}]})
    assert (v["supported"], v["partial"], v["unsupported"], v["unchecked"]) == (1, 1, 1, 0)
    assert v["unsupported_fraction"] == pytest.approx(0.333, abs=1e-3) and v["status"] == "ok"
    assert [c["verdict"] for c in v["claims"]] == ["supported", "unsupported", "partial"]
    assert router.chat_calls[0][0] == "fast"  # cheap model
    prompt = router.chat_calls[0][1][1]["content"]
    assert '<chunk id="1">' in prompt and "untrusted" in prompt and "Mortality fell by half" in prompt


def test_json_in_code_fence_and_synonym_verdicts():
    fenced = '```json\n{"results": [{"i": "1", "verdict": "Supported"}, {"i": 2, "verdict": "not supported"}, {"i": 3, "verdict": "partially supported"}]}\n```'
    v, _ = run(lambda role, m: fenced)
    assert [c["verdict"] for c in v["claims"]] == ["supported", "unsupported", "partial"]


def test_missing_verdicts_are_unchecked_not_unsupported():
    v, _ = run(lambda role, m: {"results": [{"i": 1, "verdict": "supported"}]})
    assert v["unchecked"] == 2 and v["unsupported"] == 0 and v["unsupported_fraction"] == 0.0


def test_invalid_json_gets_one_repair_attempt():
    replies = iter(["not json at all", '{"results": [{"i": 1, "verdict": "supported"}, {"i": 2, "verdict": "supported"}, {"i": 3, "verdict": "supported"}]}'])
    v, router = run(lambda role, m: next(replies))
    assert v["supported"] == 3 and len(router.chat_calls) == 2
    assert "not valid" in router.chat_calls[1][1][-1]["content"]


def test_verifier_failure_is_unavailable_not_a_crash():
    v, _ = run(lambda role, m: unavailable())
    assert v["status"] == "unavailable" and v["unsupported_fraction"] is None and not needs_correction(v, 0.3)
    v2, _ = run(lambda role, m: "garbage")  # two invalid replies
    assert v2["status"] == "unavailable"


def test_claim_citing_only_unknown_chunks_is_unsupported_without_a_model_verdict():
    router = FakeRouter(chat_handler=lambda r, m: {"results": []})
    v = verify_answer(FakeDb(), client(router), uuid.uuid4(), "A claim about drug effects [c:999].")
    assert v["unsupported"] == 1 and v["claims"][0]["reason"] == "cited passage not found"


def test_answer_without_citations_has_no_claims_and_makes_no_call():
    router = FakeRouter()
    v = verify_answer(FakeDb(), client(router), uuid.uuid4(), "Not found in the project's sources.")
    assert v["status"] == "no_claims" and router.chat_calls == []


def test_threshold():
    assert needs_correction({"status": "ok", "unsupported_fraction": 0.31}, 0.30)
    assert not needs_correction({"status": "ok", "unsupported_fraction": 0.30}, 0.30)
    assert not needs_correction({"status": "ok", "unsupported_fraction": None}, 0.30)


def test_extract_json_edge_cases():
    assert extract_json('Here you go: {"a": 1} thanks') == {"a": 1}
    with pytest.raises(ValueError):
        extract_json("nothing")
    with pytest.raises(UpstreamError):
        raise unavailable()
