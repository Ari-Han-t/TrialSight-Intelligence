import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { documents, download, pageImagePath, pdfPath } from "../lib/api";
import { pageLabel } from "../lib/citations";
import { splitByQuote } from "../lib/highlight";
import type { DocumentPage } from "../lib/types";
import { useBlobUrl } from "../hooks/useBlobUrl";
import { Button, Notice, Spinner, Tabs } from "./ui";

/** What the viewer needs to show a cited passage. */
export interface SourceRef {
  documentId: string;
  title: string | null;
  label?: string;
  pageStart: number | null;
  pageEnd: number | null;
  section?: string | null;
  quote?: string;
  paginated?: boolean;
}

interface SourceCtx {
  source: SourceRef | null;
  open: (s: SourceRef) => void;
  close: () => void;
}
const Ctx = createContext<SourceCtx | null>(null);

export function SourceProvider({ children }: { children: ReactNode }) {
  const [source, setSource] = useState<SourceRef | null>(null);
  const close = useCallback(() => setSource(null), []);
  const value = useMemo(() => ({ source, open: setSource, close }), [source, close]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useSource(): SourceCtx {
  const v = useContext(Ctx);
  if (!v) throw new Error("useSource must be used inside SourceProvider");
  return v;
}

const pageCache = new Map<string, Promise<DocumentPage[]>>();
function loadPages(documentId: string): Promise<DocumentPage[]> {
  let p = pageCache.get(documentId);
  if (!p) {
    p = documents.pages(documentId);
    p.catch(() => pageCache.delete(documentId));
    pageCache.set(documentId, p);
  }
  return p;
}

type View = "page" | "text";

/** Shows the cited page: a rendered page image with the quote highlighted when the PDF is stored, and always the page text. */
export function SourcePanel({ source, onClose }: { source: SourceRef; onClose?: () => void }) {
  const page = source.pageStart ?? 1;
  const [view, setView] = useState<View>("page");
  const [pages, setPages] = useState<DocumentPage[] | null>(null);
  const [pagesError, setPagesError] = useState<string | null>(null);
  const [hasPdf, setHasPdf] = useState<boolean | null>(null);
  const [current, setCurrent] = useState(page);
  const [imageUnavailable, setImageUnavailable] = useState(false);

  useEffect(() => setCurrent(page), [page, source.documentId]);
  useEffect(() => {
    setImageUnavailable(false);
    setView("page");
  }, [source.documentId]);

  useEffect(() => {
    let alive = true;
    setPages(null);
    setPagesError(null);
    loadPages(source.documentId)
      .then((p) => alive && setPages(p))
      .catch((e: unknown) => alive && setPagesError(e instanceof Error ? e.message : "Could not load the text"));
    documents
      .get(source.documentId)
      .then((d) => alive && setHasPdf(d.source_type === "pdf" || (d.paginated && d.source_type !== "ctgov")))
      .catch(() => alive && setHasPdf(false));
    return () => {
      alive = false;
    };
  }, [source.documentId]);

  const isCited = current >= (source.pageStart ?? current) && current <= (source.pageEnd ?? source.pageStart ?? current);
  const quote = isCited ? source.quote : undefined;
  const img = useBlobUrl(view === "page" && hasPdf && source.paginated !== false ? pageImagePath(source.documentId, current, quote) : null);
  const highlighted = img.headers ? Number(img.headers.get("X-Highlight-Count") ?? "0") : 0;
  const pageText = pages?.find((p) => p.page_number === current);
  const split = useMemo(() => splitByQuote(pageText?.text ?? "", quote), [pageText, quote]);
  useEffect(() => {
    // No stored PDF (or rendering failed): fall back to the page text, which is always available.
    if (img.error) {
      setImageUnavailable(true);
      setView("text");
    }
  }, [img.error]);
  const total = pages?.length ?? 0;
  const virtual = source.paginated === false;
  const showImage = hasPdf === true && !virtual && !imageUnavailable;

  return (
    <div className="flex h-full min-h-0 flex-col" aria-label="Source viewer">
      <div className="flex items-start justify-between gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold" title={source.title ?? undefined}>
            {source.title ?? "Untitled document"}
          </p>
          <p className="text-[13px] text-muted">
            {virtual ? `Section: ${source.section ?? "record"}` : `Cited ${pageLabel({ page_start: source.pageStart, page_end: source.pageEnd })}`}
            {source.section && !virtual ? ` · ${source.section}` : ""}
          </p>
        </div>
        {onClose && (
          <Button small variant="ghost" onClick={onClose} aria-label="Close source viewer">
            Close
          </Button>
        )}
      </div>

      {source.quote && (
        <blockquote className="mx-4 mt-3 rounded-md border-l-4 border-accent bg-accent-soft px-3 py-2 text-[13px] text-accent-soft-ink">
          <span className="sr-only">Cited passage: </span>
          {source.quote}
        </blockquote>
      )}

      <div className="mt-3 flex items-center justify-between gap-2 px-4">
        {showImage ? (
          <Tabs<View>
            label="Source view"
            value={view}
            onChange={setView}
            tabs={[
              { id: "page", label: "Page image" },
              { id: "text", label: "Page text" },
            ]}
          />
        ) : (
          <span className="text-sm font-medium">{virtual ? "Record text" : "Page text"}</span>
        )}
        {!virtual && total > 0 && (
          <div className="flex items-center gap-1 text-[13px]">
            <Button small variant="ghost" disabled={current <= 1} onClick={() => setCurrent((c) => c - 1)} aria-label="Previous page">
              Prev
            </Button>
            <span aria-live="polite">
              {current} / {total}
            </span>
            <Button small variant="ghost" disabled={current >= total} onClick={() => setCurrent((c) => c + 1)} aria-label="Next page">
              Next
            </Button>
          </div>
        )}
      </div>

      <div className="min-h-0 flex-1 overflow-auto px-4 py-3" role="tabpanel" id={`panel-${view}`} aria-labelledby={`tab-${view}`}>
        {showImage && view === "page" ? (
          <>
            {img.loading && <Spinner label="Loading the page (the first page of a document can take several seconds)" />}
            {img.error && <Notice tone="warn">Could not render this page ({img.error}). The page text is available in the other tab.</Notice>}
            {img.url && (
              <>
                {quote && (
                  <p className="mb-2 text-[13px] text-muted">
                    {highlighted > 0
                      ? `Highlighted ${highlighted} match${highlighted > 1 ? "es" : ""} for the cited passage.`
                      : "The cited passage could not be located on the rendered page (it may span columns or sit in a figure or table). Check the quote above against the page."}
                  </p>
                )}
                <img src={img.url} alt={`Page ${current} of ${source.title ?? "the document"}`} className="w-full rounded border border-line bg-white" />
              </>
            )}
          </>
        ) : (
          <>
            {!pages && !pagesError && <Spinner label="Loading text" />}
            {pagesError && <Notice tone="bad">{pagesError}</Notice>}
            {pages && !pageText && <Notice tone="warn">No text stored for page {current}.</Notice>}
            {pageText && (
              <>
                {quote && !split.found && (
                  <p className="mb-2 text-[13px] text-muted">The quote was not found verbatim on this page; the stored passage may have been reflowed.</p>
                )}
                <p className="whitespace-pre-wrap text-sm leading-relaxed">
                  {split.pieces.map((p, i) => (p.mark ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>))}
                </p>
              </>
            )}
          </>
        )}
      </div>

      {hasPdf && !virtual && (
        <div className="border-t border-line px-4 py-2">
          <Button small variant="ghost" onClick={() => void download(pdfPath(source.documentId), `${source.title ?? "document"}.pdf`)}>
            Download original PDF
          </Button>
        </div>
      )}
    </div>
  );
}

/** Slide-over used by pages that do not have a permanent viewer column. */
export function SourceDrawer() {
  const { source, close } = useSource();
  useEffect(() => {
    if (!source) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [source, close]);
  if (!source) return null;
  return (
    <aside
      role="complementary"
      aria-label="Cited source"
      className="fixed inset-y-0 right-0 z-40 flex w-full max-w-xl flex-col border-l border-line-strong bg-surface shadow-xl"
    >
      <SourcePanel source={source} onClose={close} />
    </aside>
  );
}
