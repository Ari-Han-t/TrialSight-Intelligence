import { useEffect, useState } from "react";
import { Link } from "react-router";
import { ForestPlot } from "../components/ForestPlot";
import { Badge, Card, EmptyState, Field, Notice, PageHeader, Select, Spinner } from "../components/ui";
import { useProject } from "../hooks/project";
import { work } from "../lib/api";
import { fmtNum } from "../lib/forest";
import type { ForestData, Measure } from "../lib/types";

const MEASURES: { id: Measure; label: string }[] = [
  { id: "RR", label: "Risk ratio (RR)" },
  { id: "OR", label: "Odds ratio (OR)" },
  { id: "RD", label: "Risk difference (RD)" },
  { id: "HR", label: "Hazard ratio (HR), as reported" },
];

export function EffectSizes() {
  const project = useProject();
  const [measure, setMeasure] = useState<Measure>("RR");
  const [pool, setPool] = useState(false);
  const [data, setData] = useState<ForestData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const canPool = measure !== "RD";
  useEffect(() => {
    let alive = true;
    setLoading(true);
    work
      .forest(project.id, measure, pool && canPool)
      .then((d) => {
        if (!alive) return;
        setData(d);
        setError(null);
      })
      .catch((e: unknown) => alive && setError(e instanceof Error ? e.message : "Could not load effect sizes"))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [project.id, measure, pool, canPool]);

  return (
    <>
      <PageHeader title="Effect sizes">
        One estimate per study for the primary outcome, computed from the extracted counts, or copied from the paper when counts were not reported. Nothing here is pooled unless you ask.
      </PageHeader>

      <div className="mb-4 flex flex-wrap items-end gap-4">
        <div className="w-64">
          <Field label="Measure">
            {(id) => (
              <Select id={id} value={measure} onChange={(e) => setMeasure(e.target.value as Measure)}>
                {MEASURES.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
        <label className={`flex items-center gap-2 pb-2 text-sm ${canPool ? "" : "text-muted"}`}>
          <input type="checkbox" checked={pool && canPool} disabled={!canPool} onChange={(e) => setPool(e.target.checked)} className="h-4 w-4 accent-[var(--c-accent)]" />
          Add a fixed-effect pooled estimate {canPool ? "" : "(ratio measures only)"}
        </label>
      </div>

      {data && <Notice tone="warn">{data.disclaimer}</Notice>}
      <div className="mt-4" />
      {error && <Notice tone="bad" role="alert">{error}</Notice>}
      {loading && !data && <Spinner label="Loading effect sizes" />}

      {data && data.studies.length === 0 && (
        <EmptyState
          title="Nothing to plot yet"
          action={
            <Link to="/evidence" className="rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:bg-accent-hover">
              Open the evidence table
            </Link>
          }
        >
          The forest plot uses the primary outcome counts or effect estimate from the evidence table. Run the extraction there first. Studies without usable numbers are listed below the plot with the reason.
        </EmptyState>
      )}

      {data && data.studies.length > 0 && (
        <div className={loading ? "opacity-60" : ""}>
          <Card className="overflow-x-auto p-4">
            <ForestPlot data={data} />
          </Card>

          {data.pooled && (
            <Card className="mt-4 space-y-1 p-4 text-sm">
              <h2 className="text-lg">Pooled estimate</h2>
              <p>
                {data.measure} {fmtNum(data.pooled.estimate)} (95% CI {fmtNum(data.pooled.ci_low)} to {fmtNum(data.pooled.ci_high)}), {data.pooled.k} studies. Heterogeneity: Q {fmtNum(data.pooled.q)} on {data.pooled.df} df, I-squared {fmtNum(data.pooled.i_squared, 0)}%.
              </p>
              <p className="text-muted">Method: {data.pooled.method}.</p>
              <Notice tone="warn">{data.pooled.caution}</Notice>
            </Card>
          )}

          <h2 className="mt-6 mb-2 text-lg">Data behind the plot</h2>
          <div className="overflow-x-auto rounded-lg border border-line bg-surface">
            <table className="w-full min-w-[720px] text-left text-sm">
              <caption className="sr-only">Estimates per study</caption>
              <thead className="bg-sunken text-[13px] text-muted">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Study</th>
                  <th scope="col" className="px-3 py-2 font-medium">{data.measure}</th>
                  <th scope="col" className="px-3 py-2 font-medium">95% CI</th>
                  <th scope="col" className="px-3 py-2 font-medium">Events (intervention v comparator)</th>
                  <th scope="col" className="px-3 py-2 font-medium">Basis</th>
                </tr>
              </thead>
              <tbody>
                {data.studies.map((s) => (
                  <tr key={s.document_id} className="border-t border-line align-top">
                    <th scope="row" className="px-3 py-2 text-left font-medium">
                      {s.label}
                      {s.outcome && <span className="block text-[13px] font-normal text-muted">{s.outcome}</span>}
                    </th>
                    <td className="px-3 py-2">{fmtNum(s.estimate)}</td>
                    <td className="px-3 py-2">{s.ci_low != null && s.ci_high != null ? `${fmtNum(s.ci_low)} to ${fmtNum(s.ci_high)}` : "not available"}</td>
                    <td className="px-3 py-2">
                      {s.events ? `${s.events.intervention_events}/${s.events.intervention_n} v ${s.events.comparator_events}/${s.events.comparator_n}` : "n/a"}
                    </td>
                    <td className="px-3 py-2">
                      {s.source === "counts" ? <Badge tone="accent">Computed from counts</Badge> : <Badge>Reported in paper</Badge>}{" "}
                      {s.status === "needs_review" && <Badge tone="warn">Input needs review</Badge>}
                      {s.notes.map((n) => (
                        <span key={n} className="block text-[13px] text-muted">
                          {n}
                        </span>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {data && data.excluded.length > 0 && (
        <div className="mt-6">
          <h2 className="mb-2 text-lg">Not plotted</h2>
          <ul className="space-y-1 text-sm">
            {data.excluded.map((x) => (
              <li key={x.document_id}>
                <strong>{x.label}</strong>: <span className="text-muted">{x.reason}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {data?.notes.map((n) => (
        <p key={n} className="mt-3 text-[13px] text-muted">
          {n}
        </p>
      ))}
    </>
  );
}
