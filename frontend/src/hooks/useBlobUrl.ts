import { useEffect, useState } from "react";
import { fetchBlob } from "../lib/api";

export interface BlobState {
  url: string | null;
  loading: boolean;
  error: string | null;
  headers: Headers | null;
}

/** Fetch a protected resource (needs the Authorization header) and expose it as an object URL. */
export function useBlobUrl(path: string | null): BlobState {
  const [state, setState] = useState<BlobState>({ url: null, loading: false, error: null, headers: null });

  useEffect(() => {
    if (!path) {
      setState({ url: null, loading: false, error: null, headers: null });
      return;
    }
    const ctl = new AbortController();
    let objectUrl: string | null = null;
    setState((s) => ({ ...s, loading: true, error: null }));
    fetchBlob(path, ctl.signal)
      .then(({ blob, headers }) => {
        objectUrl = URL.createObjectURL(blob);
        setState({ url: objectUrl, loading: false, error: null, headers });
      })
      .catch((e: unknown) => {
        if (ctl.signal.aborted) return;
        setState({ url: null, loading: false, error: e instanceof Error ? e.message : "Could not load", headers: null });
      });
    return () => {
      ctl.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [path]);

  return state;
}
