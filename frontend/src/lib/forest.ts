// Scale math for the forest plot (free of React so it can be unit-tested).

export interface Scale {
  /** map a data value to an x pixel */
  x: (v: number) => number;
  min: number;
  max: number;
  ticks: number[];
}

const NICE_RATIO = [0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50];

function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

/**
 * Build the horizontal scale. Ratio measures (RR/OR/HR) are drawn on a log axis centred on the null value 1,
 * differences (RD) on a linear axis centred on 0, so the line of no effect sits in the middle of the plot.
 * Non-finite values, and non-positive values on a log axis, are ignored when choosing the range.
 */
export function makeScale(values: number[], logScale: boolean, nullValue: number, x0: number, x1: number): Scale {
  const finite = values.filter((v) => Number.isFinite(v) && (!logScale || v > 0));
  if (logScale) {
    const span = Math.max(...finite.map((v) => Math.abs(Math.log(v / nullValue))), Math.log(2)) * 1.08;
    const lo = nullValue * Math.exp(-span);
    const hi = nullValue * Math.exp(span);
    const llo = Math.log(lo);
    const lhi = Math.log(hi);
    return {
      x: (v) => x0 + ((Math.log(clamp(v > 0 ? v : lo, lo, hi)) - llo) / (lhi - llo)) * (x1 - x0),
      min: lo,
      max: hi,
      ticks: NICE_RATIO.filter((t) => t >= lo && t <= hi),
    };
  }
  const half = Math.max(...finite.map((v) => Math.abs(v - nullValue)), 0.05) * 1.08;
  const lo = nullValue - half;
  const hi = nullValue + half;
  return { x: (v) => x0 + ((clamp(v, lo, hi) - lo) / (hi - lo)) * (x1 - x0), min: lo, max: hi, ticks: linearTicks(lo, hi) };
}

export function linearTicks(lo: number, hi: number, target = 5): number[] {
  const raw = (hi - lo) / target;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const ticks: number[] = [];
  for (let k = Math.ceil(lo / step); k * step <= hi + 1e-9; k++) ticks.push(Number((k * step).toPrecision(12)));
  return ticks;
}

export function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return "n/a";
  return v.toFixed(digits);
}

/** Marker half-size in px, proportional to the square root of the study weight relative to the largest weight. */
export function markerSize(weight: number | undefined, maxWeight: number, min = 3, max = 8): number {
  if (!weight || maxWeight <= 0) return min + 1;
  return min + (max - min) * Math.sqrt(weight / maxWeight);
}
