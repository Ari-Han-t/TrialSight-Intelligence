import type { AskEvent, Citation, DoneEvent, LiteratureCandidate, TurnRec, Usage, Verification } from "./types";

export interface TraceStep {
  key: string;
  kind: "plan" | "tool";
  text?: string; // plan text
  name?: string; // tool name
  args?: unknown;
  model?: string | null;
  step?: number;
  ok?: boolean;
  ms?: number;
  summary?: string;
  pending?: boolean;
}

export type TurnStatus = "running" | "done" | "failed" | "cancelled" | "error";

export interface TurnState {
  key: string;
  question: string;
  status: TurnStatus;
  turnId?: string;
  conversationId?: string;
  trace: TraceStep[];
  notices: string[];
  answer: string;
  citations: Citation[];
  verification: Verification | null;
  error: string | null;
  usage: Usage | null;
  candidates: LiteratureCandidate[];
}

export function newTurn(key: string, question: string): TurnState {
  return { key, question, status: "running", trace: [], notices: [], answer: "", citations: [], verification: null, error: null, usage: null, candidates: [] };
}

/** Pure reducer for one turn: applies a streamed event. */
export function applyEvent(t: TurnState, e: AskEvent): TurnState {
  switch (e.type) {
    case "plan":
      return { ...t, trace: [...t.trace, { key: `plan-${t.trace.length}`, kind: "plan", text: e.text }] };
    case "tool_call":
      return {
        ...t,
        trace: [...t.trace, { key: e.id, kind: "tool", name: e.name, args: e.arguments, model: e.model, step: e.step, pending: true }],
      };
    case "tool_result":
      return {
        ...t,
        trace: t.trace.map((s) => (s.kind === "tool" && s.key === e.id ? { ...s, pending: false, ok: e.ok, ms: e.ms, summary: e.summary } : s)),
      };
    case "answer_delta":
      return { ...t, answer: t.answer + e.delta };
    case "answer_reset":
      return { ...t, answer: "" };
    case "citations":
      return { ...t, citations: e.citations };
    case "verification":
      return { ...t, verification: e.verification };
    case "notice":
      return {
        ...t,
        turnId: e.turn_id ?? t.turnId,
        conversationId: e.conversation_id ?? t.conversationId,
        // the first frame only carries ids; later notices (rate-limit waits, citation repair) are shown
        notices: e.turn_id ? t.notices : [...t.notices, e.message],
      };
    case "error":
      return { ...t, error: e.message };
    case "done":
      return finish(t, e.done);
  }
}

function finish(t: TurnState, d: DoneEvent): TurnState {
  const status: TurnStatus = d.status === "done" ? "done" : d.status === "cancelled" ? "cancelled" : "failed";
  return {
    ...t,
    status,
    turnId: d.turn_id,
    conversationId: d.conversation_id,
    usage: d.usage,
    candidates: d.literature_candidates ?? [],
    trace: t.trace.map((s) => (s.pending ? { ...s, pending: false } : s)),
  };
}

/** Rebuild a finished turn from the stored record (conversation history). */
export function fromRecord(r: TurnRec): TurnState {
  const trace: TraceStep[] = [];
  for (const ev of r.trace) {
    const d = ev.data as Record<string, unknown>;
    if (ev.event === "plan") trace.push({ key: `plan-${trace.length}`, kind: "plan", text: String(d.text ?? "") });
    else if (ev.event === "tool_call")
      trace.push({ key: String(d.id), kind: "tool", name: String(d.name), args: d.arguments, model: d.model as string | null, step: Number(d.step) });
    else if (ev.event === "tool_result") {
      const s = trace.find((x) => x.key === String(d.id));
      if (s) Object.assign(s, { ok: Boolean(d.ok), ms: Number(d.ms), summary: d.summary as string | undefined });
    }
  }
  const status: TurnStatus = r.status === "done" ? "done" : r.status === "cancelled" ? "cancelled" : r.status === "running" ? "failed" : "failed";
  return {
    key: r.id,
    question: r.question,
    status,
    turnId: r.id,
    conversationId: r.conversation_id,
    trace,
    notices: [],
    answer: r.answer,
    citations: r.citations,
    verification: r.verification,
    error: r.error,
    usage: r.usage,
    candidates: [],
  };
}
