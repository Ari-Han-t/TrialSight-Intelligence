import { useState, type FormEvent } from "react";
import { NavLink, Outlet, useLocation } from "react-router";
import { useAuth } from "../hooks/auth";
import { useProjects } from "../hooks/project";
import { useTheme } from "../hooks/theme";
import { Wordmark } from "./Logo";
import { SourceDrawer, SourceProvider } from "./SourcePanel";
import { Button, EmptyState, Field, Input, Select, Spinner } from "./ui";

const NAV = [
  { to: "/", label: "Library", end: true },
  { to: "/workspace", label: "Workspace" },
  { to: "/evidence", label: "Evidence table" },
  { to: "/risk-of-bias", label: "Risk of bias" },
  { to: "/effect-sizes", label: "Effect sizes" },
  { to: "/reports", label: "Reports" },
  { to: "/settings", label: "Settings" },
];

export function DraftNote({ className = "" }: { className?: string }) {
  return (
    <p className={`text-[13px] text-muted ${className}`}>
      Outputs are drafts. Check every figure and quotation against the cited source before using it. This is not medical advice.
    </p>
  );
}

function ThemeToggle() {
  const { theme, toggle } = useTheme();
  return (
    <Button small variant="ghost" onClick={toggle} aria-pressed={theme === "dark"} title="Switch between light and dark">
      {theme === "dark" ? "Light mode" : "Dark mode"}
    </Button>
  );
}

function NewProject({ onDone }: { onDone?: () => void }) {
  const { create } = useProjects();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await create(name.trim());
      setName("");
      onDone?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the project");
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} className="space-y-2">
      <Field label="Project name" hint="A project holds one body of evidence, for example a review question.">
        {(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={200} placeholder="e.g. Oxytocin regimens for labour induction" />}
      </Field>
      {error && (
        <p role="alert" className="text-sm text-bad-ink">
          {error}
        </p>
      )}
      <Button type="submit" variant="primary" disabled={busy || !name.trim()}>
        Create project
      </Button>
    </form>
  );
}

export function Layout() {
  const { me, logout } = useAuth();
  const { projects, current, select, loading, error } = useProjects();
  const loc = useLocation();
  const [creating, setCreating] = useState(false);
  const wide = loc.pathname.startsWith("/workspace");
  const needsProject = loc.pathname !== "/settings";

  return (
    <SourceProvider>
      <a href="#main" className="sr-only-skip">
        Skip to content
      </a>
      <div className="flex min-h-screen flex-col md:flex-row">
        <aside className="shrink-0 border-b border-line bg-surface md:sticky md:top-0 md:h-screen md:w-60 md:border-r md:border-b-0">
          <div className="flex h-full flex-col gap-4 p-4">
            <Wordmark />
            <div className="space-y-2">
              <Field label="Project">
                {(id) => (
                  <Select id={id} value={current?.id ?? ""} onChange={(e) => select(e.target.value)} disabled={projects.length === 0}>
                    {projects.length === 0 && <option value="">No projects yet</option>}
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Button small variant="ghost" onClick={() => setCreating((v) => !v)} aria-expanded={creating}>
                {creating ? "Cancel" : "New project"}
              </Button>
              {creating && <NewProject onDone={() => setCreating(false)} />}
            </div>
            <nav aria-label="Main" className="flex flex-wrap gap-1 md:flex-col">
              {NAV.map((n) => (
                <NavLink
                  key={n.to}
                  to={n.to}
                  end={n.end}
                  className={({ isActive }) =>
                    `rounded-md px-3 py-1.5 text-sm font-medium ${isActive ? "bg-accent-soft text-accent-soft-ink" : "text-muted hover:bg-sunken hover:text-ink"}`
                  }
                >
                  {n.label}
                </NavLink>
              ))}
            </nav>
            <div className="mt-auto space-y-2 border-t border-line pt-3">
              <p className="truncate text-[13px] text-muted" title={me?.email}>
                {me?.email}
              </p>
              <div className="flex items-center gap-1">
                <ThemeToggle />
                <Button small variant="ghost" onClick={logout}>
                  Sign out
                </Button>
              </div>
              <DraftNote />
            </div>
          </div>
        </aside>

        <main id="main" className={`min-w-0 flex-1 ${wide ? "p-4 md:p-5" : "mx-auto w-full max-w-[1400px] p-4 md:p-8"}`}>
          {needsProject && loading ? (
            <Spinner label="Loading projects" />
          ) : needsProject && error ? (
            <EmptyState title="Could not load your projects">{error}</EmptyState>
          ) : needsProject && !current ? (
            <div className="mx-auto max-w-lg pt-10">
              <EmptyState title="Create your first project">
                Everything in TrialSight lives inside a project: the papers you add, the questions you ask and the tables built from them. Name one to start.
              </EmptyState>
              <div className="mt-6 rounded-lg border border-line bg-surface p-4">
                <NewProject />
              </div>
            </div>
          ) : (
            <Outlet />
          )}
        </main>
      </div>
      {!wide && <SourceDrawer />}
    </SourceProvider>
  );
}
