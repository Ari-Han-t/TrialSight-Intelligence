import { describe, expect, it } from "vitest";
import { findQuote, splitByQuote } from "./highlight";

const page = "Methods\nAdults were randomised 1:1 to drug X or placebo.\nThe primary outcome was admission within 28 days.";

describe("findQuote", () => {
  it("finds an exact quote", () => {
    const q = "Adults were randomised 1:1 to drug X or placebo.";
    const hit = findQuote(page, q);
    expect(hit && page.slice(hit.start, hit.end)).toBe(q);
  });
  it("tolerates different whitespace and line breaks", () => {
    const hit = findQuote(page, "primary outcome   was admission\nwithin 28 days");
    expect(hit).not.toBeNull();
  });
  it("falls back to the leading words when the tail differs", () => {
    const hit = findQuote(page, "Adults were randomised 1:1 to drug X or placebo, and then something not on the page");
    expect(hit).not.toBeNull();
  });
  it("returns null when the quote is absent", () => {
    expect(findQuote(page, "completely unrelated sentence about something else")).toBeNull();
  });
});

describe("splitByQuote", () => {
  it("marks the matched part only", () => {
    const { pieces, found } = splitByQuote(page, "primary outcome was admission");
    expect(found).toBe(true);
    expect(pieces.filter((p) => p.mark).map((p) => p.text)).toEqual(["primary outcome was admission"]);
    expect(pieces.map((p) => p.text).join("")).toBe(page);
  });
  it("returns the whole text unmarked without a quote", () => {
    expect(splitByQuote(page, undefined)).toEqual({ pieces: [{ text: page, mark: false }], found: false });
  });
});
