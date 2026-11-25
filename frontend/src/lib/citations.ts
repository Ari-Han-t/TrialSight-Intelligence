import type { Citation } from "./types";

// Mirrors the backend marker grammar: [c:12], [c:12, c:13], [c:12,13]; full-width brackets are accepted too.
const MARKER = /[\[\u3010]\s*c:\s*(\d+(?:\s*,\s*(?:c:\s*)?\d+)*)\s*[\]\u3011]/g;

export type Segment = { kind: "text"; text: string } | { kind: "cite"; chunkIds: number[] };

/** Split answer text into plain text and citation-marker segments. Adjacent markers merge into one group. */
export function splitMarkers(text: string): Segment[] {
  const out: Segment[] = [];
  let last = 0;
  for (const m of text.matchAll(MARKER)) {
    const start = m.index ?? 0;
    if (start > last) out.push({ kind: "text", text: text.slice(last, start) });
    const ids = (m[1] ?? "").match(/\d+/g)?.map(Number) ?? [];
    const prev = out[out.length - 1];
    if (prev && prev.kind === "cite" && start === last) prev.chunkIds.push(...ids);
    else out.push({ kind: "cite", chunkIds: ids });
    last = start + m[0].length;
  }
  if (last < text.length) out.push({ kind: "text", text: text.slice(last) });
  return out;
}

/** A marker still being streamed ("[c:1" without its closing bracket) must not flash as raw text. */
export function hideTrailingPartialMarker(text: string): string {
  return text.replace(/[\[\u3010]\s*c?:?[\d\s,c:]*$/, "");
}

export interface ResolvedChip {
  chunkId: number;
  n: number | null;
  citation: Citation | null;
}

export function resolveChips(ids: number[], citations: Citation[]): ResolvedChip[] {
  const by = new Map(citations.map((c) => [c.chunk_id, c]));
  const seen = new Set<number>();
  const chips: ResolvedChip[] = [];
  for (const id of ids) {
    if (seen.has(id)) continue;
    seen.add(id);
    const c = by.get(id) ?? null;
    chips.push({ chunkId: id, n: c?.n ?? null, citation: c });
  }
  return chips;
}

export function pageLabel(c: { page_start: number | null; page_end: number | null }): string {
  if (c.page_start == null) return "";
  return c.page_end != null && c.page_end !== c.page_start ? `pp. ${c.page_start}-${c.page_end}` : `p. ${c.page_start}`;
}
