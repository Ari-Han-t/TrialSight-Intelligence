import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { WorkJobBar } from "../components/WorkJobBar";
import { useSource, type SourceRef } from "../components/SourcePanel";
import { Badge, Button, EmptyState, Field, Input, Notice, PageHeader, Select, Spinner } from "../components/ui";
import { useProject } from "../hooks/project";
import { useJobPoll } from "../hooks/useJob";
import { ApiError, download, work } from "../lib/api";
import { pageLabel } from "../lib/citations";
import type { Cell, CellCitation, CellEditRec, EvidenceRow, EvidenceTable, FieldMeta, WorkJob } from "../lib/types";

export function citationToSource(c: CellCitation): SourceRef {
  return { documentId: c.document_id, title: c.document_title, label: c.label, pageStart: c.page_start, pageEnd: c.page_end, section: c.section, quote: c.quote };
}

const GROUP_LABEL: Record<string, string> = { design: "Design", pico: "PICO", results: "Results", safety: "Safety", funding: "Funding" };

interface Selected {
  row: EvidenceRow;
  field: FieldMeta;
}

export function EvidenceTablePage() {
  const project = useProject();
  const [table, setTable] = useState<EvidenceTable | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<{ rowId: string; field: string } | null>(null);
  const [includeRob, setIncludeRob] = useState(true);
  const [exportError, setExportError] = useState<string | null>(null);
  const { open } = useSource();

  const load = useCallback(async () => {
    try {
      const t = await work.evidence(project.id);
      setTable(t);
      setError(null);
      return t;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load the table");
      return null;
    }
  }, [project.id]);

  const poll = useJobPoll<WorkJob>(work.job, (j) => j.status === "ready" || j.status === "failed", () => void load());
  const { track } = poll;

  useEffect(() => {
    setTable(null);
    setSelected(null);
    void load().then((t) => {
      if (t?.job && (t.job.status === "queued" || t.job.status === "running")) track(t.job.id, t.job);
    });
  }, [load, track]);

  const start = async () => {
    setError(null);
    try {
      const j = await work.startEvidence(project.id);
      track(j.id, j);
    } catch (e) {
      if (e instanceof ApiError && e.code === "already_running") void load().then((t) => t?.job && track(t.job.id, t.job));
      else setError(e instanceof Error ? e.message : "Could not start the extraction");
    }
  };

  const exportAs = async (format: "csv" | "xlsx") => {
    setExportError(null);
    try {
      await download(work.exportPath(project.id, format, includeRob), `evidence-table.${format}`);
    } catch (e) {
      setExportError(e instanceof Error ? e.message : "Export failed");
    }
  };

  const sel: Selected | null = useMemo(() => {
    if (!table || !selected) return null;
    const row = table.rows.find((r) => r.id === selected.rowId);
    const field = table.fields.find((f) => f.key === selected.field);
    return row && field ? { row, field } : null;
  }, [table, selected]);

  const updateCell = (rowId: string, field: string, cell: Cell) =>
    setTable((t) => (t ? { ...t, rows: t.rows.map((r) => (r.id === rowId ? { ...r, cells: { ...r.cells, [field]: cell } } : r)) } : t));

  const needsReview = table?.rows.reduce((n, r) => n + Object.values(r.cells).filter((c) => c.status === "needs_review").length, 0) ?? 0;
  const hasRows = (table?.rows.length ?? 0) > 0;

  return (
    <>
      <PageHeader
        title="Evidence table"
        actions={
          <>
            {hasRows && (
              <>
                <label className="flex items-center gap-1.5 text-[13px] text-muted">
                  <input type="checkbox" checked={includeRob} onChange={(e) => setIncludeRob(e.target.checked)} className="h-4 w-4 accent-[var(--c-accent)]" />
                  Include risk of bias
                </label>
                <Button onClick={() => void exportAs("csv")}>Export CSV</Button>
                <Button onClick={() => void exportAs("xlsx")}>Export XLSX</Button>
              </>
            )}
            <Button variant="primary" onClick={() => void start()} disabled={poll.running}>
              {hasRows ? "Re-run extraction" : "Extract evidence table"}
            </Button>
          </>
        }
      >
        One row per study: design, population, intervention, comparator, outcomes, results, safety and funding. Every value links to the passage it was read from.
      </PageHeader>

      {table && <Notice tone="warn">{table.disclaimer}</Notice>}
      <div className="mt-4" />
      <WorkJobBar job={poll.job} running={poll.running} label="Evidence extraction" />
      {error && <Notice tone="bad" role="alert">{error}</Notice>}
      {exportError && <Notice tone="bad" role="alert">{exportError}</Notice>}
      {!table && !error && <Spinner label="Loading the table" />}

      {table && !hasRows && !poll.running && (
        <EmptyState
          title="No evidence table yet"
          action={
            project.document_count === 0 ? (
              <Link to="/" className="rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:bg-accent-hover">
                Add papers in the Library
              </Link>
            ) : (
              <Button variant="primary" onClick={() => void start()}>
                Extract evidence table
              </Button>
            )
          }
        >
          {project.document_count === 0
            ? "The project has no documents. Add trial papers first, wait until they are Ready, then extract."
            : "Extraction reads every ready document in the project and fills one row per study. It uses the language model, so it can take a few minutes. Re-running keeps the cells you edited."}
        </EmptyState>
      )}

      {table && hasRows && (
        <>
          <p className="mb-2 text-sm text-muted">
            {table.rows.length} stud{table.rows.length === 1 ? "y" : "ies"}.{" "}
            {needsReview > 0 ? <strong className="text-warn-ink">{needsReview} cell{needsReview === 1 ? "" : "s"} flagged for review.</strong> : "No cells flagged for review."} Select a cell to see its source, edit it, or mark it reviewed.
          </p>
          <div className="max-h-[70vh] overflow-auto rounded-lg border border-line bg-surface">
            <table className="w-max min-w-full border-separate border-spacing-0 text-left text-[13px]">
              <caption className="sr-only">Evidence table, one row per study</caption>
              <thead className="sticky top-0 z-20 bg-sunken">
                <tr>
                  <th scope="col" className="sticky left-0 z-30 w-48 min-w-48 border-r border-b border-line bg-sunken px-3 py-2 font-medium">
                    Study
                  </th>
                  {table.fields.map((f, i) => {
                    const prev = table.fields[i - 1];
                    return (
                      <th key={f.key} scope="col" className="w-56 min-w-56 border-b border-line px-3 py-2 font-medium">
                        {(!prev || prev.group !== f.group) && <span className="mb-0.5 block text-[11px] tracking-wide text-muted uppercase">{GROUP_LABEL[f.group] ?? f.group}</span>}
                        {f.label}
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {table.rows.map((r) => (
                  <tr key={r.id} className="align-top">
                    <th scope="row" className="sticky left-0 z-10 border-r border-b border-line bg-surface px-3 py-2 text-left font-normal">
                      <p className="font-medium">{r.document_title ?? "Untitled"}</p>
                      <p className="text-muted">
                        {[r.authors[0] ? r.authors[0].split(" ")[0] : null, r.year].filter(Boolean).join(" ")}
                        {r.abstract_only ? " · abstract only" : ""}
                      </p>
                    </th>
                    {table.fields.map((f) => {
                      const c = r.cells[f.key];
                      const active = selected?.rowId === r.id && selected.field === f.key;
                      return (
                        <td key={f.key} className={`border-b border-line p-0 ${active ? "bg-accent-soft" : ""}`}>
                          <button
                            type="button"
                            onClick={() => setSelected({ rowId: r.id, field: f.key })}
                            aria-label={`${f.label} for ${r.document_title ?? "study"}: ${c?.display || "not reported"}${c?.status === "needs_review" ? ", needs review" : ""}`}
                            className="block h-full w-full px-3 py-2 text-left hover:bg-sunken"
                          >
                            <CellView cell={c} />
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {sel && (
        <CellPanel
          key={`${sel.row.id}:${sel.field.key}`}
          projectId={project.id}
          row={sel.row}
          field={sel.field}
          onClose={() => setSelected(null)}
          onOpenSource={(c) => open(citationToSource(c))}
          onUpdated={(cell) => updateCell(sel.row.id, sel.field.key, cell)}
        />
      )}
    </>
  );
}

function CellView({ cell }: { cell: Cell | undefined }) {
  if (!cell || cell.status === "not_reported" || !cell.display) return <span className="text-muted italic">Not reported</span>;
  return (
    <span className="block">
      <span className="line-clamp-4">{cell.display}</span>
      <span className="mt-1 flex flex-wrap items-center gap-1">
        {cell.status === "needs_review" && <Badge tone="warn" title="The extraction was uncertain or could not be verified; check this cell">Review</Badge>}
        {cell.edited && <Badge tone="accent">Edited</Badge>}
        {cell.citations.length > 0 && <span className="text-[11px] text-muted">{cell.citations.length} source{cell.citations.length === 1 ? "" : "s"}</span>}
        {cell.confidence === "low" && cell.status !== "needs_review" && <span className="text-[11px] text-muted">low confidence</span>}
      </span>
    </span>
  );
}

// ---------------------------------------------------------------------------- cell panel
function CellPanel({
  projectId,
  row,
  field,
  onClose,
  onOpenSource,
  onUpdated,
}: {
  projectId: string;
  row: EvidenceRow;
  field: FieldMeta;
  onClose: () => void;
  onOpenSource: (c: CellCitation) => void;
  onUpdated: (c: Cell) => void;
}) {
  const cell = row.cells[field.key];
  const [history, setHistory] = useState<CellEditRec[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);

  const loadHistory = useCallback(() => {
    work.history(projectId, row.id, field.key).then(setHistory).catch(() => setHistory([]));
  }, [projectId, row.id, field.key]);
  useEffect(loadHistory, [loadHistory]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const patch = async (p: Parameters<typeof work.patchCell>[3]) => {
    setBusy(true);
    setError(null);
    try {
      onUpdated(await work.patchCell(projectId, row.id, field.key, p));
      setEditing(false);
      loadHistory();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save");
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside role="complementary" aria-label={`${field.label} detail`} className="fixed inset-y-0 right-0 z-30 flex w-full max-w-md flex-col overflow-y-auto border-l border-line-strong bg-surface p-4 shadow-xl">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-[13px] text-muted">{row.document_title}</p>
          <h2 className="text-lg">{field.label}</h2>
        </div>
        <Button small variant="ghost" onClick={onClose}>
          Close
        </Button>
      </div>

      <div className="mt-3 space-y-3 text-sm">
        <div className="rounded-md border border-line bg-sunken/60 p-3">
          {cell && cell.display ? <p className="whitespace-pre-wrap">{cell.display}</p> : <p className="text-muted italic">Not reported in the sources.</p>}
          <p className="mt-2 flex flex-wrap gap-1.5">
            {cell?.status === "needs_review" && <Badge tone="warn">Needs review</Badge>}
            {cell?.status === "extracted" && <Badge tone="good">Extracted</Badge>}
            {cell?.edited && <Badge tone="accent">Edited by a reviewer</Badge>}
            {cell && <Badge>{cell.confidence} confidence</Badge>}
          </p>
          {cell?.note && <p className="mt-2 text-[13px] text-muted">Note: {cell.note}</p>}
        </div>

        <div>
          <h3 className="mb-1 text-sm">Where this comes from</h3>
          {cell && cell.citations.length > 0 ? (
            <ul className="space-y-1.5">
              {cell.citations.map((c) => (
                <li key={c.chunk_id}>
                  <button type="button" onClick={() => onOpenSource(c)} className="w-full rounded-md border border-line px-2.5 py-2 text-left text-[13px] hover:bg-sunken">
                    <span className="block font-medium">
                      {c.document_title} {c.page_start != null && <span className="font-normal text-muted">({pageLabel(c)}{c.section ? `, ${c.section}` : ""})</span>}
                    </span>
                    <span className="line-clamp-3 text-muted">{c.quote}</span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted">No supporting passage is attached to this cell.</p>
          )}
        </div>

        {error && <Notice tone="bad" role="alert">{error}</Notice>}

        {editing ? (
          <EditForm field={field} cell={cell} busy={busy} onCancel={() => setEditing(false)} onSave={(value) => void patch({ value })} />
        ) : (
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => setEditing(true)}>Edit value</Button>
            <Button disabled={busy || !cell || cell.status === "extracted"} onClick={() => void patch({ status: "extracted" })} title="Confirm the value against the source">
              Mark as reviewed
            </Button>
            <Button disabled={busy || !cell || cell.status === "not_reported"} onClick={() => void patch({ value: null })}>
              Mark not reported
            </Button>
          </div>
        )}

        <div>
          <h3 className="mb-1 text-sm">Edit history</h3>
          {history === null ? (
            <Spinner label="Loading history" />
          ) : history.length === 0 ? (
            <p className="text-muted">No edits yet. The value is as extracted.</p>
          ) : (
            <ul className="space-y-1.5 text-[13px]">
              {history.map((h) => (
                <li key={h.id} className="rounded border border-line px-2 py-1.5">
                  <span className="text-muted">{new Date(h.at).toLocaleString()}</span>
                  <br />
                  <span className="text-muted">From</span> {fmtHistoryValue(h.old)} <span className="text-muted">to</span> {fmtHistoryValue(h.new)}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </aside>
  );
}

function fmtHistoryValue(c: Partial<Cell> | null): string {
  if (!c || c.value == null) return "not reported";
  if (typeof c.value === "object") return JSON.stringify(c.value);
  return String(c.value);
}

function EditForm({ field, cell, busy, onSave, onCancel }: { field: FieldMeta; cell: Cell | undefined; busy: boolean; onSave: (v: unknown) => void; onCancel: () => void }) {
  const v = cell?.value;
  const [text, setText] = useState(typeof v === "string" || typeof v === "number" ? String(v) : "");
  const obj = (v && typeof v === "object" ? (v as Record<string, unknown>) : {}) as Record<string, unknown>;
  const [counts, setCounts] = useState({
    outcome: String(obj.outcome ?? ""),
    intervention_events: String(obj.intervention_events ?? ""),
    intervention_n: String(obj.intervention_n ?? ""),
    comparator_events: String(obj.comparator_events ?? ""),
    comparator_n: String(obj.comparator_n ?? ""),
  });
  const [effect, setEffect] = useState({
    measure: String(obj.measure ?? "RR"),
    estimate: String(obj.estimate ?? ""),
    ci_low: String(obj.ci_low ?? ""),
    ci_high: String(obj.ci_high ?? ""),
    p_value: String(obj.p_value ?? ""),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (field.kind === "int") onSave(text.trim() === "" ? null : Number(text));
    else if (field.kind === "text") onSave(text.trim() === "" ? null : text.trim());
    else if (field.kind === "counts")
      onSave({
        outcome: counts.outcome,
        intervention_events: Number(counts.intervention_events),
        intervention_n: Number(counts.intervention_n),
        comparator_events: Number(counts.comparator_events),
        comparator_n: Number(counts.comparator_n),
      });
    else
      onSave({
        measure: effect.measure,
        estimate: Number(effect.estimate),
        ci_low: effect.ci_low === "" ? null : Number(effect.ci_low),
        ci_high: effect.ci_high === "" ? null : Number(effect.ci_high),
        p_value: effect.p_value === "" ? null : effect.p_value,
      });
  };

  const num = (label: string, key: keyof typeof counts) => (
    <Field label={label}>{(id) => <Input id={id} type="number" min={0} required value={counts[key]} onChange={(e) => setCounts({ ...counts, [key]: e.target.value })} />}</Field>
  );

  return (
    <form onSubmit={submit} className="space-y-3 rounded-md border border-line p-3" aria-label={`Edit ${field.label}`}>
      {field.kind === "text" && (
        <Field label="Value" hint="Leave empty to mark the field as not reported.">
          {(id) => <textarea id={id} rows={4} value={text} onChange={(e) => setText(e.target.value)} className="w-full rounded-md border border-line-strong bg-surface px-3 py-2 text-sm" />}
        </Field>
      )}
      {field.kind === "int" && <Field label="Whole number">{(id) => <Input id={id} type="number" min={0} step={1} value={text} onChange={(e) => setText(e.target.value)} />}</Field>}
      {field.kind === "counts" && (
        <>
          <Field label="Outcome">{(id) => <Input id={id} value={counts.outcome} onChange={(e) => setCounts({ ...counts, outcome: e.target.value })} />}</Field>
          <div className="grid grid-cols-2 gap-2">
            {num("Intervention events", "intervention_events")}
            {num("Intervention total", "intervention_n")}
            {num("Comparator events", "comparator_events")}
            {num("Comparator total", "comparator_n")}
          </div>
        </>
      )}
      {field.kind === "effect" && (
        <div className="grid grid-cols-2 gap-2">
          <Field label="Measure">
            {(id) => (
              <Select id={id} value={effect.measure} onChange={(e) => setEffect({ ...effect, measure: e.target.value })}>
                {["RR", "OR", "HR", "RD", "MD", "other"].map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Estimate">{(id) => <Input id={id} type="number" step="any" required value={effect.estimate} onChange={(e) => setEffect({ ...effect, estimate: e.target.value })} />}</Field>
          <Field label="95% CI low">{(id) => <Input id={id} type="number" step="any" value={effect.ci_low} onChange={(e) => setEffect({ ...effect, ci_low: e.target.value })} />}</Field>
          <Field label="95% CI high">{(id) => <Input id={id} type="number" step="any" value={effect.ci_high} onChange={(e) => setEffect({ ...effect, ci_high: e.target.value })} />}</Field>
          <Field label="P value">{(id) => <Input id={id} value={effect.p_value} onChange={(e) => setEffect({ ...effect, p_value: e.target.value })} />}</Field>
        </div>
      )}
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={busy}>
          Save
        </Button>
        <Button type="button" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
