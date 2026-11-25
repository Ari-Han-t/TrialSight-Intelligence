import { useCallback, useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import { Badge, Button, Card, EmptyState, Field, Input, Notice, PageHeader, ProgressBar, Spinner, Tabs } from "../components/ui";
import { useProject, useProjects } from "../hooks/project";
import { documents as docsApi } from "../lib/api";
import type { DocumentRec, ImportResponse, IngestJob, PubmedResult } from "../lib/types";

type AddTab = "upload" | "pubmed" | "ctgov";

const SOURCE_LABEL = { pdf: "PDF", ctgov: "Registry record", pubmed: "PubMed / PMC" } as const;

export function Library() {
  const project = useProject();
  const { reload } = useProjects();
  const [docs, setDocs] = useState<DocumentRec[] | null>(null);
  const [jobs, setJobs] = useState<Record<string, IngestJob>>({});
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<AddTab>("upload");
  const [message, setMessage] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [d, j] = await Promise.all([docsApi.list(project.id), docsApi.jobs(project.id)]);
      setDocs(d);
      const latest: Record<string, IngestJob> = {};
      for (const job of j) if (!latest[job.document_id]) latest[job.document_id] = job; // newest first
      setJobs(latest);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load documents");
    }
  }, [project.id]);

  useEffect(() => {
    setDocs(null);
    void refresh();
  }, [refresh]);

  const active = docs?.some((d) => d.status === "queued" || d.status === "processing") ?? false;
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => void refresh(), 2500);
    return () => clearInterval(t);
  }, [active, refresh]);

  const added = (r: ImportResponse) => {
    setMessage(r.duplicate ? "That document is already in this project." : "Added. It is being processed; this page updates by itself.");
    void refresh();
    void reload();
  };

  const remove = async (d: DocumentRec) => {
    if (!window.confirm(`Remove "${d.title ?? d.file_name ?? "this document"}" from the project? Its extracted rows are removed with it.`)) return;
    try {
      await docsApi.remove(d.id);
      await refresh();
      void reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not remove the document");
    }
  };

  const ready = docs?.filter((d) => d.status === "ready").length ?? 0;

  return (
    <>
      <PageHeader title="Library">
        The papers and registry records in <strong>{project.name}</strong>. Answers, tables and reports are built only from what is here.
      </PageHeader>

      <Card className="mb-6 p-4">
        <h2 className="mb-3 text-lg">Add to this project</h2>
        <Tabs<AddTab>
          label="Add source"
          value={tab}
          onChange={(t) => {
            setTab(t);
            setMessage(null);
          }}
          tabs={[
            { id: "upload", label: "Upload PDF" },
            { id: "pubmed", label: "PubMed / Europe PMC" },
            { id: "ctgov", label: "ClinicalTrials.gov" },
          ]}
        />
        <div className="pt-4" role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
          {tab === "upload" && <UploadForm projectId={project.id} onAdded={added} />}
          {tab === "pubmed" && <PubmedForm projectId={project.id} onAdded={added} />}
          {tab === "ctgov" && <CtgovForm projectId={project.id} onAdded={added} />}
        </div>
        {message && (
          <div className="mt-3">
            <Notice tone="accent" role="status">
              {message}
            </Notice>
          </div>
        )}
      </Card>

      {error && <Notice tone="bad" role="alert">{error}</Notice>}
      {docs === null && !error && <Spinner label="Loading documents" />}
      {docs && docs.length === 0 && (
        <EmptyState title="No documents yet">
          Upload a trial PDF, search PubMed and Europe PMC for an open-access paper, or import a registry record by its NCT number. Then ask questions in the Workspace.
        </EmptyState>
      )}
      {docs && docs.length > 0 && (
        <>
          <p className="mb-2 text-sm text-muted">
            {docs.length} document{docs.length === 1 ? "" : "s"}, {ready} ready to use.
          </p>
          <div className="overflow-x-auto rounded-lg border border-line bg-surface">
            <table className="w-full min-w-[760px] text-left text-sm">
              <caption className="sr-only">Documents in the project</caption>
              <thead className="bg-sunken text-[13px] text-muted">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Document</th>
                  <th scope="col" className="px-3 py-2 font-medium">Source</th>
                  <th scope="col" className="px-3 py-2 font-medium">Status</th>
                  <th scope="col" className="px-3 py-2 font-medium">Size</th>
                  <th scope="col" className="px-3 py-2"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {docs.map((d) => (
                  <DocRow key={d.id} d={d} job={jobs[d.id]} onRemove={() => void remove(d)} />
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  );
}

function DocRow({ d, job, onRemove }: { d: DocumentRec; job: IngestJob | undefined; onRemove: () => void }) {
  const meta = [d.authors[0] ? `${d.authors[0].split(" ")[0]}${d.authors.length > 1 ? " et al." : ""}` : null, d.year, d.journal].filter(Boolean).join(" · ");
  const ids = [...d.nct_ids, d.pmcid, d.pmid ? `PMID ${d.pmid}` : null].filter(Boolean).join(" · ");
  return (
    <tr className="border-t border-line align-top">
      <td className="max-w-md px-3 py-2.5">
        <p className="font-medium">{d.title ?? d.file_name ?? "Untitled"}</p>
        {meta && <p className="text-[13px] text-muted">{meta}</p>}
        {ids && <p className="text-[13px] text-muted">{ids}</p>}
        {d.abstract_only && <p className="mt-1 text-[13px] text-warn-ink">Abstract only: no full text was available, so methods and results detail is missing.</p>}
      </td>
      <td className="px-3 py-2.5 text-muted">
        {SOURCE_LABEL[d.source_type]}
        <br />
        <span className="text-[13px]">{d.paginated ? `${d.page_count} pages` : "no page numbers"}</span>
      </td>
      <td className="min-w-44 px-3 py-2.5">
        <StatusCell d={d} job={job} />
      </td>
      <td className="px-3 py-2.5 whitespace-nowrap text-muted">{formatBytes(d.byte_size)}</td>
      <td className="px-3 py-2.5 text-right">
        <Button small variant="danger" onClick={onRemove}>
          Remove
        </Button>
      </td>
    </tr>
  );
}

function StatusCell({ d, job }: { d: DocumentRec; job: IngestJob | undefined }) {
  if (d.status === "ready") return <Badge tone="good">Ready</Badge>;
  if (d.status === "failed")
    return (
      <div className="space-y-1">
        <Badge tone="bad">Failed</Badge>
        <p className="text-[13px] text-bad-ink">{d.error ?? job?.error ?? "Processing failed."}</p>
      </div>
    );
  const stage = job?.status === "embedding" ? "Embedding" : job?.status === "parsing" ? "Parsing" : "Queued";
  return (
    <div className="space-y-1.5">
      <Badge tone="accent">{stage}</Badge>
      <ProgressBar value={job?.progress ?? 0} label={`${stage} ${d.title ?? d.file_name ?? "document"}`} />
      {job?.message && <p className="text-[13px] text-muted">{job.message}</p>}
    </div>
  );
}

function formatBytes(n: number): string {
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}

// ---------------------------------------------------------------------------- add forms
interface FormProps {
  projectId: string;
  onAdded: (r: ImportResponse) => void;
}

function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong");
      return undefined;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}

function UploadForm({ projectId, onAdded }: FormProps) {
  const { busy, error, run } = useAction();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);

  const send = async (files: FileList | File[]) => {
    for (const f of Array.from(files)) {
      const r = await run(() => docsApi.upload(projectId, f));
      if (r) onAdded(r);
    }
  };
  const drop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    void send(e.dataTransfer.files);
  };

  return (
    <div className="space-y-2">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={drop}
        className={`rounded-lg border-2 border-dashed px-4 py-6 text-center text-sm ${over ? "border-accent bg-accent-soft" : "border-line-strong"}`}
      >
        <p>Drop PDF files here, or</p>
        <Button className="mt-2" disabled={busy} onClick={() => input.current?.click()}>
          {busy ? "Uploading" : "Choose PDF files"}
        </Button>
        <input
          ref={input}
          type="file"
          accept="application/pdf,.pdf"
          multiple
          className="sr-only"
          aria-label="PDF files"
          onChange={(e) => {
            if (e.target.files) void send(e.target.files);
            e.target.value = "";
          }}
        />
      </div>
      <p className="text-[13px] text-muted">Text-based PDFs work best. Scanned pages without a text layer are not read (no OCR).</p>
      {error && <p role="alert" className="text-sm text-bad-ink">{error}</p>}
    </div>
  );
}

function CtgovForm({ projectId, onAdded }: FormProps) {
  const [nct, setNct] = useState("");
  const { busy, error, run } = useAction();
  const valid = /^\s*nct\d{8}\s*$/i.test(nct);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const r = await run(() => docsApi.importCtgov(projectId, nct));
    if (r) {
      onAdded(r);
      setNct("");
    }
  };
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
      <div className="w-64">
        <Field label="NCT number" hint="Design, arms, eligibility, outcomes and any posted results.">
          {(id) => <Input id={id} value={nct} onChange={(e) => setNct(e.target.value)} placeholder="NCT04280705" autoComplete="off" />}
        </Field>
      </div>
      <Button type="submit" variant="primary" disabled={busy || !valid}>
        {busy ? "Importing" : "Import record"}
      </Button>
      {error && <p role="alert" className="w-full text-sm text-bad-ink">{error}</p>}
    </form>
  );
}

function PubmedForm({ projectId, onAdded }: FormProps) {
  const [q, setQ] = useState("");
  const [oa, setOa] = useState(true);
  const [results, setResults] = useState<PubmedResult[] | null>(null);
  const [importing, setImporting] = useState<string | null>(null);
  const search = useAction();
  const imp = useAction();

  const direct = /^\s*(?:pmc\d{1,9}|\d{1,9})\s*$/i.exec(q) ? q.trim() : null;

  const doImport = async (ids: { pmid?: string | null; pmcid?: string | null }, key: string) => {
    setImporting(key);
    const r = await imp.run(() => docsApi.importPubmed(projectId, ids));
    setImporting(null);
    if (r) onAdded(r);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (direct) {
      const isPmc = /^pmc/i.test(direct);
      await doImport(isPmc ? { pmcid: direct.toUpperCase() } : { pmid: direct }, "direct");
      return;
    }
    setResults(null);
    const r = await search.run(() => docsApi.searchPubmed(q.trim(), oa));
    if (r) setResults(r);
  };

  return (
    <div className="space-y-3">
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <div className="min-w-64 flex-1">
          <Field label="Search query, PMID or PMCID" hint="A PMID such as 31234567 or a PMCID imports directly. Anything else searches.">
            {(id) => <Input id={id} value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. oxytocin high dose versus low dose randomised trial" autoComplete="off" />}
          </Field>
        </div>
        <label className="flex items-center gap-2 pb-2 text-sm">
          <input type="checkbox" checked={oa} onChange={(e) => setOa(e.target.checked)} className="h-4 w-4 accent-[var(--c-accent)]" />
          Open access only
        </label>
        <Button type="submit" variant="primary" disabled={search.busy || imp.busy || q.trim().length < 2}>
          {direct ? (importing === "direct" ? "Importing" : "Import") : search.busy ? "Searching" : "Search"}
        </Button>
      </form>
      {(search.error || imp.error) && <p role="alert" className="text-sm text-bad-ink">{search.error ?? imp.error}</p>}
      {results && results.length === 0 && <p className="text-sm text-muted">No results. Try fewer words, or untick open access.</p>}
      {results && results.length > 0 && (
        <ul className="divide-y divide-line rounded-md border border-line">
          {results.map((r) => {
            const key = r.pmcid ?? r.pmid ?? r.title;
            return (
              <li key={key} className="flex flex-wrap items-start justify-between gap-3 p-3">
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium">{r.title}</p>
                  <p className="text-[13px] text-muted">
                    {[r.authors[0] ? `${r.authors[0]}${r.authors.length > 1 ? " et al." : ""}` : null, r.year, r.journal].filter(Boolean).join(" · ")}
                  </p>
                  <p className="mt-1 flex flex-wrap gap-1.5">
                    {r.is_open_access ? <Badge tone="good">Open access full text</Badge> : <Badge tone="warn">Abstract only</Badge>}
                    {r.pmid && <Badge>PMID {r.pmid}</Badge>}
                    {r.pmcid && <Badge>{r.pmcid}</Badge>}
                  </p>
                </div>
                <Button small disabled={imp.busy} onClick={() => void doImport({ pmid: r.pmid, pmcid: r.pmcid }, key)}>
                  {importing === key ? "Importing" : "Import"}
                </Button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
