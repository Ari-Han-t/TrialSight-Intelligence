import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { UNAUTHORIZED_EVENT, auth, getToken, setToken } from "../lib/api";
import type { Me } from "../lib/types";

interface AuthState {
  me: Me | null;
  /** true until the stored token (if any) has been checked */
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string) => Promise<void>;
  logout: () => void;
  refresh: () => Promise<void>;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState<boolean>(() => getToken() !== null);

  const refresh = useCallback(async () => {
    setMe(await auth.me());
  }, []);

  useEffect(() => {
    if (!getToken()) return;
    let alive = true;
    auth
      .me()
      .then((m) => alive && setMe(m))
      .catch(() => {
        if (alive) setToken(null);
      })
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    const onUnauthorized = () => {
      setToken(null);
      setMe(null);
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  const enter = useCallback(async (p: Promise<{ access_token: string }>) => {
    const t = await p;
    setToken(t.access_token);
    setMe(await auth.me());
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      me,
      loading,
      login: (email, password) => enter(auth.login(email, password)),
      signup: (email, password) => enter(auth.signup(email, password)),
      logout: () => {
        setToken(null);
        setMe(null);
      },
      refresh,
    }),
    [me, loading, enter, refresh],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth must be used inside AuthProvider");
  return v;
}
