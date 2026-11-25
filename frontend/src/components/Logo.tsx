/**
 * TrialSight mark: a miniature forest plot. A line of no effect, and three study estimates with
 * confidence intervals, drawn on a rounded tile.
 */
export function LogoMark({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" focusable="false">
      <rect width="32" height="32" rx="7" fill="var(--c-accent)" />
      <g stroke="var(--c-accent-ink)" strokeLinecap="round" fill="none">
        <path d="M16 6v20" strokeOpacity=".55" strokeWidth="1.5" />
        <path d="M9 11h10M13 17h12M8 23h8" strokeWidth="2" />
      </g>
      <g fill="var(--c-accent-ink)">
        <rect x="12.5" y="9" width="4" height="4" rx=".6" />
        <rect x="17.5" y="15" width="4" height="4" rx=".6" />
        <rect x="9.5" y="21" width="4" height="4" rx=".6" />
      </g>
    </svg>
  );
}

export function Wordmark({ size = 28 }: { size?: number }) {
  return (
    <span className="inline-flex items-center gap-2">
      <LogoMark size={size} />
      <span className="font-serif text-lg font-semibold tracking-tight">
        Trial<span className="text-accent">Sight</span>
      </span>
    </span>
  );
}
