import { fmtNum, makeScale, markerSize } from "../lib/forest";
import type { ForestData } from "../lib/types";

const ROW = 34;
const W = 940;
const LABEL_W = 250;
const PLOT_X0 = LABEL_W + 20;
const PLOT_X1 = 640;
const TEXT_X = 668;

/** Forest plot drawn as plain SVG. Ratio measures use a log axis centred on 1, risk difference a linear axis centred on 0. */
export function ForestPlot({ data }: { data: ForestData }) {
  const { studies, pooled, measure, null_value: nullValue, log_scale: logScale } = data;
  const rows = [...studies.map((s) => ({ kind: "study" as const, s })), ...(pooled ? [{ kind: "pooled" as const }] : [])];
  const values = [
    ...studies.flatMap((s) => [s.estimate, s.ci_low ?? s.estimate, s.ci_high ?? s.estimate]),
    ...(pooled ? [pooled.estimate, pooled.ci_low, pooled.ci_high] : []),
  ];
  const scale = makeScale(values, logScale, nullValue, PLOT_X0, PLOT_X1);
  const top = 44;
  const height = top + rows.length * ROW + 64;
  const axisY = top + rows.length * ROW + 6;
  const maxW = Math.max(0, ...studies.map((s) => s.weight ?? 0));
  const nullX = scale.x(nullValue);
  const summary = `Forest plot of ${studies.length} stud${studies.length === 1 ? "y" : "ies"}, measure ${measure}. ${studies
    .map((s) => `${s.label}: ${fmtNum(s.estimate)}${s.ci_low != null && s.ci_high != null ? ` (${fmtNum(s.ci_low)} to ${fmtNum(s.ci_high)})` : ""}`)
    .join("; ")}.`;

  return (
    <svg viewBox={`0 0 ${W} ${height}`} role="img" aria-label={summary} className="w-full min-w-[720px] text-ink" style={{ fontFamily: "var(--font-sans)" }}>
      <text x={0} y={22} fontSize={12} fontWeight={600} fill="var(--c-muted)">
        Study
      </text>
      <text x={TEXT_X} y={22} fontSize={12} fontWeight={600} fill="var(--c-muted)">
        {measure} (95% CI)
      </text>
      {pooled && (
        <text x={W - 6} y={22} fontSize={12} fontWeight={600} fill="var(--c-muted)" textAnchor="end">
          Weight
        </text>
      )}
      <line x1={0} x2={W} y1={32} y2={32} stroke="var(--c-line)" />

      {/* line of no effect */}
      <line x1={nullX} x2={nullX} y1={36} y2={axisY} stroke="var(--c-muted)" strokeDasharray="4 3" />

      {rows.map((r, i) => {
        const cy = top + i * ROW + ROW / 2;
        if (r.kind === "pooled" && pooled) {
          const x = scale.x(pooled.estimate);
          const lo = scale.x(pooled.ci_low);
          const hi = scale.x(pooled.ci_high);
          return (
            <g key="pooled">
              <line x1={0} x2={W} y1={cy - ROW / 2} y2={cy - ROW / 2} stroke="var(--c-line)" />
              <text x={0} y={cy + 4} fontSize={13} fontWeight={700} fill="currentColor">
                Pooled, fixed effect (k={pooled.k})
              </text>
              <polygon points={`${lo},${cy} ${x},${cy - 8} ${hi},${cy} ${x},${cy + 8}`} fill="var(--c-accent)" stroke="var(--c-accent)" />
              <text x={TEXT_X} y={cy + 4} fontSize={13} fontWeight={700} fill="currentColor">
                {fmtNum(pooled.estimate)} ({fmtNum(pooled.ci_low)} to {fmtNum(pooled.ci_high)})
              </text>
            </g>
          );
        }
        if (r.kind !== "study") return null;
        const s = r.s;
        const x = scale.x(s.estimate);
        const half = markerSize(s.weight, maxW);
        const lo = s.ci_low != null ? scale.x(s.ci_low) : null;
        const hi = s.ci_high != null ? scale.x(s.ci_high) : null;
        return (
          <g key={s.document_id}>
            <text x={0} y={cy + 4} fontSize={13} fill="currentColor">
              {truncate(s.label, 30)}
            </text>
            {s.events && (
              <text x={LABEL_W - 8} y={cy + 4} fontSize={11} textAnchor="end" fill="var(--c-muted)">
                {s.events.intervention_events}/{s.events.intervention_n} v {s.events.comparator_events}/{s.events.comparator_n}
              </text>
            )}
            {lo != null && hi != null && <line x1={lo} x2={hi} y1={cy} y2={cy} stroke="var(--c-ink)" strokeWidth={1.6} />}
            {lo != null && hi != null && (
              <>
                <line x1={lo} x2={lo} y1={cy - 4} y2={cy + 4} stroke="var(--c-ink)" strokeWidth={1.6} />
                <line x1={hi} x2={hi} y1={cy - 4} y2={cy + 4} stroke="var(--c-ink)" strokeWidth={1.6} />
              </>
            )}
            <rect x={x - half} y={cy - half} width={half * 2} height={half * 2} fill={s.status === "needs_review" ? "var(--c-warn-ink)" : "var(--c-accent)"} />
            <text x={TEXT_X} y={cy + 4} fontSize={13} fill="currentColor">
              {fmtNum(s.estimate)}
              {s.ci_low != null && s.ci_high != null ? ` (${fmtNum(s.ci_low)} to ${fmtNum(s.ci_high)})` : " (CI not available)"}
            </text>
            {s.weight != null && pooled && (
              <text x={W - 6} y={cy + 4} fontSize={13} textAnchor="end" fill="currentColor">
                {(((s.weight ?? 0) / Math.max(1e-12, studies.reduce((a, b) => a + (b.weight ?? 0), 0))) * 100).toFixed(1)}%
              </text>
            )}
          </g>
        );
      })}

      {/* axis */}
      <line x1={PLOT_X0} x2={PLOT_X1} y1={axisY} y2={axisY} stroke="var(--c-muted)" />
      {scale.ticks.map((t) => (
        <g key={t}>
          <line x1={scale.x(t)} x2={scale.x(t)} y1={axisY} y2={axisY + 5} stroke="var(--c-muted)" />
          <text x={scale.x(t)} y={axisY + 19} fontSize={11} textAnchor="middle" fill="var(--c-muted)">
            {t}
          </text>
        </g>
      ))}
      <text x={nullX - 8} y={axisY + 42} fontSize={11} textAnchor="end" fill="var(--c-muted)">
        Intervention lower
      </text>
      <text x={nullX + 8} y={axisY + 42} fontSize={11} textAnchor="start" fill="var(--c-muted)">
        Intervention higher
      </text>
    </svg>
  );
}

function truncate(s: string, n: number): string {
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}
