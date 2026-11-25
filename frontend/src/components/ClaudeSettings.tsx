import { useCallback, useEffect, useState, type FormEvent } from "react";
import { claude, mcpUrl } from "../lib/api";
import type { ApiKeyCreated, ApiKeyRec, ConnectedApp } from "../lib/types";
import { CopyButton } from "./CopyButton";
import { Button, Card, Field, Input, Notice, Spinner } from "./ui";

function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "never";
}

function useList<T>(load: () => Promise<T[]>) {
  const [items, setItems] = useState<T[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(async () => {
    try {
      setItems(await load());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load");
    }
    // `load` is a stable module-level function
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    void reload();
  }, [reload]);
  return { items, error, reload, setError };
}

function Code({ children }: { children: string }) {
  return <code className="break-all rounded bg-sunken px-1.5 py-0.5 font-mono text-[13px]">{children}</code>;
}

/** How to point Claude at this server. The URL comes from the API base the app itself uses. */
export function ConnectToClaude() {
  const url = mcpUrl();
  const cmd = `claude mcp add --transport http trialsight ${url} --header "Authorization: Bearer YOUR_KEY"`;
  const local = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/.test(url);
  return (
    <Card className="space-y-4 p-5">
      <div>
        <h2 className="text-lg">Connect to Claude</h2>
        <p className="mt-1 text-sm text-muted">
          Claude can search your projects, read the evidence table and risk of bias, and ask TrialSight questions, always limited to your own account.
        </p>
      </div>
      <div className="space-y-1">
        <p className="text-sm font-medium">MCP server URL</p>
        <div className="flex flex-wrap items-center gap-2">
          <Code>{url}</Code>
          <CopyButton text={url} label="Copy URL" />
        </div>
      </div>
      <ol className="list-decimal space-y-2 pl-5 text-sm">
        <li>
          <strong>Claude on the web or desktop:</strong> open Settings, then Connectors, choose Add custom connector, paste the URL above and
          connect. Claude will open a TrialSight page asking you to approve access. Leave the OAuth client fields empty.
        </li>
        <li>
          <strong>Claude Code and other MCP clients:</strong> create an API key below, then run:
          <div className="mt-1.5 flex flex-wrap items-start gap-2">
            <pre className="min-w-0 flex-1 overflow-x-auto whitespace-pre-wrap break-all rounded bg-sunken px-2.5 py-2 font-mono text-[13px]">{cmd}</pre>
            <CopyButton text={cmd} label="Copy command" />
          </div>
        </li>
      </ol>
      {local && (
        <Notice tone="warn">
          This address only works on this computer. Claude on the web needs the public HTTPS address of a deployed TrialSight server.
        </Notice>
      )}
      <p className="text-[13px] text-muted">
        Tools are read-only apart from <em>ask</em>, which stores a conversation like the Workspace does and uses model quota. Claude's answers
        built on these tools are drafts: check them against the cited pages.
      </p>
    </Card>
  );
}

export function ApiKeys() {
  const { items, error, reload, setError } = useList<ApiKeyRec>(claude.apiKeys);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);

  const create = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      setCreated(await claude.createApiKey(name.trim()));
      setName("");
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the key");
    } finally {
      setBusy(false);
    }
  };
  const revoke = async (k: ApiKeyRec) => {
    if (!window.confirm(`Revoke the key "${k.name}"? Anything using it stops working immediately.`)) return;
    try {
      await claude.revokeApiKey(k.id);
      if (created?.id === k.id) setCreated(null);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not revoke the key");
    }
  };

  return (
    <Card className="space-y-4 p-5">
      <div>
        <h2 className="text-lg">API keys</h2>
        <p className="mt-1 text-sm text-muted">For clients that cannot sign in through the browser. A key gives full access to your projects; keep it private.</p>
      </div>
      <form onSubmit={create} className="flex flex-wrap items-end gap-2" aria-label="Create an API key">
        <div className="min-w-56 flex-1">
          <Field label="Key name">{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={100} placeholder="e.g. Claude Code on my laptop" />}</Field>
        </div>
        <Button type="submit" variant="primary" disabled={busy || !name.trim()}>
          Create key
        </Button>
      </form>
      {created && (
        <div role="status" className="space-y-2 rounded-md border border-line-strong bg-sunken p-3">
          <p className="text-sm font-medium">Copy this key now. It is shown only once.</p>
          <div className="flex flex-wrap items-center gap-2">
            <code className="break-all rounded border border-line bg-surface px-2 py-1 font-mono text-[13px]">{created.key}</code>
            <CopyButton text={created.key} label="Copy key" />
            <Button small variant="ghost" onClick={() => setCreated(null)}>
              Done
            </Button>
          </div>
        </div>
      )}
      {error && (
        <Notice tone="bad" role="alert">
          {error}
        </Notice>
      )}
      {items === null && !error ? (
        <Spinner label="Loading keys" />
      ) : items && items.length === 0 ? (
        <p className="text-sm text-muted">No API keys yet.</p>
      ) : (
        <ul className="divide-y divide-line rounded-md border border-line">
          {items?.map((k) => (
            <li key={k.id} className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">{k.name}</p>
                <p className="text-[13px] text-muted">
                  <span className="font-mono">{k.prefix}...</span> · created {when(k.created_at)} · last used {when(k.last_used_at)}
                </p>
              </div>
              <Button small variant="danger" onClick={() => void revoke(k)} aria-label={`Revoke key ${k.name}`}>
                Revoke
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function ConnectedApps() {
  const { items, error, reload, setError } = useList<ConnectedApp>(claude.connectedApps);
  const disconnect = async (a: ConnectedApp) => {
    if (!window.confirm(`Disconnect ${a.client_name}? It loses access to your projects immediately.`)) return;
    try {
      await claude.disconnectApp(a.client_id);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not disconnect the app");
    }
  };
  return (
    <Card className="space-y-4 p-5">
      <div>
        <h2 className="text-lg">Connected apps</h2>
        <p className="mt-1 text-sm text-muted">Apps you approved to use your account, for example Claude. Names are chosen by the app and are not verified.</p>
      </div>
      {error && (
        <Notice tone="bad" role="alert">
          {error}
        </Notice>
      )}
      {items === null && !error ? (
        <Spinner label="Loading apps" />
      ) : items && items.length === 0 ? (
        <p className="text-sm text-muted">No apps connected.</p>
      ) : (
        <ul className="divide-y divide-line rounded-md border border-line">
          {items?.map((a) => (
            <li key={a.client_id} className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">{a.client_name}</p>
                <p className="text-[13px] text-muted">
                  connected {when(a.created_at)} · last used {when(a.last_used_at)}
                </p>
              </div>
              <Button small variant="danger" onClick={() => void disconnect(a)} aria-label={`Disconnect ${a.client_name}`}>
                Disconnect
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
