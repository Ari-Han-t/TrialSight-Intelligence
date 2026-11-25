import type { TraceStep, TurnState } from "../lib/askState";
import { Badge } from "./ui";

const TOOL_LABEL: Record<string, string> = {
  search: "Search the project",
  search_evidence: "Search the project",
  read_pages: "Read pages",
  get_table: "Open a table",
  list_documents: "List documents",
  fetch_trial: "Look up registry record",
  search_literature: "Search PubMed and Europe PMC",
  extract_pico: "Extract PICO",
  compute_effect: "Compute effect size",
};

function describeArgs(args: unknown): string {
  if (!args || typeof args !== "object") return "";
  const parts = Object.entries(args as Record<string, unknown>).map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`);
  const s = parts.join("; ");
  return s.length > 220 ? `${s.slice(0, 217)}...` : s;
}

function Step({ s }: { s: TraceStep }) {
  if (s.kind === "plan")
    return (
      <li className="flex gap-2">
        <Badge>Plan</Badge>
        <span>{s.text}</span>
      </li>
    );
  return (
    <li className="space-y-0.5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={s.pending ? "accent" : s.ok === false ? "bad" : "good"}>{s.pending ? "Running" : s.ok === false ? "Failed" : "Done"}</Badge>
        <span className="font-medium">{TOOL_LABEL[s.name ?? ""] ?? s.name}</span>
        {s.ms != null && <span className="text-muted">{s.ms} ms</span>}
        {s.model && (
          <span className="text-muted" title="Model that chose this step">
            via {s.model}
          </span>
        )}
      </div>
      {describeArgs(s.args) && <p className="pl-1 font-mono text-[12px] text-muted">{describeArgs(s.args)}</p>}
      {s.summary && <p className="pl-1 text-muted">{s.summary}</p>}
    </li>
  );
}

/** Collapsible live trace of a turn: the plan, each tool call, which model served the step, and provider waits. */
export function Trace({ turn }: { turn: TurnState }) {
  const running = turn.status === "running";
  const count = turn.trace.filter((s) => s.kind === "tool").length;
  return (
    <details open={running} className="rounded-md border border-line bg-sunken/60 text-[13px]">
      <summary className="cursor-pointer select-none px-3 py-2 font-medium">
        {running ? "Working" : "How this was answered"}
        <span className="ml-2 font-normal text-muted">
          {count} tool call{count === 1 ? "" : "s"}
          {turn.usage?.model ? ` · final model ${turn.usage.model}` : ""}
        </span>
      </summary>
      <div className="space-y-2 border-t border-line px-3 py-2">
        {turn.trace.length === 0 && turn.notices.length === 0 && <p className="text-muted">{running ? "Waiting for the agent to start." : "No steps recorded."}</p>}
        <ol className="space-y-2">
          {turn.trace.map((s) => (
            <Step key={s.key} s={s} />
          ))}
        </ol>
        {turn.notices.length > 0 && (
          <ul aria-live="polite" className="space-y-1">
            {turn.notices.map((n, i) => (
              <li key={i} className="rounded bg-warn-bg px-2 py-1 text-warn-ink">
                {n}
              </li>
            ))}
          </ul>
        )}
        {turn.usage && (
          <p className="text-muted">
            {[
              turn.usage.steps != null ? `${turn.usage.steps} steps` : null,
              turn.usage.tokens != null ? `${turn.usage.tokens.toLocaleString()} tokens` : null,
              turn.usage.latency_ms != null ? `${(turn.usage.latency_ms / 1000).toFixed(1)} s` : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        )}
      </div>
    </details>
  );
}
