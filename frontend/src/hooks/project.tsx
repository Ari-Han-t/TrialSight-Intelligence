import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { projects as projectsApi } from "../lib/api";
import type { Project } from "../lib/types";

interface ProjectState {
  projects: Project[];
  /** true until the first list has loaded */
  loading: boolean;
  error: string | null;
  current: Project | null;
  select: (id: string) => void;
  create: (name: string, description?: string) => Promise<Project>;
  rename: (id: string, name: string, description: string) => Promise<void>;
  remove: (id: string) => Promise<void>;
  reload: () => Promise<void>;
}

const Ctx = createContext<ProjectState | null>(null);
const KEY = "ts-project";

function readStored(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function ProjectProvider({ children }: { children: ReactNode }) {
  const [list, setList] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [currentId, setCurrentId] = useState<string | null>(readStored);

  const reload = useCallback(async () => {
    try {
      setList(await projectsApi.list());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load projects");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const select = useCallback((id: string) => {
    setCurrentId(id);
    try {
      localStorage.setItem(KEY, id);
    } catch {
      /* ignore */
    }
  }, []);

  const current = useMemo(() => list.find((p) => p.id === currentId) ?? list[0] ?? null, [list, currentId]);

  const value = useMemo<ProjectState>(
    () => ({
      projects: list,
      loading,
      error,
      current,
      select,
      reload,
      create: async (name, description = "") => {
        const p = await projectsApi.create(name, description);
        setList((l) => [p, ...l.filter((x) => x.id !== p.id)]);
        select(p.id);
        return p;
      },
      rename: async (id, name, description) => {
        const p = await projectsApi.update(id, name, description);
        setList((l) => l.map((x) => (x.id === id ? p : x)));
      },
      remove: async (id) => {
        await projectsApi.remove(id);
        setList((l) => l.filter((x) => x.id !== id));
      },
    }),
    [list, loading, error, current, select, reload],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useProjects(): ProjectState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useProjects must be used inside ProjectProvider");
  return v;
}

/** The selected project; only call inside routes that render when a project exists. */
export function useProject(): Project {
  const { current } = useProjects();
  if (!current) throw new Error("No project selected");
  return current;
}
