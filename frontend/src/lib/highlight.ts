/** Find where `quote` occurs in `text`, tolerating differences in whitespace and in how hyphenated line breaks were joined. */
export function findQuote(text: string, quote: string): { start: number; end: number } | null {
  const words = quote
    .replace(/\.\.\.$/, "")
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return null;
  const esc = (w: string) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // Try the whole quote, then progressively shorter leading runs (quotes may be trimmed or span a paragraph break).
  for (const n of [words.length, 12, 8, 5, 3]) {
    if (n > words.length) continue;
    const run = words.slice(0, n);
    if (run.join(" ").length < 12) continue;
    const re = new RegExp(run.map(esc).join("[\\s\\-­]*\\s*"), "i");
    const m = re.exec(text);
    if (m) return { start: m.index, end: m.index + m[0].length };
  }
  return null;
}

export interface Piece {
  text: string;
  mark: boolean;
}

export function splitByQuote(text: string, quote: string | undefined): { pieces: Piece[]; found: boolean } {
  if (!quote) return { pieces: [{ text, mark: false }], found: false };
  const hit = findQuote(text, quote);
  if (!hit) return { pieces: [{ text, mark: false }], found: false };
  return {
    pieces: [
      { text: text.slice(0, hit.start), mark: false },
      { text: text.slice(hit.start, hit.end), mark: true },
      { text: text.slice(hit.end), mark: false },
    ].filter((p) => p.text.length > 0),
    found: true,
  };
}
