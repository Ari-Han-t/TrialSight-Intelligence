import { describe, expect, it } from "vitest";
import { safeNext } from "./nav";

describe("safeNext", () => {
  it("returns the path the user was headed to, including the query", () => {
    expect(safeNext({ from: "/oauth/consent?req=abc" })).toBe("/oauth/consent?req=abc");
  });
  it("falls back to the library for missing or malformed state", () => {
    for (const s of [null, undefined, {}, { from: 5 }, { from: "" }, "/x"]) expect(safeNext(s)).toBe("/");
  });
  it("refuses anything that could leave the site or loop", () => {
    for (const from of ["//evil.example", "https://evil.example", "/\\evil.example", "javascript:alert(1)", "/login"]) {
      expect(safeNext({ from })).toBe("/");
    }
  });
});
