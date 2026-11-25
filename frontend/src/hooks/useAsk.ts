import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, agent, streamAsk } from "../lib/api";
import { applyEvent, fromRecord, newTurn, type TurnState } from "../lib/askState";

/** Conversation state for the workspace: a list of turns, one of which may be streaming. */
export function useAsk(projectId: string) {
  const [turns, setTurns] = useState<TurnState[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const ctl = useRef<AbortController | null>(null);
  const counter = useRef(0);
  const running = turns.some((t) => t.status === "running");

  // Switching project resets the conversation.
  useEffect(() => {
    ctl.current?.abort();
    setTurns([]);
    setConversationId(null);
  }, [projectId]);

  useEffect(() => () => ctl.current?.abort(), []);

  const update = useCallback((key: string, fn: (t: TurnState) => TurnState) => {
    setTurns((ts) => ts.map((t) => (t.key === key ? fn(t) : t)));
  }, []);

  const ask = useCallback(
    async (question: string, allowImports = false) => {
      const key = `t${++counter.current}`;
      setTurns((ts) => [...ts, newTurn(key, question)]);
      const c = new AbortController();
      ctl.current = c;
      let finished = false;
      try {
        await streamAsk(
          projectId,
          { question, conversationId, allowImports },
          (e) => {
            if (e.type === "notice" && e.conversation_id) setConversationId(e.conversation_id);
            if (e.type === "done") finished = true;
            update(key, (t) => applyEvent(t, e));
          },
          c.signal,
        );
        if (!finished) update(key, (t) => ({ ...t, status: "error", error: t.error ?? "The connection closed before the answer finished." }));
      } catch (e) {
        if (c.signal.aborted) return;
        const msg =
          e instanceof ApiError && e.status === 429
            ? `Too many requests${e.retryAfter ? `; try again in ${e.retryAfter}s` : ""}.`
            : e instanceof Error
              ? e.message
              : "The request failed.";
        update(key, (t) => ({ ...t, status: "error", error: msg }));
      }
    },
    [projectId, conversationId, update],
  );

  const cancel = useCallback(async () => {
    const current = turns.find((t) => t.status === "running");
    if (!current) return;
    // Ask the server to stop spending tokens, then close the stream; the stored turn is marked cancelled by the server.
    if (current.turnId) await agent.cancel(current.turnId).catch(() => undefined);
    ctl.current?.abort();
    update(current.key, (t) => ({ ...t, status: "cancelled", trace: t.trace.map((s) => ({ ...s, pending: false })) }));
  }, [turns, update]);

  const load = useCallback(async (id: string) => {
    ctl.current?.abort();
    const recs = await agent.turns(id);
    setTurns(recs.map(fromRecord));
    setConversationId(id);
  }, []);

  const reset = useCallback(() => {
    ctl.current?.abort();
    setTurns([]);
    setConversationId(null);
  }, []);

  return { turns, running, conversationId, ask, cancel, load, reset };
}
