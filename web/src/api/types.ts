/** TypeScript mirrors of the REST API models (see docs/api/rest.md). */

export interface Page<T> {
  items: T[];
  limit: number;
  offset: number;
  next_offset: number | null;
}

export interface CollectionInfo {
  name: string;
  embedding_provider: string;
  embedding_model: string;
  dimension: number;
  metric: "cosine" | "dot" | "euclidean";
  created_at: string;
  document_count: number;
  chunk_count: number;
}

export type CollectionPage = Page<CollectionInfo>;

export type MetadataValue = string | number | boolean | null;

export interface SourceLocation {
  char_start: number;
  char_end: number;
  page_start: number | null;
  page_end: number | null;
  heading_path: string[];
  label: string | null;
}

/** A stored document (named to avoid the DOM's Document type). */
export interface DocumentInfo {
  id: string;
  collection: string;
  source_key: string;
  title: string;
  source_uri: string | null;
  mime_type: string;
  fingerprint: string;
  version: number;
  size_bytes: number;
  chunk_count: number;
  metadata: Record<string, MetadataValue>;
  /** Access groups; empty: visible to every API key of the collection. */
  access_groups: string[];
  created_at: string;
  updated_at: string;
}

export type DocumentPage = Page<DocumentInfo>;

export interface ChunkMetadata {
  document_id: string;
  document_title: string;
  document_version: number;
  source_uri: string | null;
  mime_type: string;
  ordinal: number;
  strategy: string;
  token_count: number;
  location: SourceLocation;
  parent_id: string | null;
  user: Record<string, MetadataValue>;
}

export interface DocumentChunk {
  id: string;
  collection: string;
  text: string;
  metadata: ChunkMetadata;
}

export interface ChunkList {
  items: DocumentChunk[];
}

export interface DeletedDocument {
  document_id: string;
  chunks_removed: number;
}

export interface BulkDeleteReport {
  deleted: DeletedDocument[];
  missing: string[];
}

export interface MetadataUpdateReport {
  updated: DocumentInfo[];
  missing: string[];
}

export type IngestionItemStatus = "indexed" | "updated" | "unchanged" | "duplicate" | "failed";

export interface IngestionItemResult {
  source: string;
  status: IngestionItemStatus;
  document_id: string | null;
  version: number | null;
  chunk_count: number;
  duplicate_of: string | null;
  error_code: string | null;
  error: string | null;
  elapsed_ms: number;
}

export type IngestionJobStatus = "queued" | "running" | "completed" | "failed";

export interface IngestionJob {
  id: string;
  collection: string;
  status: IngestionJobStatus;
  total: number;
  processed: number;
  items: IngestionItemResult[];
  created_at: string;
  updated_at: string;
}

export interface ModelInfo {
  embedding: { provider: string; model: string; dimension: number };
  reranker: { model: string; score_kind: string } | null;
  generation: { provider: string; model: string; remote: boolean } | null;
}

export interface Readiness {
  status: "ready" | "unavailable";
  checks: Record<string, boolean>;
}

export interface RouteMetrics {
  responses: Record<string, number>;
  latency_ms: { window?: number; p50?: number; p95?: number };
}

export interface MetricsSnapshot {
  routes: Record<string, RouteMetrics>;
}

export type FilterValue = string | number | boolean | string[] | number[];
export type MetadataFilter = Record<string, FilterValue>;
export type RetrievalModeValue = "hybrid" | "dense" | "sparse" | "auto";

export interface Candidate {
  chunk_id: string;
  score: number;
  rank: number;
}

export interface StageTrace {
  name: string;
  latency_ms: number;
  score_kind: string | null;
  candidates: Candidate[];
  detail: Record<string, unknown>;
}

export interface RetrievalTrace {
  original_query: string;
  processed_query: string;
  mode: RetrievalModeValue;
  stages: StageTrace[];
  total_latency_ms: number;
  warnings: string[];
}

export interface RetrievedChunk {
  chunk: DocumentChunk;
  rank: number;
  score: number;
  score_kind: string;
  stage_scores: Record<string, number>;
}

export interface RetrievalResult {
  query: string;
  collection: string;
  hits: RetrievedChunk[];
  trace: RetrievalTrace;
}

export interface ContextItem {
  marker: number;
  chunk: DocumentChunk;
  text: string;
  token_count: number;
  truncated: boolean;
  retrieval_rank: number;
  retrieval_score: number;
  score_kind: string;
  /** Character ranges of the chunk's text this item contains (several when compressed). */
  spans?: [number, number][];
}

export type DropReason = "below_min_score" | "duplicate" | "document_cap" | "budget";

export interface DroppedCandidate {
  chunk_id: string;
  retrieval_rank: number;
  reason: DropReason;
}

export interface AssembledContext {
  items: ContextItem[];
  token_count: number;
  budget_tokens: number;
  dropped: DroppedCandidate[];
}

export interface Citation {
  marker: number;
  document_id: string;
  document_title: string;
  chunk_id: string;
  source_uri: string | null;
  location: SourceLocation;
  excerpt: string;
  retrieval_rank: number;
  retrieval_score: number;
  score_kind: string;
  lexical_support: number | null;
  /** Set when the server checks citations with an entailment model (grounding.entailment). */
  entailment?: number | null;
  contradiction?: number | null;
  entailed?: boolean | null;
}

export interface GenerationResult {
  text: string;
  provider: string;
  model: string;
  usage: { prompt_tokens: number | null; completion_tokens: number | null };
  finish_reason: string | null;
  latency_ms: number;
}

export type AnswerStatus = "answered" | "unsupported" | "abstained";

export interface Answer {
  query: string;
  collection: string;
  status: AnswerStatus;
  text: string;
  citations: Citation[];
  invalid_citation_markers: number[];
  abstain_reason: string | null;
  retrieval: RetrievalResult;
  context: AssembledContext;
  generation: GenerationResult | null;
}

export type EvalRunStatus =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface EvalRunParams {
  mode: RetrievalModeValue | null;
  rerank: boolean | null;
  candidate_k: number | null;
  filters: MetadataFilter | null;
  k_values: number[];
  answers: boolean;
  top_k: number | null;
  budget_tokens: number | null;
  temperature: number | null;
  max_tokens: number | null;
}

export interface EvalSnapshot {
  collection_revision: number;
  documents: number;
  chunks: number;
  embedding: { provider: string; model: string };
  reranker: string | null;
  generation: { provider: string; model: string } | null;
  rag_engine: string;
}

export interface LatencySummary {
  mean_ms?: number;
  p50_ms?: number;
  p95_ms?: number;
  max_ms?: number;
}

export interface EvalAnswerSummary {
  answers: number;
  answerable: number;
  unanswerable: number;
  scored_answers: number;
  exact_match: number | null;
  token_f1: number | null;
  contains_answer: number | null;
  contains_answer_when_answered: number | null;
  citation_validity: number | null;
  mean_citation_lexical_support: number | null;
  low_support_citation_rate: number | null;
  entailed_citation_rate?: number | null;
  unsupported_rate: number | null;
  false_abstention_rate: number | null;
  correct_abstention_rate: number | null;
  mean_context_tokens: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  generation_latency: LatencySummary;
}

export interface EvalAggregates {
  questions: number;
  judged: number;
  errors: number;
  partial: boolean;
  retrieval: Record<string, number>;
  latency: Record<string, LatencySummary>;
  answers?: EvalAnswerSummary;
}

export interface EvalError {
  code: string;
  message: string;
}

export interface EvalRun {
  id: string;
  set_id: string;
  collection: string;
  status: EvalRunStatus;
  params: EvalRunParams;
  snapshot: EvalSnapshot | null;
  total: number;
  processed: number;
  errors: number;
  aggregates: EvalAggregates | null;
  error: EvalError | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export type EvalRunPage = Page<EvalRun>;

export interface EvalItem {
  id: string;
  question: string;
  relevant: Record<string, number>;
  answers: string[];
  answerable: boolean;
}

export interface EvalSetSummary {
  id: string;
  collection: string;
  name: string;
  description: string | null;
  item_count: number;
  created_at: string;
  latest_run: EvalRun | null;
}

export type EvalSetPage = Page<EvalSetSummary>;

export interface EvalSetDetail extends EvalSetSummary {
  items: EvalItem[];
}

export interface MissingDocument {
  source_key: string;
  item_ids: string[];
}

export interface EvalSetCreated extends EvalSetSummary {
  missing_documents: MissingDocument[];
}

export interface RankedDocument {
  source_key: string;
  document_id: string;
  title: string;
  score: number;
  score_kind: string;
}

export interface EvalCitation {
  marker: number;
  source_key: string | null;
  chunk_id: string;
  lexical_support: number | null;
  entailment?: number | null;
  entailed?: boolean | null;
}

export interface EvalAnswerRecord {
  status: AnswerStatus;
  text: string;
  answerable: boolean;
  valid_citations: number;
  invalid_citations: number;
  context_tokens: number;
  citation_lexical_support: number[];
  citation_entailed?: boolean[];
  prompt_tokens: number;
  completion_tokens: number;
  generation_latency_ms: number | null;
  exact_match?: number;
  token_f1?: number;
  contains_answer?: number;
  citations: EvalCitation[];
}

export interface EvalResultOk {
  position: number;
  item_id: string;
  ranked_documents: RankedDocument[];
  metrics: Record<string, number> | null;
  first_relevant_rank: number | null;
  retrieval_latency_ms: number;
  stage_latency_ms: Record<string, number>;
  missing_documents: string[];
  answer?: EvalAnswerRecord;
}

export interface EvalResultError {
  position: number;
  item_id: string;
  error: EvalError;
}

export type EvalResult = EvalResultOk | EvalResultError;

export interface EvalResultPage extends Page<EvalResult> {
  total: number;
}

export interface MetricChange {
  name: string;
  base: number;
  candidate: number;
  difference: number;
  higher_is_better: boolean;
}

export interface FieldChange {
  field: string;
  base: unknown;
  candidate: unknown;
}

export interface ComparedQuestion {
  position: number;
  item_id: string;
  question: string;
  base: number;
  candidate: number;
  difference: number;
}

export interface ErroredQuestion {
  position: number;
  item_id: string;
  question: string;
  base_error: EvalError | null;
  candidate_error: EvalError | null;
}

export interface EvalComparison {
  base: string;
  candidate: string;
  set_id: string;
  metric: string;
  metrics: MetricChange[];
  snapshot_changes: FieldChange[];
  parameter_changes: FieldChange[];
  questions: {
    regressed: ComparedQuestion[];
    improved: ComparedQuestion[];
    unchanged: ComparedQuestion[];
    errors: ErroredQuestion[];
  };
  unscored: number;
  skipped: number;
  partial: { base: boolean; candidate: boolean };
}
