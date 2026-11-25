import { describe, expect, it } from "vitest";
import { hideTrailingPartialMarker, pageLabel, resolveChips, splitMarkers } from "./citations";
import type { Citation } from "./types";

const cite = (n: number, chunk_id: number): Citation => ({
  n,
  chunk_id,
  document_id: "d",
  document_title: "T",
  page_start: 4,
  page_end: 4,
  section: "results",
  label: "A 2020 - Results - p.4",
  quote: "q",
});

describe("splitMarkers", () => {
  it("separates text and markers", () => {
    expect(splitMarkers("Rates were lower [c:12]. More text.")).toEqual([
      { kind: "text", text: "Rates were lower " },
      { kind: "cite", chunkIds: [12] },
      { kind: "text", text: ". More text." },
    ]);
  });

  it("merges adjacent markers and reads comma lists", () => {
    expect(splitMarkers("x [c:1][c:2] y [c:3, c:4]")).toEqual([
      { kind: "text", text: "x " },
      { kind: "cite", chunkIds: [1, 2] },
      { kind: "text", text: " y " },
      { kind: "cite", chunkIds: [3, 4] },
    ]);
  });

  it("tolerates spaces inside the brackets", () => {
    expect(splitMarkers("x [ c:176 ] y")).toEqual([
      { kind: "text", text: "x " },
      { kind: "cite", chunkIds: [176] },
      { kind: "text", text: " y" },
    ]);
  });

  it("accepts full-width brackets and leaves unrelated brackets alone", () => {
    expect(splitMarkers("a 【c:7】 [see table 2]")).toEqual([
      { kind: "text", text: "a " },
      { kind: "cite", chunkIds: [7] },
      { kind: "text", text: " [see table 2]" },
    ]);
  });
});

describe("hideTrailingPartialMarker", () => {
  it("hides an unfinished marker at the end of streamed text", () => {
    expect(hideTrailingPartialMarker("Lower risk [c:1")).toBe("Lower risk ");
    expect(hideTrailingPartialMarker("Lower risk [c")).toBe("Lower risk ");
    expect(hideTrailingPartialMarker("Lower risk [")).toBe("Lower risk ");
  });
  it("keeps finished markers and ordinary text", () => {
    expect(hideTrailingPartialMarker("Lower risk [c:1]")).toBe("Lower risk [c:1]");
    expect(hideTrailingPartialMarker("Lower risk.")).toBe("Lower risk.");
  });
});

describe("resolveChips", () => {
  it("maps chunk ids to citation numbers and flags unknown ids", () => {
    const chips = resolveChips([5, 9, 5], [cite(1, 5), cite(2, 6)]);
    expect(chips).toHaveLength(2);
    expect(chips[0]).toMatchObject({ chunkId: 5, n: 1 });
    expect(chips[1]).toMatchObject({ chunkId: 9, n: null, citation: null });
  });
});

describe("pageLabel", () => {
  it("formats single pages and ranges", () => {
    expect(pageLabel({ page_start: 4, page_end: 4 })).toBe("p. 4");
    expect(pageLabel({ page_start: 4, page_end: 6 })).toBe("pp. 4-6");
    expect(pageLabel({ page_start: null, page_end: null })).toBe("");
  });
});
