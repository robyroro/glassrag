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
export type RetrievalModeValue = "hybrid" | "dense" | "sparse";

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
