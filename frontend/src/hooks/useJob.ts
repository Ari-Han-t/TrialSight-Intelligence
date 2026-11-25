import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Poll a job until it reaches a terminal state. `fetchJob` returns the current job; `isTerminal` decides when to stop.
 * Call `track(id)` after starting a job (or to resume one found on the server). Transient errors keep polling.
 */
export function useJobPoll<J extends { status: string }>(
  fetchJob: (id: string) => Promise<J>,
  isTerminal: (j: J) => boolean,
  onFinished?: (j: J) => void,
  intervalMs = 2000,
) {
  const [job, setJob] = useState<J | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const fetchRef = useRef(fetchJob);
  const termRef = useRef(isTerminal);
  const doneRef = useRef(onFinished);
  fetchRef.current = fetchJob;
  termRef.current = isTerminal;
  doneRef.current = onFinished;

  useEffect(() => {
    if (!jobId) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      try {
        const j = await fetchRef.current(jobId);
        if (!alive) return;
        setJob(j);
        if (termRef.current(j)) {
          setJobId(null);
          doneRef.current?.(j);
          return;
        }
      } catch {
        /* transient: try again */
      }
      if (alive) timer = setTimeout(tick, intervalMs);
    };
    void tick();
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [jobId, intervalMs]);

  const track = useCallback((id: string, initial?: J) => {
    if (initial) setJob(initial);
    setJobId(id);
  }, []);

  return { job, running: jobId !== null, track, setJob };
}
