import { describe, expect, it } from "vitest";
import { fmtNum, linearTicks, makeScale, markerSize } from "./forest";

describe("makeScale (ratio, log axis)", () => {
  const s = makeScale([0.5, 0.8, 1.4], true, 1, 100, 500);

  it("places the null value in the middle of the plot", () => {
    expect(s.x(1)).toBeCloseTo(300, 6);
  });
  it("is symmetric on the log scale: 0.5 and 2 are equally far from the null", () => {
    expect(s.x(1) - s.x(0.5)).toBeCloseTo(s.x(2) - s.x(1), 6);
  });
  it("orders values left to right and stays inside the range", () => {
    expect(s.x(0.5)).toBeLessThan(s.x(0.8));
    expect(s.x(0.8)).toBeLessThan(s.x(1.4));
    expect(s.x(0.001)).toBeGreaterThanOrEqual(100);
    expect(s.x(1000)).toBeLessThanOrEqual(500);
    expect(s.x(-3)).toBeGreaterThanOrEqual(100); // non-positive input does not produce NaN
  });
  it("offers only ticks inside the range", () => {
    expect(s.ticks).toContain(1);
    expect(s.ticks.every((t) => t >= s.min && t <= s.max)).toBe(true);
  });
  it("covers wide intervals", () => {
    const wide = makeScale([0.05, 12], true, 1, 0, 100);
    expect(wide.min).toBeLessThan(0.05);
    expect(wide.max).toBeGreaterThan(12);
  });
});

describe("makeScale (difference, linear axis)", () => {
  const s = makeScale([-0.1, 0.04], false, 0, 0, 200);
  it("centres zero and is linear", () => {
    expect(s.x(0)).toBeCloseTo(100, 6);
    expect(s.x(0.05) - s.x(0)).toBeCloseTo(s.x(0) - s.x(-0.05), 6);
  });
  it("ignores non-finite values when choosing the range", () => {
    const t = makeScale([Number.NaN, 0.2, Infinity], false, 0, 0, 100);
    expect(Number.isFinite(t.min) && Number.isFinite(t.max)).toBe(true);
  });
});

describe("linearTicks", () => {
  it("returns round steps that include zero for a symmetric range", () => {
    const t = linearTicks(-0.5, 0.5);
    expect(t).toContain(0);
    expect(t.every((v) => v >= -0.5 && v <= 0.5)).toBe(true);
  });
});

describe("helpers", () => {
  it("formats numbers and missing values", () => {
    expect(fmtNum(0.8123)).toBe("0.81");
    expect(fmtNum(null)).toBe("n/a");
    expect(fmtNum(Number.NaN)).toBe("n/a");
  });
  it("scales the marker with the square root of the weight", () => {
    expect(markerSize(100, 100)).toBeCloseTo(8);
    expect(markerSize(25, 100)).toBeCloseTo(3 + 5 * 0.5);
    expect(markerSize(undefined, 100)).toBe(4);
  });
});
