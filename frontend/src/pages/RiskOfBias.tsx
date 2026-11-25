import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import { useSource } from "../components/SourcePanel";
import { WorkJobBar } from "../components/WorkJobBar";
import { Badge, Button, EmptyState, Field, Notice, PageHeader, Select, Spinner } from "../components/ui";
import { useProject } from "../hooks/project";
import { useJobPoll } from "../hooks/useJob";
import { ApiError, work } from "../lib/api";
import { pageLabel } from "../lib/citations";
import type { Judgement, RobAssessment, RobDomain, RobView, WorkJob } from "../lib/types";
import { citationToSource } from "./EvidenceTable";

const J_LABEL: Record<Judgement, string> = { low: "Low risk", some_concerns: "Some concerns", high: "High risk", no_information: "No information" };
const J_SYMBOL: Record<Judgement, string> = { low: "+", some_concerns: "?", high: "-", no_information: "n/a" };
const J_TONE: Record<Judgement, string> = {
  low: "bg-good-bg text-good-ink",
  some_concerns: "bg-warn-bg text-warn-ink",
  high: "bg-bad-bg text-bad-ink",
  no_information: "bg-sunken text-muted",
};

function JudgementChip({ j, edited }: { j: Judgement; edited?: boolean }) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[13px] font-medium ${J_TONE[j]}`}>
      <span aria-hidden className="font-mono text-xs">{J_SYMBOL[j]}</span>
      {J_LABEL[j]}
      {edited && <span className="text-[11px] font-normal">(edited)</span>}
    </span>
  );
}

type Sel = { id: string; domain: string } | null;

export function RiskOfBias() {
  const project = useProject();
  const [data, setData] = useState<RobView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sel, setSel] = useState<Sel>(null);
  const { open } = useSource();

  const load = useCallback(async () => {
    try {
      const d = await work.rob(project.id);
      setData(d);
      setError(null);
      return d;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load assessments");
      return null;
    }
  }, [project.id]);

  const poll = useJobPoll<WorkJob>(work.job, (j) => j.status === "ready" || j.status === "failed", () => void load());
  const { track } = poll;
  useEffect(() => {
    setData(null);
    setSel(null);
    void load().then((d) => {
      if (d?.job && (d.job.status === "queued" || d.job.status === "running")) track(d.job.id, d.job);
    });
  }, [load, track]);

  const start = async () => {
    setError(null);
    try {
      const j = await work.startRob(project.id);
      track(j.id, j);
    } catch (e) {
      if (e instanceof ApiError && e.code === "already_running") void load().then((d) => d?.job && track(d.job.id, d.job));
      else setError(e instanceof Error ? e.message : "Could not start the assessment");
    }
  };

  const replace = (a: RobAssessment) => setData((d) => (d ? { ...d, assessments: d.assessments.map((x) => (x.id === a.id ? a : x)) } : d));
  const selected = useMemo(() => {
    const a = data?.assessments.find((x) => x.id === sel?.id);
    return a && sel ? { a, domain: sel.domain } : null;
  }, [data, sel]);
  const has = (data?.assessments.length ?? 0) > 0;

  return (
    <>
      <PageHeader
        title="Risk of bias"
        actions={
          <Button variant="primary" onClick={() => void start()} disabled={poll.running}>
            {has ? "Re-run assessment" : "Draft assessment"}
          </Button>
        }
      >
        A draft of the five Cochrane RoB 2 domains for each trial, with the passage that supports each judgement. The overall judgement follows the worst domain unless you override it.
      </PageHeader>
      {data && <Notice tone="warn">{data.disclaimer}</Notice>}
      <div className="mt-4" />
      <WorkJobBar job={poll.job} running={poll.running} label="Risk-of-bias assessment" />
      {error && <Notice tone="bad" role="alert">{error}</Notice>}
      {!data && !error && <Spinner label="Loading assessments" />}

      {data && !has && !poll.running && (
        <EmptyState
          title="No assessments yet"
          action={
            project.document_count === 0 ? (
              <Link to="/" className="rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:bg-accent-hover">
                Add papers in the Library
              </Link>
            ) : (
              <Button variant="primary" onClick={() => void start()}>
                Draft assessment
              </Button>
            )
          }
        >
          {project.document_count === 0
            ? "Add trial papers to the Library first."
            : "Drafting reads each paper's methods and flow of participants and proposes a judgement per domain with a quoted passage. Abstract-only records get no judgement because the methods are missing."}
        </EmptyState>
      )}

      {data && has && (
        <>
          <p className="mb-2 text-sm text-muted">Select a judgement to read its supporting quotes, change it, or edit the rationale.</p>
          <div className="overflow-x-auto rounded-lg border border-line bg-surface">
            <table className="w-full min-w-[820px] border-collapse text-left text-sm">
              <caption className="sr-only">Risk-of-bias judgements by study and domain</caption>
              <thead className="bg-sunken text-[13px]">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Study</th>
                  {data.domains.map((d) => (
                    <th key={d.key} scope="col" className="px-3 py-2 font-medium">{d.label}</th>
                  ))}
                  <th scope="col" className="px-3 py-2 font-medium">Overall</th>
                </tr>
              </thead>
              <tbody>
                {data.assessments.map((a) => (
                  <tr key={a.id} className="border-t border-line align-top">
                    <th scope="row" className="max-w-56 px-3 py-2.5 text-left font-normal">
                      <p className="font-medium">{a.document_title ?? "Untitled"}</p>
                      <p className="text-[13px] text-muted">{[a.authors[0]?.split(" ")[0], a.year].filter(Boolean).join(" ")}</p>
                    </th>
                    {data.domains.map((d) => {
                      const dom = a.domains[d.key];
                      return (
                        <td key={d.key} className="px-2 py-2">
                          {dom && (
                            <button
                              type="button"
                              onClick={() => setSel({ id: a.id, domain: d.key })}
                              aria-label={`${d.label} for ${a.document_title ?? "study"}: ${J_LABEL[dom.judgement]}`}
                              className={`rounded-md ${sel?.id === a.id && sel.domain === d.key ? "ring-2 ring-accent" : ""}`}
                            >
                              <JudgementChip j={dom.judgement} edited={dom.edited} />
                            </button>
                          )}
                        </td>
                      );
                    })}
                    <td className="px-2 py-2">
                      <button
                        type="button"
                        onClick={() => setSel({ id: a.id, domain: "overall" })}
                        aria-label={`Overall for ${a.document_title ?? "study"}: ${J_LABEL[a.overall.judgement]}`}
                        className={`rounded-md ${sel?.id === a.id && sel.domain === "overall" ? "ring-2 ring-accent" : ""}`}
                      >
                        <JudgementChip j={a.overall.judgement} edited={a.overall.edited} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-[13px] text-muted">Symbols: + low risk, ? some concerns, - high risk, n/a no information. Colour is never the only signal.</p>
        </>
      )}

      {selected && (
        <DomainPanel
          key={`${selected.a.id}:${selected.domain}`}
          projectId={project.id}
          a={selected.a}
          domainKey={selected.domain}
          onClose={() => setSel(null)}
          onSaved={replace}
          onOpenSource={(c) => open(citationToSource(c))}
        />
      )}
    </>
  );
}

function DomainPanel({
  projectId,
  a,
  domainKey,
  onClose,
  onSaved,
  onOpenSource,
}: {
  projectId: string;
  a: RobAssessment;
  domainKey: string;
  onClose: () => void;
  onSaved: (a: RobAssessment) => void;
  onOpenSource: (c: NonNullable<RobDomain["evidence"][number]["citation"]>) => void;
}) {
  const overall = domainKey === "overall";
  const dom = overall ? null : a.domains[domainKey];
  const [judgement, setJudgement] = useState<Judgement>(overall ? a.overall.judgement : (dom?.judgement ?? "no_information"));
  const [rationale, setRationale] = useState(dom?.rationale ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const save = async () => {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const out = overall
        ? await work.patchOverall(projectId, a.id, judgement as "low" | "some_concerns" | "high")
        : await work.patchDomain(projectId, a.id, domainKey, { judgement, rationale });
      onSaved(out);
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save");
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside role="complementary" aria-label="Judgement detail" className="fixed inset-y-0 right-0 z-30 flex w-full max-w-md flex-col overflow-y-auto border-l border-line-strong bg-surface p-4 shadow-xl">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-[13px] text-muted">{a.document_title}</p>
          <h2 className="text-lg">{overall ? "Overall judgement" : dom?.label}</h2>
        </div>
        <Button small variant="ghost" onClick={onClose}>
          Close
        </Button>
      </div>
      <div className="mt-3 space-y-4 text-sm">
        {overall ? (
          <p className="text-muted">{a.overall.note ?? (a.overall.derived ? "Derived from the domain judgements." : "")}</p>
        ) : (
          <>
            {dom?.status === "needs_review" && <Badge tone="warn">Needs review</Badge>}
            <div>
              <h3 className="mb-1 text-sm">Supporting quotes</h3>
              {dom && dom.evidence.length > 0 ? (
                <ul className="space-y-2">
                  {dom.evidence.map((ev) => (
                    <li key={ev.chunk_id} className="rounded-md border border-line p-2.5">
                      <blockquote className="border-l-4 border-accent pl-2 text-[13px]">{ev.quote}</blockquote>
                      {ev.citation ? (
                        <button type="button" onClick={() => ev.citation && onOpenSource({ ...ev.citation, quote: ev.quote })} className="mt-1.5 text-[13px] text-accent underline underline-offset-2 hover:text-accent-hover">
                          {pageLabel(ev.citation) || "Open source"}
                          {ev.citation.section ? `, ${ev.citation.section}` : ""}: open page
                        </button>
                      ) : (
                        <p className="mt-1 text-[13px] text-muted">The source passage is no longer available.</p>
                      )}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-muted">No supporting quote was found for this domain.</p>
              )}
            </div>
          </>
        )}

        <div className="space-y-3 rounded-md border border-line p-3">
          <Field label="Judgement">
            {(id) => (
              <Select id={id} value={judgement} onChange={(e) => setJudgement(e.target.value as Judgement)}>
                {(Object.keys(J_LABEL) as Judgement[])
                  .filter((j) => !overall || j !== "no_information")
                  .map((j) => (
                    <option key={j} value={j}>
                      {J_LABEL[j]}
                    </option>
                  ))}
              </Select>
            )}
          </Field>
          {!overall && (
            <Field label="Rationale" hint="Up to 600 characters.">
              {(id) => <textarea id={id} rows={4} maxLength={600} value={rationale} onChange={(e) => setRationale(e.target.value)} className="w-full rounded-md border border-line-strong bg-surface px-3 py-2 text-sm" />}
            </Field>
          )}
          {error && <Notice tone="bad" role="alert">{error}</Notice>}
          {saved && <Notice tone="good" role="status">Saved. The change is kept in the edit history.</Notice>}
          <Button variant="primary" onClick={() => void save()} disabled={busy}>
            Save judgement
          </Button>
        </div>
      </div>
    </aside>
  );
}
