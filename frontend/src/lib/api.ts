import { SseParser } from "./sse";
import type {
  AskEvent,
  Cell,
  Citation,
  CellEditRec,
  ApiKeyCreated,
  ApiKeyRec,
  ConnectedApp,
  ConsentInfo,
  ConversationRec,
  DocumentPage,
  DocumentRec,
  EvidenceTable,
  ForestData,
  ImportResponse,
  IngestJob,
  Judgement,
  Me,
  Measure,
  Project,
  PubmedResult,
  ReportRec,
  RobAssessment,
  RobView,
  TurnRec,
  WorkJob,
} from "./types";

const BASE: string = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/+$/, "") || "/api";
const TOKEN_KEY = "ts-token";

export const UNAUTHORIZED_EVENT = "ts-unauthorized";

export function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}
export function setToken(token: string | null): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable: the session lasts until reload */
  }
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public retryAfter?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function toError(res: Response): Promise<ApiError> {
  let code = "http_error";
  let message = `Request failed (${res.status})`;
  try {
    const body = (await res.json()) as { error?: { code?: string; message?: string }; detail?: unknown };
    if (body.error) {
      code = body.error.code ?? code;
      message = body.error.message ?? message;
    } else if (typeof body.detail === "string") message = body.detail;
  } catch {
    /* not JSON */
  }
  const ra = Number(res.headers.get("Retry-After"));
  return new ApiError(res.status, code, message, Number.isFinite(ra) && ra > 0 ? ra : undefined);
}

function authHeaders(extra?: HeadersInit): Headers {
  const h = new Headers(extra);
  const t = getToken();
  if (t) h.set("Authorization", `Bearer ${t}`);
  return h;
}

async function raw(path: string, init: RequestInit = {}): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, { ...init, headers: authHeaders(init.headers) });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw new ApiError(0, "network", "Cannot reach the server. Check that the API is running and try again.");
  }
  if (res.status === 401 && getToken()) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  if (!res.ok) throw await toError(res);
  return res;
}

async function json<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await raw(path, init);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function body(method: string, data: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) };
}

const enc = encodeURIComponent;

// ---- auth
export const auth = {
  signup: (email: string, password: string) => json<{ access_token: string }>("/auth/signup", body("POST", { email, password })),
  login: (email: string, password: string) => json<{ access_token: string }>("/auth/login", body("POST", { email, password })),
  me: () => json<Me>("/auth/me"),
};

// ---- Claude integration (MCP)
/** The MCP endpoint as clients outside the browser reach it. In development BASE is the relative proxy path. */
export function mcpUrl(): string {
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  return new URL(`${BASE}/mcp`, origin || "http://localhost").toString();
}
export const claude = {
  apiKeys: () => json<ApiKeyRec[]>("/api-keys"),
  createApiKey: (name: string) => json<ApiKeyCreated>("/api-keys", body("POST", { name })),
  revokeApiKey: (id: string) => json<void>(`/api-keys/${enc(id)}`, { method: "DELETE" }),
  connectedApps: () => json<ConnectedApp[]>("/connected-apps"),
  disconnectApp: (clientId: string) => json<void>(`/connected-apps/${enc(clientId)}`, { method: "DELETE" }),
  consentInfo: (req: string) => json<ConsentInfo>(`/oauth/consent/info?req=${enc(req)}`),
  consentDecide: (req: string, decision: "allow" | "deny") => json<{ redirect_url: string }>("/oauth/consent/decision", body("POST", { req, decision })),
};

// ---- projects
export const projects = {
  list: () => json<Project[]>("/projects"),
  create: (name: string, description = "") => json<Project>("/projects", body("POST", { name, description })),
  update: (id: string, name: string, description: string) => json<Project>(`/projects/${id}`, body("PATCH", { name, description })),
  remove: (id: string) => json<void>(`/projects/${id}`, { method: "DELETE" }),
};

// ---- documents
export const documents = {
  list: (projectId: string) => json<DocumentRec[]>(`/projects/${projectId}/documents`),
  get: (id: string) => json<DocumentRec>(`/documents/${id}`),
  remove: (id: string) => json<void>(`/documents/${id}`, { method: "DELETE" }),
  upload: (projectId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return json<ImportResponse>(`/projects/${projectId}/documents/upload`, { method: "POST", body: form });
  },
  importCtgov: (projectId: string, nctId: string) =>
    json<ImportResponse>(`/projects/${projectId}/documents/import/ctgov`, body("POST", { nct_id: nctId.trim() })),
  importPubmed: (projectId: string, ids: { pmid?: string | null; pmcid?: string | null }) =>
    json<ImportResponse>(`/projects/${projectId}/documents/import/pubmed`, body("POST", { pmid: ids.pmid ?? null, pmcid: ids.pmcid ?? null })),
  searchPubmed: (query: string, openAccessOnly: boolean) =>
    json<PubmedResult[]>("/pubmed/search", body("POST", { query, open_access_only: openAccessOnly, page_size: 10 })),
  pages: (id: string) => json<DocumentPage[]>(`/documents/${id}/pages`),
  job: (jobId: string) => json<IngestJob>(`/jobs/${jobId}`),
  jobs: (projectId: string) => json<IngestJob[]>(`/projects/${projectId}/jobs`),
};

/** Fetch a protected binary (page image, export) as a Blob. */
export async function fetchBlob(path: string, signal?: AbortSignal): Promise<{ blob: Blob; headers: Headers }> {
  const res = await raw(path, { signal });
  return { blob: await res.blob(), headers: res.headers };
}

export function pageImagePath(documentId: string, page: number, highlight?: string, width = 900): string {
  const q = new URLSearchParams({ width: String(width) });
  if (highlight) q.set("highlight", highlight.slice(0, 600));
  return `/documents/${documentId}/pages/${page}/image?${q.toString()}`;
}
export const pdfPath = (documentId: string) => `/documents/${documentId}/pdf`;

/** Download a protected file by fetching it with the auth header and saving the blob. */
export async function download(path: string, fallbackName: string): Promise<void> {
  const res = await raw(path);
  const blob = await res.blob();
  const cd = res.headers.get("Content-Disposition") ?? "";
  const name = /filename="?([^";]+)"?/.exec(cd)?.[1] ?? fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

// ---- agent
export const agent = {
  cancel: (turnId: string) => json<{ cancelled: boolean }>(`/turns/${turnId}/cancel`, { method: "POST" }),
  conversations: (projectId: string) => json<ConversationRec[]>(`/projects/${projectId}/conversations`),
  turns: (conversationId: string) => json<TurnRec[]>(`/conversations/${conversationId}/turns`),
  transcribe: (audio: Blob, filename: string) => {
    const form = new FormData();
    form.append("file", audio, filename);
    return json<{ text: string; model: string | null }>("/transcribe", { method: "POST", body: form });
  },
};

function toAskEvent(event: string, data: Record<string, unknown>): AskEvent | null {
  switch (event) {
    case "plan":
      return { type: "plan", text: String(data.text ?? ""), source: data.source as string | undefined };
    case "tool_call":
      return data as unknown as AskEvent;
    case "tool_result":
      return data as unknown as AskEvent;
    case "answer_delta":
      return { type: "answer_delta", delta: String(data.delta ?? "") };
    case "answer_reset":
      return { type: "answer_reset", reason: String(data.reason ?? "") };
    case "citations":
      return { type: "citations", citations: (data.citations as Citation[] | undefined) ?? [] };
    case "verification":
      return { type: "verification", verification: data as never };
    case "notice":
      return { type: "notice", message: String(data.message ?? ""), turn_id: data.turn_id as string | undefined, conversation_id: data.conversation_id as string | undefined };
    case "error":
      return { type: "error", code: data.code as string | undefined, message: String(data.message ?? "Unknown error") };
    case "done":
      return { type: "done", done: data as never };
    default:
      return null;
  }
}

/** Convert a raw SSE frame into a typed event. tool_call / tool_result carry their own `type` here. */
export function frameToEvent(event: string, dataText: string): AskEvent | null {
  let data: Record<string, unknown>;
  try {
    data = JSON.parse(dataText) as Record<string, unknown>;
  } catch {
    return null;
  }
  const ev = toAskEvent(event, data);
  if (ev && (event === "tool_call" || event === "tool_result")) return { ...ev, type: event } as AskEvent;
  return ev;
}

export interface AskOptions {
  question: string;
  conversationId?: string | null;
  allowImports?: boolean;
}

/** POST /projects/{id}/ask and stream the answer. Resolves when the stream ends; rejects on HTTP errors. */
export async function streamAsk(projectId: string, opts: AskOptions, onEvent: (e: AskEvent) => void, signal: AbortSignal): Promise<void> {
  const res = await raw(`/projects/${projectId}/ask`, {
    ...body("POST", { question: opts.question, conversation_id: opts.conversationId ?? null, allow_imports: opts.allowImports ?? false }),
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    signal,
  });
  if (!res.body) throw new ApiError(res.status, "no_stream", "The server did not return a stream.");
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    for (const f of parser.push(decoder.decode(value, { stream: true }))) {
      const ev = frameToEvent(f.event, f.data);
      if (ev) onEvent(ev);
    }
  }
}

// ---- work products
export const work = {
  job: (id: string) => json<WorkJob>(`/work-jobs/${id}`),
  startEvidence: (projectId: string, documentIds?: string[]) =>
    json<WorkJob>(`/projects/${projectId}/evidence-table`, body("POST", { document_ids: documentIds ?? null })),
  evidence: (projectId: string) => json<EvidenceTable>(`/projects/${projectId}/evidence-table`),
  patchCell: (projectId: string, rowId: string, field: string, patch: { value?: unknown; status?: Cell["status"]; note?: string }) =>
    json<Cell>(`/projects/${projectId}/evidence-table/rows/${rowId}/cells/${field}`, body("PATCH", patch)),
  history: (projectId: string, rowId: string, field?: string) =>
    json<CellEditRec[]>(`/projects/${projectId}/evidence-table/rows/${rowId}/history${field ? `?field=${enc(field)}` : ""}`),
  exportPath: (projectId: string, format: "csv" | "xlsx", includeRob: boolean) =>
    `/projects/${projectId}/evidence-table/export?format=${format}&include_rob=${includeRob}`,
  startRob: (projectId: string, documentIds?: string[]) =>
    json<WorkJob>(`/projects/${projectId}/risk-of-bias`, body("POST", { document_ids: documentIds ?? null })),
  rob: (projectId: string) => json<RobView>(`/projects/${projectId}/risk-of-bias`),
  patchDomain: (projectId: string, assessmentId: string, domain: string, patch: { judgement?: Judgement; rationale?: string }) =>
    json<RobAssessment>(`/projects/${projectId}/risk-of-bias/${assessmentId}/domains/${domain}`, body("PATCH", patch)),
  patchOverall: (projectId: string, assessmentId: string, judgement: "low" | "some_concerns" | "high") =>
    json<RobAssessment>(`/projects/${projectId}/risk-of-bias/${assessmentId}/overall`, body("PATCH", { judgement })),
  forest: (projectId: string, measure: Measure, pool: boolean) => json<ForestData>(`/projects/${projectId}/forest?measure=${measure}&pool=${pool}`),
  createReport: (projectId: string, input: { title?: string; question?: string }) =>
    json<ReportRec>(`/projects/${projectId}/report`, body("POST", input)),
  reports: (projectId: string) => json<ReportRec[]>(`/projects/${projectId}/reports`),
  reportPath: (id: string, format: "md" | "docx" | "pdf") => `/reports/${id}?format=${format}`,
};
