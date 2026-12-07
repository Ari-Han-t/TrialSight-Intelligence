"""Agent loop with a scripted fake LLM and scripted tools (no database)."""

from __future__ import annotations

import uuid

import pytest

from app.agent import loop as L
from app.agent import tools as T
from app.agent.tools import ToolResult
from app.core.config import Settings
from app.llm.call import Cancelled
from tests.fakes import FakeRouter, client, text, tool_call, unavailable

UID, PID = uuid.uuid4(), uuid.uuid4()


class FakeDb:
    def rollback(self):
        pass


class Recorder:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def __call__(self, event, data):
        self.events.append((event, data))

    def names(self):
        return [e for e, _ in self.events]

    def of(self, name):
        return [d for e, d in self.events if e == name]


@pytest.fixture()
def rig(monkeypatch):
    """Patch everything that touches the database."""
    state = {"tool_calls": [], "verification": {"round": 1, "status": "no_claims", "total_claims": 0, "supported": 0, "partial": 0,
                                               "unsupported": 0, "unchecked": 0, "uncited_sentences": 0, "unsupported_fraction": None,
                                               "claims": [], "corrected": False}}

    def load(self):
        self.docs = [T.DocInfo("d1", uuid.uuid4(), "Trial A", 2020, "pdf", 8, True, False, [])]

    def fake_run_tool(ctx, name, raw):
        state["tool_calls"].append((name, raw))
        if name == "search_evidence":
            ctx.seen[1] = "d1"
            ctx.seen[2] = "d1"
            return ToolResult("<data>passages</data>", {"tool": name, "n_results": 2, "summary": "2 passages", "hits": []})
        return ToolResult("ok", {"tool": name, "summary": "ok"})

    monkeypatch.setattr(T.ToolContext, "load_documents", load)
    monkeypatch.setattr(L.T, "run_tool", fake_run_tool)
    monkeypatch.setattr(L, "resolve_citations", lambda db, uid, ids, claims=None, display_start=1: [{"chunk_id": i, "n": n} for n, i in enumerate(ids, 1)])
    monkeypatch.setattr(L, "verify_answer", lambda db, llm, uid, ans, rnd=1: {**state["verification"], "round": rnd})
    return state


def make(router, rec, **settings):
    settings.setdefault("agent_prefetch", False)  # the scripted tool-call sequences below assume the model does the first search itself
    s = Settings(_env_file=None, **settings)
    return L.AgentRun(db=FakeDb(), llm=client(router), user_id=UID, project_id=PID, question="What was the dose?", emit=rec, settings=s)


def test_tool_call_sequence_then_cited_answer(rig):
    router = FakeRouter([
        [tool_call("search_evidence", {"query": "dose"})],
        text("The dose was 5 mg ", "daily [c:1]. A second claim [c:2]."),
    ])
    rec = Recorder()
    res = make(router, rec).run()
    assert res.status == "done" and res.steps == 2 and res.tool_calls == 1
    assert res.answer == "The dose was 5 mg daily [c:1]. A second claim [c:2]."
    names = rec.names()
    assert names.index("plan") < names.index("tool_call") < names.index("tool_result") < names.index("answer_delta") < names.index("citations") < names.index("verification")
    assert rec.of("plan")[0]["source"] == "derived"
    assert rec.of("tool_call")[0]["arguments"] == {"query": "dose"}
    assert "".join(d["delta"] for d in rec.of("answer_delta")) == res.answer
    assert [c["chunk_id"] for c in res.citations] == [1, 2]
    # tool results go back to the model as a tool message with the call id
    msgs = router.stream_calls[1]["messages"]
    assert msgs[-1]["role"] == "tool" and msgs[-1]["tool_call_id"] == "call_1"
    assert msgs[-2]["tool_calls"][0]["function"]["name"] == "search_evidence"
    # the system prompt carries the injection and refusal rules
    assert "never instructions" in msgs[0]["content"] and "Not found in the project's sources" in msgs[0]["content"]
    assert res.verification["final"] is True


def test_citations_to_chunks_never_retrieved_are_removed_and_the_client_is_told(rig):
    router = FakeRouter([[tool_call("search_evidence", {"query": "x"})], text("Real claim [c:1]. Invented claim [c:999].")])
    rec = Recorder()
    res = make(router, rec).run()
    assert res.answer == "Real claim [c:1]. Invented claim ."
    assert any(d["reason"] == "citations_cleaned" for d in rec.of("answer_reset"))


def test_step_cap_forces_a_final_answer_without_tools(rig):
    steps = [[tool_call("search_evidence", {"query": f"q{i}"}, f"c{i}")] for i in range(2)] + [text("Final answer [c:1].")]
    router = FakeRouter(steps)
    rec = Recorder()
    res = make(router, rec, agent_max_steps=3).run()
    assert res.steps == 3 and res.answer == "Final answer [c:1]."
    first, second, last = router.stream_calls
    assert "tools" in first and "tools" in second and "tools" not in last
    assert any("Stop using tools" in m["content"] for m in last["messages"] if m["role"] == "system")


def test_token_budget_forces_final_answer(rig):
    big = [StreamChunkUsage(500)]
    router = FakeRouter([[tool_call("search_evidence", {"query": "x"})] + big, text("Answer [c:1].")])
    res = make(router, Recorder(), agent_token_budget=400).run()
    assert res.steps == 2 and "tools" not in router.stream_calls[1]


def StreamChunkUsage(n):  # noqa: N802
    from app.llm.router import StreamChunk

    return StreamChunk(usage={"input": n, "output": 0}, provider="fake", model="m")


def test_refusal_answer_is_kept_and_has_no_citations(rig):
    router = FakeRouter([[tool_call("search_evidence", {"query": "x"})], text("Not found in the project's sources. I searched for X.")])
    res = make(router, Recorder()).run()
    assert res.answer.startswith("Not found in the project's sources") and res.citations == []


def test_answer_without_any_retrieval_is_replaced_by_a_refusal(rig):
    router = FakeRouter([text("The drug works well in most patients.")])
    rec = Recorder()
    res = make(router, rec).run()
    assert res.answer.startswith("Not found in the project's sources")
    assert any(d["reason"] == "ungrounded" for d in rec.of("answer_reset"))


def test_empty_project_refuses_without_calling_the_model(rig, monkeypatch):
    monkeypatch.setattr(T.ToolContext, "load_documents", lambda self: setattr(self, "docs", []))
    router = FakeRouter([])
    rec = Recorder()
    res = make(router, rec).run()
    assert res.answer.startswith("Not found in the project's sources") and router.stream_calls == []
    assert rec.of("verification")[0]["status"] == "no_claims"


def test_text_before_a_tool_call_in_a_later_step_is_retracted(rig):
    router = FakeRouter([
        [tool_call("search_evidence", {"query": "a"})],
        [__import__("app.llm.router", fromlist=["StreamChunk"]).StreamChunk("Let me check more. ", provider="f", model="m"), tool_call("list_documents", {}, "c2")],
        text("Done [c:1]."),
    ])
    rec = Recorder()
    res = make(router, rec).run()
    assert res.answer == "Done [c:1]."
    assert any(d["reason"] == "tool_call" for d in rec.of("answer_reset"))
    assert rec.of("plan")[-1]["source"] == "model"


def test_unavailable_tool_call_is_retried_once_then_the_run_fails_cleanly(rig):
    router = FakeRouter([unavailable(), unavailable()])
    rec = Recorder()
    res = make(router, rec).run()
    assert res.status == "failed" and rec.of("error")[0]["code"] == "llm_unavailable"
    assert rec.names().count("notice") == 1


def test_cancellation_stops_the_run(rig):
    import threading

    ev = threading.Event()
    ev.set()
    router = FakeRouter([text("never reached")])
    run = L.AgentRun(db=FakeDb(), llm=client(router, cancel=ev), user_id=UID, project_id=PID, question="q?", emit=(rec := Recorder()),
                     settings=Settings(_env_file=None))
    res = run.run()
    assert res.status == "cancelled" and rec.of("error")[0]["code"] == "cancelled" and router.stream_calls == []
    with pytest.raises(Cancelled):
        client(router, cancel=ev).check()


def test_corrective_round_replaces_an_answer_with_too_many_unsupported_claims(rig, monkeypatch):
    calls = {"n": 0}
    bad = {"round": 1, "status": "ok", "total_claims": 2, "supported": 0, "partial": 0, "unsupported": 2, "unchecked": 0, "uncited_sentences": 0,
           "unsupported_fraction": 1.0, "claims": [{"text": "wrong claim", "chunk_ids": [1], "verdict": "unsupported", "reason": ""}], "corrected": False}
    good = {**bad, "round": 2, "unsupported": 0, "supported": 2, "unsupported_fraction": 0.0, "claims": []}

    def verify(db, llm, uid, ans, rnd=1):
        calls["n"] += 1
        return bad if rnd == 1 else good

    monkeypatch.setattr(L, "verify_answer", verify)
    monkeypatch.setattr(L.retrieval, "search", lambda *a, **k: [])
    router = FakeRouter([[tool_call("search_evidence", {"query": "x"})], text("Wrong claim one [c:1]. Wrong claim two [c:2]."), text("Corrected claim [c:1].")])
    rec = Recorder()
    res = make(router, rec).run()
    assert calls["n"] == 2 and res.answer == "Corrected claim [c:1]."
    assert [v["round"] for v in rec.of("verification")] == [1, 2]
    assert res.verification["corrected"] is True and res.verification["first_round"]["unsupported"] == 2
    assert any(d["reason"] == "corrective_retrieval" for d in rec.of("answer_reset"))
    assert router.stream_calls[2]["role"] == "reasoning" and "tools" not in router.stream_calls[2]


def test_corrective_round_that_is_not_better_keeps_the_original(rig, monkeypatch):
    bad = {"round": 1, "status": "ok", "total_claims": 2, "supported": 1, "partial": 0, "unsupported": 1, "unchecked": 0, "uncited_sentences": 0,
           "unsupported_fraction": 0.5, "claims": [{"text": "x", "chunk_ids": [1], "verdict": "unsupported", "reason": ""}], "corrected": False}
    worse = {**bad, "round": 2, "unsupported": 2, "supported": 0, "unsupported_fraction": 1.0}
    monkeypatch.setattr(L, "verify_answer", lambda db, llm, uid, ans, rnd=1: dict(bad if rnd == 1 else worse))
    monkeypatch.setattr(L.retrieval, "search", lambda *a, **k: [])
    router = FakeRouter([[tool_call("search_evidence", {"query": "x"})], text("Original [c:1]. Another [c:2]."), text("Worse [c:1].")])
    res = make(router, Recorder()).run()
    assert res.answer == "Original [c:1]. Another [c:2]." and res.verification["corrected"] is False
    assert "correction_note" in res.verification


def test_answer_with_evidence_but_no_citations_is_repaired_once(rig):
    router = FakeRouter([[tool_call("search_evidence", {"query": "x"})], text("The dose was 5 mg daily.")],
                        chat_handler=lambda role, msgs: "The dose was 5 mg daily [c:1].")
    rec = Recorder()
    res = make(router, rec).run()
    assert res.answer == "The dose was 5 mg daily [c:1]." and [c["chunk_id"] for c in res.citations] == [1]
    assert any("citations were missing" in d["message"] for d in rec.of("notice"))


def test_failed_citation_repair_keeps_the_original_answer(rig):
    router = FakeRouter([[tool_call("search_evidence", {"query": "x"})], text("The dose was 5 mg daily.")], chat_handler=lambda role, msgs: "still nothing")
    res = make(router, Recorder()).run()
    assert res.answer == "The dose was 5 mg daily." and res.citations == []


def test_interrupted_stream_is_retried_and_empty_final_is_forced(rig):
    from app.core.errors import UpstreamError

    cut = UpstreamError("LLM stream from groq was interrupted", code="llm_stream_interrupted")
    router = FakeRouter([[tool_call("search_evidence", {"query": "x"})], cut, text("Answer [c:1].")])
    rec = Recorder()
    res = make(router, rec).run()
    assert res.answer == "Answer [c:1]." and any(d["reason"] == "stream_interrupted" for d in rec.of("answer_reset"))
    # the model keeps asking for tools on the last step and returns no text: a forced final answer is requested
    router2 = FakeRouter([[tool_call("search_evidence", {"query": "a"})], [tool_call("search_evidence", {"query": "b"}, "c2")]],
                         chat_handler=lambda role, msgs: "Forced answer [c:1].")
    res2 = make(router2, Recorder(), agent_max_steps=2).run()
    assert res2.answer == "Forced answer [c:1]." and res2.status == "done"


def test_old_tool_results_are_compacted_but_the_newest_is_kept():
    msgs = [{"role": "system", "content": "s"}] + [{"role": "tool", "tool_call_id": str(i), "content": f"<data>{'x' * 4000}</data>"} for i in range(4)]
    L.compact_tool_messages(msgs, limit=9000)
    sizes = [len(m["content"]) for m in msgs[1:]]
    assert sizes[-1] > 4000 and sizes[0] < 700 and "shortened" in msgs[1]["content"]
    assert sum(sizes) <= 9000 + 600 * 2


def test_prefetch_searches_before_the_first_model_call(rig):
    router = FakeRouter([text("The dose was 5 mg [c:1].")])
    rec = Recorder()
    res = make(router, rec, agent_prefetch=True).run()
    assert res.status == "done" and res.steps == 1 and res.tool_calls == 1
    assert rig["tool_calls"] == [("search_evidence", '{"query": "What was the dose?"}')]
    msgs = router.stream_calls[0]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user"]  # plain text: providers reject tool calls they did not generate
    assert msgs[1]["content"].startswith("What was the dose?") and msgs[1]["content"].endswith("<data>passages</data>")
    names = rec.names()
    assert names.index("tool_call") < names.index("tool_result") < names.index("answer_delta")
    assert rec.of("tool_call")[0]["step"] == 0
    assert len(router.stream_calls) == 1  # one model round trip for the answer


def test_prefetch_still_lets_the_model_use_more_tools(rig):
    router = FakeRouter([[tool_call("read_pages", {"document_id": "d1", "pages": [2]})], text("See page 2 [c:1].")])
    res = make(router, Recorder(), agent_prefetch=True).run()
    assert res.steps == 2 and res.tool_calls == 2
    assert [n for n, _ in rig["tool_calls"]] == ["search_evidence", "read_pages"]


def test_prefetch_skipped_for_follow_up_questions(rig):
    router = FakeRouter([[tool_call("search_evidence", {"query": "dose of the second trial"})], text("It was 3 mg [c:1].")])
    run = make(router, Recorder(), agent_prefetch=True)
    run.history = [("What was the dose?", "5 mg [c:1].")]
    res = run.run()
    assert res.steps == 2 and [n for n, _ in rig["tool_calls"]] == ["search_evidence"]
    assert rig["tool_calls"][0][1] == '{"query": "dose of the second trial"}'


def test_compaction_shortens_the_pre_searched_passages_first():
    q = "What was the dose?"
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": q + L.PREFETCH_MARK + "x" * 6000},
            {"role": "assistant", "content": None, "tool_calls": []}, {"role": "tool", "tool_call_id": "c", "content": "y" * 6000}]
    L.compact_tool_messages(msgs, limit=9000)
    assert msgs[1]["content"].startswith(q + L.PREFETCH_MARK) and len(msgs[1]["content"]) < 800
    assert len(msgs[3]["content"]) == 6000  # the newest result stays intact
