import { Fragment, type ReactNode } from "react";
import { hideTrailingPartialMarker, pageLabel, resolveChips, splitMarkers } from "../lib/citations";
import type { Citation } from "../lib/types";

export function CitationChip({ chunkId, citation, onOpen }: { chunkId: number; citation: Citation | null; onOpen: (c: Citation) => void }) {
  if (!citation) {
    return (
      <span
        title="This citation could not be resolved to a stored passage"
        className="mx-0.5 inline-block rounded border border-dashed border-line-strong px-1 text-[11px] text-muted align-baseline"
      >
        ref {chunkId}
      </span>
    );
  }
  const where = `${citation.label || citation.document_title || "source"}`;
  return (
    <button
      type="button"
      onClick={() => onOpen(citation)}
      title={`${where}${citation.quote ? `: "${citation.quote.slice(0, 160)}"` : ""}`}
      aria-label={`Citation ${citation.n}: ${where}${citation.page_start != null ? `, ${pageLabel(citation)}` : ""}. Open source`}
      className="mx-0.5 inline-flex min-w-5 items-center justify-center rounded bg-accent-soft px-1.5 align-baseline text-[11px] font-semibold text-accent-soft-ink hover:bg-accent hover:text-accent-ink"
    >
      {citation.n}
    </button>
  );
}

function inline(text: string, citations: Citation[], onOpen: (c: Citation) => void, keyPrefix: string): ReactNode[] {
  const out: ReactNode[] = [];
  splitMarkers(text).forEach((seg, i) => {
    if (seg.kind === "cite") {
      resolveChips(seg.chunkIds, citations).forEach((chip) =>
        out.push(<CitationChip key={`${keyPrefix}-${i}-${chip.chunkId}`} chunkId={chip.chunkId} citation={chip.citation} onOpen={onOpen} />),
      );
    } else {
      // **bold** and `code`
      seg.text.split(/(\*\*[^*]+\*\*)/g).forEach((part, j) => {
        if (part.startsWith("**") && part.endsWith("**") && part.length > 4) out.push(<strong key={`${keyPrefix}-${i}-${j}`}>{part.slice(2, -2)}</strong>);
        else if (part) out.push(<Fragment key={`${keyPrefix}-${i}-${j}`}>{part}</Fragment>);
      });
    }
  });
  return out;
}

type Block =
  | { t: "p"; text: string }
  | { t: "h"; level: number; text: string }
  | { t: "ul"; items: string[] }
  | { t: "ol"; items: string[] }
  | { t: "table"; rows: string[][] };

export function parseBlocks(md: string): Block[] {
  const blocks: Block[] = [];
  const lines = md.split(/\r?\n/);
  let i = 0;
  while (i < lines.length) {
    const line = lines[i] ?? "";
    if (!line.trim()) {
      i++;
      continue;
    }
    const h = /^(#{1,4})\s+(.*)$/.exec(line);
    if (h) {
      blocks.push({ t: "h", level: (h[1] ?? "#").length, text: h[2] ?? "" });
      i++;
    } else if (/^\s*[-*]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
      const ordered = /^\s*\d+[.)]\s+/.test(line);
      const items: string[] = [];
      while (i < lines.length && (ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*]\s+/).test(lines[i] ?? "")) {
        items.push((lines[i] ?? "").replace(ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*]\s+/, ""));
        i++;
      }
      blocks.push(ordered ? { t: "ol", items } : { t: "ul", items });
    } else if (line.trim().startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && (lines[i] ?? "").trim().startsWith("|")) {
        const cells = (lines[i] ?? "").trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        if (!cells.every((c) => /^:?-{2,}:?$/.test(c))) rows.push(cells);
        i++;
      }
      blocks.push({ t: "table", rows });
    } else {
      const para: string[] = [];
      while (i < lines.length && (lines[i] ?? "").trim() && !/^(#{1,4}\s|\s*[-*]\s+|\s*\d+[.)]\s+|\s*\|)/.test(lines[i] ?? "")) {
        para.push(lines[i] ?? "");
        i++;
      }
      blocks.push({ t: "p", text: para.join(" ") });
    }
  }
  return blocks;
}

/** Renders the agent's markdown answer with [c:ID] markers turned into clickable citation chips. */
export function AnswerText({ text, citations, streaming, onOpen }: { text: string; citations: Citation[]; streaming?: boolean; onOpen: (c: Citation) => void }) {
  const shown = streaming ? hideTrailingPartialMarker(text) : text;
  const blocks = parseBlocks(shown);
  return (
    <div className="space-y-3 text-[15px] leading-relaxed">
      {blocks.map((b, bi) => {
        const k = `b${bi}`;
        if (b.t === "h") return <h3 key={k} className="mt-2 text-base">{inline(b.text, citations, onOpen, k)}</h3>;
        if (b.t === "p") return <p key={k}>{inline(b.text, citations, onOpen, k)}</p>;
        if (b.t === "ul")
          return (
            <ul key={k} className="list-disc space-y-1 pl-5">
              {b.items.map((it, ii) => <li key={ii}>{inline(it, citations, onOpen, `${k}-${ii}`)}</li>)}
            </ul>
          );
        if (b.t === "ol")
          return (
            <ol key={k} className="list-decimal space-y-1 pl-5">
              {b.items.map((it, ii) => <li key={ii}>{inline(it, citations, onOpen, `${k}-${ii}`)}</li>)}
            </ol>
          );
        const [head, ...rest] = b.rows;
        return (
          <div key={k} className="overflow-x-auto">
            <table className="min-w-full border-collapse text-sm">
              <thead>
                <tr>{head?.map((c, ci) => <th key={ci} scope="col" className="border border-line bg-sunken px-2 py-1 text-left font-medium">{inline(c, citations, onOpen, `${k}h${ci}`)}</th>)}</tr>
              </thead>
              <tbody>
                {rest.map((r, ri) => (
                  <tr key={ri}>{r.map((c, ci) => <td key={ci} className="border border-line px-2 py-1 align-top">{inline(c, citations, onOpen, `${k}r${ri}c${ci}`)}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      })}
      {streaming && <span aria-hidden className="inline-block h-4 w-1.5 animate-pulse bg-accent align-middle" />}
    </div>
  );
}
