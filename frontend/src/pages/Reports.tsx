import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { AnswerText } from "../components/AnswerText";
import { Button, Card, EmptyState, Field, Input, Notice, PageHeader, Spinner } from "../components/ui";
import { useProject } from "../hooks/project";
import { download, work } from "../lib/api";
import type { ReportRec } from "../lib/types";

export function Reports() {
  const project = useProject();
  const [reports, setReports] = useState<ReportRec[] | null>(null);
  const [active, setActive] = useState<ReportRec | null>(null);
  const [title, setTitle] = useState("");
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await work.reports(project.id);
      setReports(r);
      setActive((a) => a ?? r[0] ?? null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load reports");
    }
  }, [project.id]);

  useEffect(() => {
    setReports(null);
    setActive(null);
    void load();
  }, [load]);

  const create = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await work.createReport(project.id, { title: title.trim() || undefined, question: question.trim() || undefined });
      setReports((l) => [r, ...(l ?? [])]);
      setActive(r);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not build the report");
    } finally {
      setBusy(false);
    }
  };

  const get = async (r: ReportRec, format: "md" | "docx" | "pdf") => {
    setError(null);
    try {
      await download(work.reportPath(r.id, format), `${r.title}.${format}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Download failed");
    }
  };

  return (
    <>
      <PageHeader title="Reports">
        A written evidence summary assembled from the stored evidence table, risk-of-bias drafts and effect sizes, with a numbered reference list that points to the source pages. It is built from what is already extracted, so run those first.
      </PageHeader>

      <Card className="mb-6 p-4">
        <form onSubmit={create} className="grid gap-3 md:grid-cols-[1fr_1fr_auto] md:items-end">
          <Field label="Title" hint="Optional.">{(id) => <Input id={id} value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />}</Field>
          <Field label="Review question" hint="Optional. Shown at the top of the report.">
            {(id) => <Input id={id} value={question} maxLength={2000} onChange={(e) => setQuestion(e.target.value)} placeholder="e.g. Does high-dose oxytocin shorten labour?" />}
          </Field>
          <Button type="submit" variant="primary" disabled={busy}>
            {busy ? "Building" : "Build report"}
          </Button>
        </form>
      </Card>

      {error && <Notice tone="bad" role="alert">{error}</Notice>}
      {!reports && !error && <Spinner label="Loading reports" />}

      {reports && reports.length === 0 && (
        <EmptyState
          title="No reports yet"
          action={
            <Link to="/evidence" className="rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:bg-accent-hover">
              Check the evidence table first
            </Link>
          }
        >
          Build a report above. If the evidence table is empty the report will have little to say, so extract the table first.
        </EmptyState>
      )}

      {reports && reports.length > 0 && active && (
        <div className="grid gap-5 lg:grid-cols-[240px_minmax(0,1fr)]">
          <nav aria-label="Saved reports">
            <h2 className="mb-2 text-sm">Saved reports</h2>
            <ul className="space-y-1">
              {reports.map((r) => (
                <li key={r.id}>
                  <button
                    type="button"
                    onClick={() => setActive(r)}
                    aria-current={active.id === r.id}
                    className={`w-full rounded-md px-3 py-2 text-left text-sm ${active.id === r.id ? "bg-accent-soft text-accent-soft-ink" : "hover:bg-sunken"}`}
                  >
                    <span className="block font-medium">{r.title}</span>
                    <span className="text-[12px] text-muted">{new Date(r.created_at).toLocaleString()}</span>
                  </button>
                </li>
              ))}
            </ul>
          </nav>
          <article>
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <span className="text-sm text-muted">Download</span>
              <Button small onClick={() => void get(active, "md")}>Markdown</Button>
              <Button small onClick={() => void get(active, "docx")}>Word (.docx)</Button>
              <Button small onClick={() => void get(active, "pdf")}>PDF</Button>
            </div>
            <Card className="p-6">
              <AnswerText text={active.markdown} citations={[]} onOpen={() => undefined} />
            </Card>
          </article>
        </div>
      )}
    </>
  );
}
