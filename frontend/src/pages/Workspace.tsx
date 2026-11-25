import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link } from "react-router";
import { AnswerText } from "../components/AnswerText";
import { DraftNote } from "../components/Layout";
import { SourcePanel, useSource, type SourceRef } from "../components/SourcePanel";
import { Trace } from "../components/Trace";
import { Badge, Button, Card, EmptyState, Notice } from "../components/ui";
import { useAsk } from "../hooks/useAsk";
import { useProject, useProjects } from "../hooks/project";
import { agent, documents as docsApi } from "../lib/api";
import type { TurnState } from "../lib/askState";
import { pageLabel } from "../lib/citations";
import type { Citation, ConversationRec, LiteratureCandidate, Verification } from "../lib/types";

const EXAMPLES = [
  "What was the primary outcome and how was it defined?",
  "How many participants were randomised to each arm?",
  "What adverse events were reported, by arm?",
];

export function toSource(c: Citation): SourceRef {
  return {
    documentId: c.document_id,
    title: c.document_title,
    label: c.label,
    pageStart: c.page_start,
    pageEnd: c.page_end,
    section: c.section,
    quote: c.quote,
    paginated: c.paginated,
  };
}

export function Workspace() {
  const project = useProject();
  const { reload } = useProjects();
  const { source, open, close } = useSource();
  const { turns, running, conversationId, ask, cancel, load, reset } = useAsk(project.id);
  const [question, setQuestion] = useState("");
  const [allowImports, setAllowImports] = useState(false);
  const [history, setHistory] = useState<ConversationRec[]>([]);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    close();
    agent.conversations(project.id).then(setHistory).catch(() => setHistory([]));
  }, [project.id, close, turns.length === 0]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [turns.length, turns[turns.length - 1]?.answer.length]);

  const noDocs = project.document_count === 0;

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    const q = question.trim();
    if (q.length < 3 || running) return;
    setQuestion("");
    void ask(q, allowImports).then(() => void reload());
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey || !e.shiftKey)) {
      e.preventDefault();
      submit();
    }
  };

  return (
    <div className="grid h-[calc(100vh-2.5rem)] min-h-[560px] gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(360px,0.8fr)]">
      <section className="flex min-h-0 flex-col" aria-label="Conversation">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-2xl">Workspace</h1>
            <p className="text-sm text-muted">Ask about the papers in {project.name}. Each statement links to the page it came from.</p>
          </div>
          <div className="flex items-center gap-2">
            {history.length > 0 && (
              <label className="text-[13px] text-muted">
                <span className="sr-only">Earlier conversations</span>
                <select
                  className="max-w-64 rounded-md border border-line-strong bg-surface px-2 py-1 text-sm text-ink"
                  value={conversationId ?? ""}
                  onChange={(e) => (e.target.value ? void load(e.target.value) : reset())}
                  disabled={running}
                >
                  <option value="">New conversation</option>
                  {history.map((h) => (
                    <option key={h.id} value={h.id}>
                      {h.title} ({h.turns})
                    </option>
                  ))}
                </select>
              </label>
            )}
            {turns.length > 0 && (
              <Button small onClick={reset} disabled={running}>
                New conversation
              </Button>
            )}
          </div>
        </div>

        <div className="min-h-0 flex-1 space-y-6 overflow-y-auto pr-1" role="log" aria-label="Conversation messages">
          {turns.length === 0 &&
            (noDocs ? (
              <EmptyState
                title="Add a paper first"
                action={
                  <Link to="/" className="rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-ink hover:bg-accent-hover">
                    Go to the Library
                  </Link>
                }
              >
                This project has no documents. Upload a PDF or import a paper, wait until its status is Ready, then come back and ask a question.
              </EmptyState>
            ) : (
              <div className="rounded-lg border border-line bg-surface p-5">
                <h2 className="text-lg">Ask a question about your evidence</h2>
                <p className="mt-1 text-sm text-muted">
                  Answers are written only from the papers in this project and cite the passages used. If the papers do not say, the answer says so.
                </p>
                <ul className="mt-3 flex flex-wrap gap-2">
                  {EXAMPLES.map((ex) => (
                    <li key={ex}>
                      <button type="button" onClick={() => setQuestion(ex)} className="rounded-full border border-line-strong px-3 py-1 text-sm hover:bg-sunken">
                        {ex}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          {turns.map((t) => (
            <TurnView key={t.key} turn={t} onOpen={(c) => open(toSource(c))} onImported={() => void reload()} />
          ))}
          <div ref={endRef} />
        </div>

        <form onSubmit={submit} className="mt-3 space-y-2 border-t border-line pt-3">
          <label htmlFor="question" className="sr-only">
            Your question
          </label>
          <div className="flex items-end gap-2">
            <textarea
              id="question"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={onKey}
              rows={2}
              maxLength={2000}
              placeholder={noDocs ? "Add documents to the project first" : "Ask a question. Enter to send, Shift+Enter for a new line."}
              className="min-h-[3.25rem] flex-1 resize-y rounded-md border border-line-strong bg-surface px-3 py-2 text-sm placeholder:text-muted"
            />
            <VoiceButton disabled={running} onText={(t) => setQuestion((q) => (q ? `${q} ${t}` : t))} />
            {running ? (
              <Button type="button" variant="danger" onClick={() => void cancel()}>
                Stop
              </Button>
            ) : (
              <Button type="submit" variant="primary" disabled={question.trim().length < 3 || noDocs}>
                Ask
              </Button>
            )}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="flex items-center gap-2 text-[13px] text-muted">
              <input type="checkbox" checked={allowImports} onChange={(e) => setAllowImports(e.target.checked)} className="h-4 w-4 accent-[var(--c-accent)]" />
              Allow the assistant to import a ClinicalTrials.gov record it looks up
            </label>
            <DraftNote />
          </div>
        </form>
      </section>

      <aside className="min-h-[360px] overflow-hidden rounded-lg border border-line bg-surface lg:min-h-0" aria-label="Source viewer">
        {source ? (
          <SourcePanel source={source} onClose={close} />
        ) : (
          <div className="grid h-full place-items-center p-6 text-center">
            <div className="max-w-xs">
              <h2 className="text-lg">Source viewer</h2>
              <p className="mt-1 text-sm text-muted">Select a numbered citation in an answer to see the cited page here, with the supporting passage marked.</p>
            </div>
          </div>
        )}
      </aside>
    </div>
  );
}

// ---------------------------------------------------------------------------- one turn
function TurnView({ turn, onOpen, onImported }: { turn: TurnState; onOpen: (c: Citation) => void; onImported: () => void }) {
  const running = turn.status === "running";
  return (
    <article className="space-y-3" aria-label={`Question: ${turn.question}`}>
      <div className="ml-auto max-w-[85%] rounded-lg bg-accent-soft px-4 py-2.5 text-accent-soft-ink">
        <p className="whitespace-pre-wrap text-[15px]">{turn.question}</p>
      </div>
      <Card className="space-y-3 p-4">
        <Trace turn={turn} />
        {turn.notices.length > 0 && running && (
          <Notice tone="warn" role="status">
            {turn.notices[turn.notices.length - 1]}
          </Notice>
        )}
        {turn.answer ? (
          <AnswerText text={turn.answer} citations={turn.citations} streaming={running} onOpen={onOpen} />
        ) : running ? (
          <p className="text-sm text-muted" role="status">
            Searching the papers. The answer appears here as it is written.
          </p>
        ) : null}
        {turn.status === "cancelled" && <Notice>Stopped before the answer was finished.</Notice>}
        {(turn.status === "error" || turn.status === "failed" || turn.error) && turn.status !== "cancelled" && (
          <Notice tone="bad" role="alert">
            <strong>The answer could not be completed.</strong> {turn.error ?? "The model provider did not return a result."} You can ask again; provider rate limits on free tiers usually clear within a minute or two.
          </Notice>
        )}
        {turn.verification && <VerificationBox v={turn.verification} />}
        {turn.citations.length > 0 && <CitationList citations={turn.citations} onOpen={onOpen} />}
        {turn.candidates.length > 0 && <Candidates items={turn.candidates} onImported={onImported} />}
      </Card>
    </article>
  );
}

function VerificationBox({ v }: { v: Verification }) {
  if (v.status === "no_claims") return null;
  if (v.status === "unavailable")
    return <Notice tone="warn">Automatic claim checking was unavailable for this answer{v.error ? ` (${v.error})` : ""}. Check the citations yourself.</Notice>;
  const bad = v.unsupported > 0;
  return (
    <details className="rounded-md border border-line text-sm">
      <summary className="flex cursor-pointer flex-wrap items-center gap-2 px-3 py-2">
        <span className="font-medium">Claim check</span>
        <Badge tone={bad ? "bad" : v.partial > 0 ? "warn" : "good"}>
          {v.supported} of {v.total_claims} supported
        </Badge>
        {v.partial > 0 && <Badge tone="warn">{v.partial} partly</Badge>}
        {v.unsupported > 0 && <Badge tone="bad">{v.unsupported} not supported</Badge>}
        {v.uncited_sentences > 0 && <Badge tone="warn">{v.uncited_sentences} uncited sentence{v.uncited_sentences === 1 ? "" : "s"}</Badge>}
        {v.corrected && <Badge tone="accent">Revised after checking</Badge>}
      </summary>
      <ul className="space-y-2 border-t border-line px-3 py-2">
        {v.claims.map((c, i) => (
          <li key={i} className="flex gap-2">
            <Badge tone={c.verdict === "supported" ? "good" : c.verdict === "partial" ? "warn" : c.verdict === "unsupported" ? "bad" : "neutral"}>
              {c.verdict === "partial" ? "partly" : c.verdict}
            </Badge>
            <span>
              {c.text}
              {c.reason && <span className="block text-[13px] text-muted">{c.reason}</span>}
            </span>
          </li>
        ))}
        <li className="text-[13px] text-muted">The check is another model reading the cited passage. It can be wrong; it does not replace reading the source.</li>
      </ul>
    </details>
  );
}

function CitationList({ citations, onOpen }: { citations: Citation[]; onOpen: (c: Citation) => void }) {
  return (
    <div>
      <h3 className="mb-1 text-sm">Sources</h3>
      <ol className="space-y-1.5">
        {citations.map((c) => (
          <li key={c.chunk_id}>
            <button type="button" onClick={() => onOpen(c)} className="flex w-full gap-2 rounded-md px-2 py-1.5 text-left text-[13px] hover:bg-sunken">
              <span className="mt-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded bg-accent-soft px-1 text-[11px] font-semibold text-accent-soft-ink">{c.n}</span>
              <span className="min-w-0">
                <span className="block font-medium">
                  {c.document_title ?? "Untitled"} {c.page_start != null && <span className="font-normal text-muted">({pageLabel(c)}{c.section ? `, ${c.section}` : ""})</span>}
                </span>
                {c.quote && <span className="line-clamp-2 text-muted">{c.quote}</span>}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}

function Candidates({ items, onImported }: { items: LiteratureCandidate[]; onImported: () => void }) {
  const project = useProject();
  const [state, setState] = useState<Record<string, "busy" | "added" | string>>({});
  const doImport = async (c: LiteratureCandidate) => {
    const key = c.pmcid ?? c.pmid ?? c.title;
    setState((s) => ({ ...s, [key]: "busy" }));
    try {
      const r = await docsApi.importPubmed(project.id, { pmid: c.pmid, pmcid: c.pmcid });
      setState((s) => ({ ...s, [key]: r.duplicate ? "Already in the project" : "added" }));
      onImported();
    } catch (e) {
      setState((s) => ({ ...s, [key]: e instanceof Error ? e.message : "Import failed" }));
    }
  };
  return (
    <div className="rounded-md border border-line p-3">
      <h3 className="text-sm">Papers the assistant found outside this project</h3>
      <p className="mb-2 text-[13px] text-muted">These are not evidence yet and are not cited above. Import one to make it searchable, then ask again.</p>
      <ul className="divide-y divide-line">
        {items.map((c) => {
          const key = c.pmcid ?? c.pmid ?? c.title;
          const st = state[key];
          return (
            <li key={key} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <div className="min-w-0 flex-1 text-sm">
                <p className="font-medium">{c.title}</p>
                <p className="text-[13px] text-muted">
                  {[c.authors[0] ? `${c.authors[0]}${c.authors.length > 1 ? " et al." : ""}` : null, c.year, c.journal].filter(Boolean).join(" · ")}{" "}
                  {c.open_access ? <Badge tone="good">Open access</Badge> : <Badge tone="warn">Abstract only</Badge>}
                </p>
              </div>
              {st === "added" ? (
                <Badge tone="good">Added to Library</Badge>
              ) : (
                <Button small disabled={st === "busy" || (!c.pmid && !c.pmcid)} onClick={() => void doImport(c)}>
                  {st === "busy" ? "Importing" : "Import"}
                </Button>
              )}
              {st && st !== "busy" && st !== "added" && <p role="alert" className="w-full text-[13px] text-bad-ink">{st}</p>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------------------- voice
function VoiceButton({ onText, disabled }: { onText: (t: string) => void; disabled: boolean }) {
  const [state, setState] = useState<"idle" | "recording" | "sending">("idle");
  const [error, setError] = useState<string | null>(null);
  const rec = useRef<MediaRecorder | null>(null);
  const supported = typeof navigator !== "undefined" && !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== "undefined";

  useEffect(
    () => () => {
      if (rec.current && rec.current.state !== "inactive") rec.current.stop();
    },
    [],
  );
  if (!supported) return null;

  const start = async () => {
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((m) => MediaRecorder.isTypeSupported(m));
      const r = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      const chunks: Blob[] = [];
      r.ondataavailable = (e) => e.data.size > 0 && chunks.push(e.data);
      r.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const type = r.mimeType || "audio/webm";
        const ext = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
        setState("sending");
        try {
          const out = await agent.transcribe(new Blob(chunks, { type }), `question.${ext}`);
          if (out.text.trim()) onText(out.text.trim());
          else setError("No speech was recognised.");
        } catch (e) {
          setError(e instanceof Error ? e.message : "Transcription failed");
        } finally {
          setState("idle");
        }
      };
      rec.current = r;
      r.start();
      setState("recording");
    } catch {
      setError("Microphone access was blocked or is unavailable.");
      setState("idle");
    }
  };
  const stop = () => rec.current?.stop();

  return (
    <div className="relative">
      <Button
        type="button"
        onClick={state === "recording" ? stop : () => void start()}
        disabled={disabled || state === "sending"}
        aria-pressed={state === "recording"}
        title="Dictate the question"
      >
        {state === "recording" ? "Stop recording" : state === "sending" ? "Transcribing" : "Dictate"}
      </Button>
      {error && (
        <p role="alert" className="absolute right-0 bottom-full mb-1 w-56 rounded bg-bad-bg px-2 py-1 text-[12px] text-bad-ink">
          {error}
        </p>
      )}
    </div>
  );
}
