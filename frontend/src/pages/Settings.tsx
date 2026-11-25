import { useEffect, useState } from "react";
import { Button, Card, Field, Input, Notice, PageHeader } from "../components/ui";
import { useAuth } from "../hooks/auth";
import { useProjects } from "../hooks/project";
import { useTheme } from "../hooks/theme";

function bytes(n: number): string {
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}

export function Settings() {
  const { me, logout } = useAuth();
  const { current, rename, remove } = useProjects();
  const { theme, toggle } = useTheme();
  const [name, setName] = useState(current?.name ?? "");
  const [desc, setDesc] = useState(current?.description ?? "");
  useEffect(() => {
    setName(current?.name ?? "");
    setDesc(current?.description ?? "");
  }, [current?.id, current?.name, current?.description]);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const used = me?.storage.used_bytes ?? 0;
  const quota = me?.storage.quota_bytes ?? 1;
  const pct = Math.min(100, Math.round((used / quota) * 100));

  const save = async () => {
    if (!current) return;
    try {
      await rename(current.id, name.trim(), desc);
      setMsg({ ok: true, text: "Project saved." });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not save" });
    }
  };
  const del = async () => {
    if (!current) return;
    if (!window.confirm(`Delete the project "${current.name}" with all its documents, tables and reports? This cannot be undone.`)) return;
    try {
      await remove(current.id);
      setMsg({ ok: true, text: "Project deleted." });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not delete" });
    }
  };

  return (
    <>
      <PageHeader title="Settings" />
      <div className="grid max-w-3xl gap-5">
        <Card className="space-y-3 p-5">
          <h2 className="text-lg">Account</h2>
          <p className="text-sm">
            Signed in as <strong>{me?.email}</strong>
          </p>
          <div>
            <p className="mb-1 text-sm">
              Storage: {bytes(used)} of {bytes(quota)} used. Largest PDF: {bytes(me?.storage.max_file_bytes ?? 0)}.
            </p>
            <div role="progressbar" aria-label="Storage used" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} className="h-1.5 w-full max-w-sm overflow-hidden rounded-full bg-sunken">
              <div className="h-full bg-accent" style={{ width: `${pct}%` }} />
            </div>
          </div>
          <div className="flex gap-2">
            <Button onClick={toggle}>{theme === "dark" ? "Use light mode" : "Use dark mode"}</Button>
            <Button onClick={logout}>Sign out</Button>
          </div>
        </Card>

        {current && (
          <Card className="space-y-3 p-5">
            <h2 className="text-lg">Current project</h2>
            <Field label="Name">{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={200} />}</Field>
            <Field label="Description">
              {(id) => <textarea id={id} rows={3} value={desc} maxLength={2000} onChange={(e) => setDesc(e.target.value)} className="w-full rounded-md border border-line-strong bg-surface px-3 py-2 text-sm" />}
            </Field>
            {msg && <Notice tone={msg.ok ? "good" : "bad"} role={msg.ok ? "status" : "alert"}>{msg.text}</Notice>}
            <div className="flex gap-2">
              <Button variant="primary" onClick={() => void save()} disabled={!name.trim()}>
                Save project
              </Button>
              <Button variant="danger" onClick={() => void del()}>
                Delete project
              </Button>
            </div>
          </Card>
        )}

        <Card className="p-5">
          <h2 className="text-lg">Connected apps and API keys</h2>
          <p className="mt-1 text-sm text-muted">Not available yet. This section arrives with the Claude connector.</p>
        </Card>
      </div>
    </>
  );
}
