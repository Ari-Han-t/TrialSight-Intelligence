import type { WorkJob } from "../lib/types";
import { Notice, ProgressBar } from "./ui";

/** Progress / failure banner for a background work job (evidence table, risk of bias). */
export function WorkJobBar({ job, running, label }: { job: WorkJob | null; running: boolean; label: string }) {
  if (running && job)
    return (
      <div className="mb-4 space-y-1.5 rounded-lg border border-line bg-surface p-3" role="status">
        <p className="text-sm font-medium">
          {label} {job.status === "queued" ? "is queued" : "is running"}
        </p>
        <ProgressBar value={job.progress} label={label} />
        <p className="text-[13px] text-muted">
          {(job.message ?? "Working through each paper").replace(/[.\s]+$/, "")}. Free model tiers can pause for a rate-limit wait, so this can take several minutes. You can leave this page; the job continues.
        </p>
      </div>
    );
  if (job && job.status === "failed")
    return (
      <div className="mb-4">
        <Notice tone="bad" role="alert">
          The last run failed: {job.error ?? "unknown error"}. You can run it again.
        </Notice>
      </div>
    );
  return null;
}
