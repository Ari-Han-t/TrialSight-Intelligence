import { describe, expect, it } from "vitest";
import { applyEvent, newTurn } from "./askState";
import type { AskEvent } from "./types";

const run = (events: AskEvent[]) => events.reduce(applyEvent, newTurn("k", "q?"));

describe("applyEvent", () => {
  it("accumulates deltas and clears them on answer_reset", () => {
    const t = run([
      { type: "answer_delta", delta: "Hel" },
      { type: "answer_delta", delta: "lo" },
    ]);
    expect(t.answer).toBe("Hello");
    expect(applyEvent(t, { type: "answer_reset", reason: "tool_call" }).answer).toBe("");
  });

  it("pairs tool_result with its tool_call and keeps the serving model", () => {
    const t = run([
      { type: "plan", text: "look up the primary outcome" },
      { type: "tool_call", id: "a", step: 1, name: "search_evidence", arguments: { query: "x" }, model: "groq:m" },
      { type: "tool_result", id: "a", step: 1, ok: true, ms: 120, name: "search_evidence", summary: "5 passages" },
    ]);
    expect(t.trace).toHaveLength(2);
    expect(t.trace[1]).toMatchObject({ kind: "tool", model: "groq:m", pending: false, ok: true, ms: 120, summary: "5 passages" });
  });

  it("takes ids from the first notice and shows later notices", () => {
    const t = run([
      { type: "notice", message: "started", turn_id: "t1", conversation_id: "c1" },
      { type: "notice", message: "The model provider is rate limiting; waiting 30s before retrying" },
    ]);
    expect(t).toMatchObject({ turnId: "t1", conversationId: "c1" });
    expect(t.notices).toEqual(["The model provider is rate limiting; waiting 30s before retrying"]);
  });

  it("finishes with the done status, usage and literature candidates", () => {
    const t = run([
      { type: "tool_call", id: "a", step: 1, name: "x", arguments: {} },
      { type: "done", done: { turn_id: "t", conversation_id: "c", status: "failed", usage: { tokens: 9 }, literature_candidates: [] } },
    ]);
    expect(t.status).toBe("failed");
    expect(t.usage?.tokens).toBe(9);
    expect(t.trace[0]?.pending).toBe(false);
  });
});
