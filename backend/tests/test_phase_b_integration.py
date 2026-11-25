"""Agent, evidence table, risk of bias, forest, reports and voice against the database (TRIALSIGHT_INTEGRATION=1),
with the LLM replaced by scripted fakes. Everything runs in the throwaway schema from conftest."""

from __future__ import annotations

import io
import json
import re
import textwrap
import uuid
import zipfile

import pymupdf
import pytest
from openpyxl import load_workbook

from app.agent import stream
from app.llm.router import LLMRouter
from app.work import runner
from tests.fakes import FakeRouter, text, tool_call
from tests.fakes import client as llm_client
from tests.test_integration import new_project, signup, upload

SECTIONS = [
    ("Abstract", "We tested drug X versus placebo in adults with condition Y."),
    ("Introduction", "Condition Y is common and costly."),
    ("Methods", "Adults were randomised 1:1 to drug X or placebo using sealed opaque envelopes. Sample size was 240 participants. "
                "Participants and investigators were blinded. Follow-up lasted 28 days. Funding came from the National Institute."),
    ("Results", "The primary outcome of hospital admission occurred in 20 of 100 participants in the drug X group versus 40 of 100 in the placebo group. "
                "Nausea was the most common adverse event. Two serious adverse events occurred in each group."),
]


def paper(extra: str = "") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    page.insert_text((72, y), "A Randomised Trial of Drug X in Adults " + extra, fontsize=20)
    y += 40
    for heading, body in SECTIONS:
        page.insert_text((72, y), heading, fontsize=12)
        y += 16
        for line in textwrap.wrap(body, 90):
            page.insert_text((72, y), line, fontsize=10)
            y += 13
        y += 14
    return doc.tobytes()


def sse_events(resp) -> list[tuple[str, dict]]:
    out = []
    for frame in resp.text.split("\n\n"):
        if not frame.strip() or frame.startswith(":"):
            continue
        lines = frame.split("\n")
        out.append((lines[0][len("event: "):], json.loads(lines[1][len("data: "):])))
    return out


def chunk_ids(messages) -> list[int]:
    return [int(x) for m in messages for x in re.findall(r'<chunk id="(\d+)"', str(m.get("content") or ""))]


@pytest.fixture()
def rig(client):
    runner.set_runner(runner.WorkRunner(__import__("app.services.ingestion", fromlist=["InlineExecutor"]).InlineExecutor()))
    yield
    runner.set_runner(None)
    runner.set_llm_factory(None)
    stream.set_llm_factory(None)


def project_with_paper(client):
    h = signup(client, f"w-{uuid.uuid4().hex[:8]}@example.com")
    pid = new_project(client, h)
    r = upload(client, h, pid, paper())
    assert r.status_code == 202 and client.get(f"/documents/{r.json()['document']['id']}", headers=h).json()["status"] == "ready"
    return h, pid, r.json()["document"]["id"]


def test_ask_streams_cited_verified_answer_and_persists_the_turn(client, rig):
    h, pid, doc_id = project_with_paper(client)

    def final(messages):
        ids = chunk_ids(messages)
        assert ids, "the tool result must reach the model"
        cited = next(i for i in ids)
        return text("Adults were randomised 1:1 to drug X or placebo ", f"[c:{cited}]. A made-up claim [c:987654].")

    router = FakeRouter([[tool_call("search_evidence", {"query": "how were participants randomised"})], final],
                        chat_handler=lambda role, msgs: {"results": [{"i": 1, "verdict": "supported", "reason": "stated"}]})
    stream.set_llm_factory(lambda **kw: llm_client(router, **kw))
    r = client.post(f"/projects/{pid}/ask", headers=h, json={"question": "How were participants randomised?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = sse_events(r)
    names = [e for e, _ in events]
    assert names[0] == "notice" and names[-1] == "done"
    for needed in ("plan", "tool_call", "tool_result", "answer_delta", "citations", "verification"):
        assert needed in names, names
    tr = next(d for e, d in events if e == "tool_result")
    assert tr["name"] == "search_evidence" and tr["ok"] and tr["n_results"] >= 1 and tr["hits"][0]["chunk_id"]
    cit = next(d for e, d in events if e == "citations")["citations"]
    assert len(cit) == 1  # the invented chunk id was dropped
    assert cit[0]["document_id"] == doc_id and cit[0]["page_start"] == 1 and cit[0]["quote"] and cit[0]["label"].startswith("A Randomised Trial")
    ver = next(d for e, d in events if e == "verification")
    assert ver["supported"] == 1 and ver["status"] == "ok"
    done = events[-1][1]
    assert done["status"] == "done" and done["usage"]["steps"] == 2 and done["usage"]["tool_calls"] == 1 and done["usage"]["total"] > 0

    turn = client.get(f"/turns/{done['turn_id']}", headers=h).json()
    assert turn["status"] == "done" and "[c:987654]" not in turn["answer"] and turn["citations"] == cit
    assert [t["event"] for t in turn["trace"] if t["event"] in ("tool_call", "tool_result")] == ["tool_call", "tool_result"]
    assert not any(t["event"] == "answer_delta" for t in turn["trace"])

    convs = client.get(f"/projects/{pid}/conversations", headers=h).json()
    assert convs[0]["turns"] == 1 and convs[0]["id"] == done["conversation_id"]

    # a follow-up in the same conversation sends the earlier turn as context
    router2 = FakeRouter([text("Not found in the project's sources. Nothing about dosing was searched.")] )
    stream.set_llm_factory(lambda **kw: llm_client(router2, **kw))
    r2 = client.post(f"/projects/{pid}/ask", headers=h, json={"question": "And the dose?", "conversation_id": done["conversation_id"]})
    msgs = router2.stream_calls[0]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"] and msgs[1]["content"] == "How were participants randomised?"
    assert "[c:" not in msgs[2]["content"]
    assert sse_events(r2)[-1][1]["status"] == "done"
    assert len(client.get(f"/conversations/{done['conversation_id']}/turns", headers=h).json()) == 2

    other = signup(client, f"o-{uuid.uuid4().hex[:8]}@example.com")
    assert client.get(f"/turns/{done['turn_id']}", headers=other).status_code == 404
    assert client.post(f"/projects/{pid}/ask", headers=other, json={"question": "anything?"}).status_code == 404
    assert client.post(f"/turns/{done['turn_id']}/cancel", headers=other).status_code == 404


def test_ask_refuses_when_the_sources_do_not_contain_the_answer(client, rig):
    h, pid, _ = project_with_paper(client)
    router = FakeRouter([[tool_call("search_evidence", {"query": "warfarin dosing"})], text("Not found in the project's sources. I searched for warfarin dosing.")])
    stream.set_llm_factory(lambda **kw: llm_client(router, **kw))
    events = sse_events(client.post(f"/projects/{pid}/ask", headers=h, json={"question": "What is the warfarin dose?"}))
    answer = "".join(d["delta"] for e, d in events if e == "answer_delta")
    assert answer.startswith("Not found in the project's sources")
    assert next(d for e, d in events if e == "citations")["citations"] == []
    assert next(d for e, d in events if e == "verification")["status"] == "no_claims"


def test_ask_error_event_when_no_model_is_available(client, rig):
    h, pid, _ = project_with_paper(client)
    bad = LLMRouter(__import__("app.core.config", fromlist=["Settings"]).Settings(_env_file=None), backends={})
    stream.set_llm_factory(lambda **kw: llm_client(bad, **kw))
    events = sse_events(client.post(f"/projects/{pid}/ask", headers=h, json={"question": "How were participants randomised?"}))
    err = next(d for e, d in events if e == "error")
    assert err["code"] == "llm_unconfigured" and events[-1][0] == "done" and events[-1][1]["status"] == "failed"


def extraction_handler(role, messages):
    """Behaves like a model that reads the excerpts: cites the chunk that contains the fact."""
    prompt = messages[-1]["content"]
    chunks = {int(i): body for i, body in re.findall(r'<chunk id="(\d+)"[^>]*>\n(.*?)\n</chunk>', prompt, flags=re.S)}

    def find(word):
        return [i for i, body in chunks.items() if word in body]

    if role == "reasoning":  # risk of bias
        return {"domains": {
            "randomisation": {"judgement": "low", "rationale": "Sealed opaque envelopes.", "evidence": [{"chunk": (find("sealed") or [0])[0], "quote": "sealed opaque envelopes"}]},
            "deviations": {"judgement": "low", "rationale": "Blinded.", "evidence": [{"chunk": (find("blinded") or [0])[0], "quote": "Participants and investigators were blinded"}]},
            "missing_data": {"judgement": "some_concerns", "rationale": "Not described.", "evidence": []},
            "measurement": {"judgement": "low", "rationale": "Hospital admission is objective.", "evidence": []},
            "reporting": {"judgement": "no_information", "rationale": "", "evidence": []}}}
    wanted = re.findall(r"^- (\w+):", prompt, flags=re.M)
    out = {}
    for key in wanted:
        if key == "n_randomised" and find("240"):
            out[key] = {"value": 240, "chunks": find("240"), "confidence": "high"}
        elif key == "study_design" and find("randomised"):
            out[key] = {"value": "Blinded randomised controlled trial", "chunks": find("randomised"), "confidence": "high"}
        elif key == "primary_counts" and find("20 of 100"):
            out[key] = {"value": {"outcome": "hospital admission", "intervention_events": 20, "intervention_n": 100,
                                  "comparator_events": 40, "comparator_n": 100}, "chunks": find("20 of 100"), "confidence": "high"}
        elif key == "funding" and find("National Institute"):
            out[key] = {"value": "National Institute", "chunks": find("National Institute"), "confidence": "medium"}
        elif key == "primary_result":
            out[key] = {"value": "Admission in 99 of 100", "chunks": find("20 of 100"), "confidence": "high"}  # 99 is not in the text
        else:
            out[key] = {"value": None, "reported": False}
    return {"fields": out}


def start_job(client, h, pid, path):
    runner.set_llm_factory(lambda on_wait: llm_client(FakeRouter(chat_handler=extraction_handler)))
    r = client.post(f"/projects/{pid}/{path}", headers=h, json={})
    assert r.status_code == 202, r.text
    job = client.get(f"/work-jobs/{r.json()['id']}", headers=h).json()
    assert job["status"] == "ready" and job["progress"] == 100, job
    return job


def test_evidence_table_edit_export_forest_rob_and_report(client, rig):
    h, pid, doc_id = project_with_paper(client)
    assert client.get(f"/projects/{pid}/evidence-table/export", headers=h).status_code == 409
    assert client.post(f"/projects/{pid}/report", headers=h, json={}).status_code == 409

    job = start_job(client, h, pid, "evidence-table")
    assert job["kind"] == "evidence_table" and job["usage"]["calls"] >= 5
    table = client.get(f"/projects/{pid}/evidence-table", headers=h).json()
    assert [f["key"] for f in table["fields"]][:3] == ["study_design", "setting", "n_randomised"] and "AI-assisted draft" in table["disclaimer"]
    row = table["rows"][0]
    cells = row["cells"]
    assert cells["n_randomised"]["value"] == 240 and cells["n_randomised"]["status"] == "extracted"
    assert cells["n_randomised"]["citations"][0]["page_start"] == 1 and "240" in cells["n_randomised"]["citations"][0]["quote"]
    assert cells["primary_counts"]["status"] == "extracted" and cells["primary_counts"]["value"]["intervention_events"] == 20
    assert cells["primary_result"]["status"] == "needs_review" and "99" in cells["primary_result"]["note"]  # ungrounded number flagged
    assert cells["setting"]["status"] == "not_reported" and cells["setting"]["citations"] == []

    # edit: keeps history, marks edited, validates input and citations
    rid = row["id"]
    url = f"/projects/{pid}/evidence-table/rows/{rid}/cells"
    bad = client.patch(f"{url}/n_randomised", headers=h, json={"value": "many"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_value"
    assert client.patch(f"{url}/n_randomised", headers=h, json={"citations": [999999999]}).status_code == 422
    assert client.patch(f"{url}/nonsense", headers=h, json={"value": 1}).status_code == 404
    ok = client.patch(f"{url}/n_randomised", headers=h, json={"value": "250 participants", "note": "per flow diagram"})
    assert ok.status_code == 200 and ok.json()["value"] == 250 and ok.json()["edited"] is True and ok.json()["status"] == "extracted"
    hist = client.get(f"/projects/{pid}/evidence-table/rows/{rid}/history?field=n_randomised", headers=h).json()
    assert len(hist) == 1 and hist[0]["old"]["value"] == 240 and hist[0]["new"]["value"] == 250 and hist[0]["at"]
    ok2 = client.patch(f"{url}/primary_result", headers=h, json={"value": "20% vs 40% admitted", "status": "needs_review"})
    assert ok2.json()["status"] == "needs_review"

    # re-running the extraction keeps edited cells
    start_job(client, h, pid, "evidence-table")
    again = client.get(f"/projects/{pid}/evidence-table", headers=h).json()["rows"][0]["cells"]
    assert again["n_randomised"]["value"] == 250 and again["n_randomised"]["edited"] is True

    # risk of bias
    start_job(client, h, pid, "risk-of-bias")
    rob = client.get(f"/projects/{pid}/risk-of-bias", headers=h).json()
    a = rob["assessments"][0]
    assert "AI-assisted draft" in rob["disclaimer"] and a["domains"]["randomisation"]["judgement"] == "low"
    assert a["domains"]["randomisation"]["evidence"][0]["citation"]["page_start"] == 1
    assert a["domains"]["missing_data"]["status"] == "needs_review" and a["overall"]["judgement"] == "some_concerns" and a["overall"]["derived"]
    patched = client.patch(f"/projects/{pid}/risk-of-bias/{a['id']}/domains/measurement", headers=h, json={"judgement": "high", "rationale": "Open label"}).json()
    assert patched["domains"]["measurement"]["judgement"] == "high" and patched["domains"]["measurement"]["edited"] and patched["overall"]["judgement"] == "high"
    over = client.patch(f"/projects/{pid}/risk-of-bias/{a['id']}/overall", headers=h, json={"judgement": "some_concerns"}).json()
    assert over["overall"]["edited"] and not over["overall"]["derived"]
    assert client.patch(f"/projects/{pid}/risk-of-bias/{a['id']}/domains/nope", headers=h, json={"judgement": "low"}).status_code == 404

    # forest data
    f = client.get(f"/projects/{pid}/forest?measure=RR", headers=h).json()
    assert len(f["studies"]) == 1 and f["studies"][0]["estimate"] == pytest.approx(0.5) and f["studies"][0]["source"] == "counts"
    assert f["pooled"] is None and client.get(f"/projects/{pid}/forest?measure=XX", headers=h).status_code == 422
    assert "Pooling needs at least two" in " ".join(client.get(f"/projects/{pid}/forest?pool=true", headers=h).json()["notes"])

    # exports
    csv_resp = client.get(f"/projects/{pid}/evidence-table/export?format=csv", headers=h)
    assert csv_resp.headers["content-disposition"].endswith('evidence-table.csv"') and "N randomised" in csv_resp.text and "250" in csv_resp.text
    xl = client.get(f"/projects/{pid}/evidence-table/export?format=xlsx", headers=h)
    wb = load_workbook(io.BytesIO(xl.content))
    assert wb.sheetnames[:3] == ["Evidence table", "Citations", "Risk of bias"]
    assert any(r[1] == "N randomised" and r[5] == "yes" for r in wb["Citations"].iter_rows(min_row=2, values_only=True))

    # report
    rep = client.post(f"/projects/{pid}/report", headers=h, json={"title": "Drug X summary", "question": "Does drug X reduce admission?"})
    assert rep.status_code == 201, rep.text
    body = rep.json()
    md = body["markdown"]
    assert md.startswith("# Drug X summary") and "Does drug X reduce admission?" in md and "AI-assisted draft" in md
    assert "## Risk of bias" in md and "## Limitations" in md and "## References" in md and "[c:" not in md
    assert "A Randomised Trial of Drug X in Adults, Results" not in md and "p.1]" in md
    assert "0.50 (0.32 to 0.79)" in md
    for fmt, magic in (("md", b"# Drug X"), ("pdf", b"%PDF-"), ("docx", b"PK")):
        d = client.get(f"/reports/{body['id']}?format={fmt}", headers=h)
        assert d.status_code == 200 and d.content.startswith(magic), fmt
    with zipfile.ZipFile(io.BytesIO(client.get(f"/reports/{body['id']}?format=docx", headers=h).content)) as z:
        assert "Drug X summary" in z.read("word/document.xml").decode()
    assert client.get(f"/reports/{body['id']}", headers=h).json()["title"] == "Drug X summary"
    assert len(client.get(f"/projects/{pid}/reports", headers=h).json()) == 1

    other = signup(client, f"x-{uuid.uuid4().hex[:8]}@example.com")
    assert client.get(f"/reports/{body['id']}", headers=other).status_code == 404
    assert client.get(f"/projects/{pid}/evidence-table", headers=other).status_code == 404
    assert client.patch(f"{url}/n_randomised", headers=other, json={"value": 1}).status_code == 404


def test_work_job_failure_is_reported(client, rig):
    h, pid, _ = project_with_paper(client)
    bad = LLMRouter(__import__("app.core.config", fromlist=["Settings"]).Settings(_env_file=None), backends={})
    runner.set_llm_factory(lambda on_wait: llm_client(bad))
    job = client.post(f"/projects/{pid}/evidence-table", headers=h, json={}).json()
    done = client.get(f"/work-jobs/{job['id']}", headers=h).json()
    assert done["status"] == "failed" and "No LLM provider" in done["error"]
    empty = new_project(client, h)
    j2 = client.post(f"/projects/{empty}/risk-of-bias", headers=h, json={}).json()
    d2 = client.get(f"/work-jobs/{j2['id']}", headers=h).json()
    assert d2["status"] == "failed" and "No ready documents" in d2["error"]


class SpeechBackend:
    def __init__(self):
        self.calls = []

    def transcribe(self, model, filename, data, **kw):
        self.calls.append((model, filename, len(data)))
        return "  what was the primary outcome  "


def test_transcribe_endpoint(client):
    from app.core.config import Settings
    from app.llm.router import set_router

    backend = SpeechBackend()
    set_router(LLMRouter(Settings(_env_file=None), backends={"groq": backend}))
    try:
        h = signup(client, f"v-{uuid.uuid4().hex[:8]}@example.com")
        ok = client.post("/transcribe", headers=h, files={"file": ("q.wav", b"RIFF" + b"\0" * 400, "audio/wav")})
        assert ok.status_code == 200 and ok.json()["text"] == "what was the primary outcome" and backend.calls[0][0] == "whisper-large-v3-turbo"
        assert client.post("/transcribe", files={"file": ("q.wav", b"x" * 500, "audio/wav")}).status_code == 401
        assert client.post("/transcribe", headers=h, files={"file": ("q.txt", b"x" * 500, "text/plain")}).status_code == 415
        assert client.post("/transcribe", headers=h, files={"file": ("q.wav", b"x" * 10, "audio/wav")}).status_code == 400
        big = client.post("/transcribe", headers=h, files={"file": ("q.wav", b"x" * (10 * 1024 * 1024 + 1), "audio/wav")})
        assert big.status_code == 413 and big.json()["error"]["code"] == "audio_too_large"
    finally:
        set_router(None)
