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
