// Shapes of the TrialSight API (see backend/app/schemas/api.py and backend/app/api/routes/*).

export type SourceType = "pdf" | "ctgov" | "pubmed";
export type DocStatus = "queued" | "processing" | "ready" | "failed";
export type JobStatus = "queued" | "parsing" | "embedding" | "ready" | "failed";

export interface StorageUsage {
  used_bytes: number;
  quota_bytes: number;
  max_file_bytes: number;
}
export interface Me {
  id: string;
  email: string;
  created_at: string;
  storage: StorageUsage;
}
export interface Project {
  id: string;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
  document_count: number;
}
export interface DocumentRec {
  id: string;
  project_id: string;
  source_type: SourceType;
  status: DocStatus;
  error: string | null;
  title: string | null;
  authors: string[];
  year: number | null;
  journal: string | null;
  doi: string | null;
  pmid: string | null;
  pmcid: string | null;
  nct_ids: string[];
  page_count: number;
  paginated: boolean;
  abstract_only: boolean;
  byte_size: number;
  file_name: string | null;
  source_url: string | null;
  created_at: string;
}
export interface IngestJob {
  id: string;
  document_id: string;
  kind: SourceType;
  status: JobStatus;
  progress: number;
  message: string | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}
export interface ImportResponse {
  document: DocumentRec;
  job: IngestJob | null;
  duplicate: boolean;
}
export interface PubmedResult {
  pmid: string | null;
  pmcid: string | null;
  title: string;
  authors: string[];
  year: number | null;
  journal: string | null;
  doi: string | null;
  abstract: string;
  is_open_access: boolean;
  license: string | null;
  has_pdf_link: boolean;
}
export interface DocumentPage {
  page_number: number;
  text: string;
  label: string | null;
}

// ---- agent
export interface Citation {
  n: number;
  chunk_id: number;
  document_id: string;
  document_title: string | null;
  source_type?: SourceType;
  page_start: number | null;
  page_end: number | null;
  paginated?: boolean;
  section: string | null;
  chunk_type?: string;
  label: string;
  quote: string;
}
export interface ClaimCheck {
  text: string;
  chunk_ids: number[];
  verdict: string;
  reason: string;
}
export interface Verification {
  round: number;
  status: string;
  total_claims: number;
  supported: number;
  partial: number;
  unsupported: number;
  unchecked: number;
  uncited_sentences: number;
  unsupported_fraction: number | null;
  claims: ClaimCheck[];
  corrected: boolean;
  error?: string;
}
export interface Usage {
  tokens?: number;
  steps?: number;
  tool_calls?: number;
  latency_ms?: number;
  model?: string | null;
  [k: string]: unknown;
}
export interface LiteratureCandidate {
  pmid: string | null;
  pmcid: string | null;
  title: string;
  authors: string[];
  year: number | null;
  journal: string | null;
  doi: string | null;
  open_access: boolean;
}
export interface DoneEvent {
  turn_id: string;
  conversation_id: string;
  status: string;
  usage: Usage;
  literature_candidates?: LiteratureCandidate[];
}

export type AskEvent =
  | { type: "plan"; text: string; source?: string }
  | { type: "tool_call"; id: string; step: number; name: string; arguments: unknown; model?: string | null }
  | { type: "tool_result"; id: string; step: number; ok: boolean; ms: number; name: string; summary?: string }
  | { type: "answer_delta"; delta: string }
  | { type: "answer_reset"; reason: string }
  | { type: "citations"; citations: Citation[] }
  | { type: "verification"; verification: Verification }
  | { type: "notice"; message: string; turn_id?: string; conversation_id?: string }
  | { type: "error"; code?: string; message: string }
  | { type: "done"; done: DoneEvent };

export interface TurnRec {
  id: string;
  conversation_id: string;
  question: string;
  answer: string;
  status: string;
  citations: Citation[];
  verification: Verification | null;
  trace: { event: string; t_ms: number; data: Record<string, unknown> }[];
  usage: Usage;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}
export interface ConversationRec {
  id: string;
  title: string;
  created_at: string;
  turns: number;
}

// ---- work products
export type CellStatus = "extracted" | "not_reported" | "needs_review";
export type Confidence = "high" | "medium" | "low";
export interface CellCitation {
  n?: number;
  chunk_id: number;
  document_id: string;
  document_title: string | null;
  page_start: number | null;
  page_end: number | null;
  section: string | null;
  label: string;
  quote: string;
}
export interface Cell {
  value: unknown;
  display: string;
  citations: CellCitation[];
  confidence: Confidence;
  status: CellStatus;
  edited: boolean;
  note?: string;
}
export interface FieldMeta {
  key: string;
  label: string;
  kind: "text" | "int" | "counts" | "effect";
  group: string;
}
export interface DocInfo {
  document_id: string;
  document_title: string | null;
  year: number | null;
  source_type: SourceType;
  doi: string | null;
  pmid: string | null;
  pmcid: string | null;
  nct_ids: string[];
  authors: string[];
  abstract_only: boolean;
}
export interface EvidenceRow extends DocInfo {
  id: string;
  cells: Record<string, Cell>;
  meta: Record<string, unknown>;
  updated_at: string;
}
export interface WorkJob {
  id: string;
  kind: string;
  status: string;
  progress: number;
  message: string | null;
  error: string | null;
  usage: Record<string, unknown>;
  created_at: string;
  finished_at: string | null;
}
export interface EvidenceTable {
  fields: FieldMeta[];
  rows: EvidenceRow[];
  disclaimer: string;
  job: WorkJob | null;
}
export interface CellEditRec {
  id: number;
  field: string;
  old: Partial<Cell> | null;
  new: Partial<Cell> | null;
  user_id: string;
  at: string;
}

export type Judgement = "low" | "some_concerns" | "high" | "no_information";
export interface RobEvidence {
  chunk_id: number;
  quote: string;
  citation: CellCitation | null;
}
export interface RobDomain {
  label: string;
  judgement: Judgement;
  rationale: string;
  evidence: RobEvidence[];
  status: CellStatus;
  edited?: boolean;
}
export interface RobOverall {
  judgement: Exclude<Judgement, "no_information">;
  derived: boolean;
  edited: boolean;
  note?: string;
}
export interface RobAssessment extends DocInfo {
  id: string;
  domains: Record<string, RobDomain>;
  overall: RobOverall;
  meta: Record<string, unknown>;
  updated_at: string;
}
export interface RobView {
  domains: { key: string; label: string }[];
  assessments: RobAssessment[];
  disclaimer: string;
  job: WorkJob | null;
}

export type Measure = "RR" | "OR" | "RD" | "HR";
export interface ForestStudy {
  document_id: string;
  label: string;
  estimate: number;
  ci_low: number | null;
  ci_high: number | null;
  se_log: number | null;
  source: "counts" | "reported";
  events: { intervention_events: number; intervention_n: number; comparator_events: number; comparator_n: number } | null;
  outcome: string | null;
  notes: string[];
  status: CellStatus;
  weight?: number;
}
export interface ForestData {
  measure: Measure;
  null_value: number;
  log_scale: boolean;
  studies: ForestStudy[];
  excluded: { document_id: string; label: string; reason: string }[];
  pooled: {
    estimate: number;
    ci_low: number;
    ci_high: number;
    q: number;
    df: number;
    i_squared: number;
    k: number;
    method: string;
    caution: string;
  } | null;
  notes: string[];
  disclaimer: string;
}

export interface ReportRec {
  id: string;
  project_id: string;
  title: string;
  question: string;
  markdown: string;
  created_at: string;
  meta: Record<string, unknown>;
}

export interface ApiKeyRec {
  id: string;
  name: string;
  prefix: string;
  created_at: string;
  last_used_at: string | null;
}
export interface ApiKeyCreated extends ApiKeyRec {
  /** the full key; returned once, at creation */
  key: string;
}
export interface ConnectedApp {
  client_id: string;
  client_name: string;
  created_at: string | null;
  last_used_at: string | null;
}
export interface ConsentInfo {
  client_name: string;
  redirect_host: string;
  scope: string;
  scope_description: string;
  email: string;
}
