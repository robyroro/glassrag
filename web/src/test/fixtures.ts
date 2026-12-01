import type {
  CollectionInfo,
  DocumentChunk,
  DocumentInfo,
  IngestionJob,
  ModelInfo,
  Page,
} from "../api/types";

export function page<T>(items: T[], nextOffset: number | null = null, limit = 50): Page<T> {
  return { items, limit, offset: 0, next_offset: nextOffset };
}

export const HANDBOOK: CollectionInfo = {
  name: "handbook",
  embedding_provider: "fastembed",
  embedding_model: "BAAI/bge-small-en-v1.5",
  dimension: 384,
  metric: "cosine",
  created_at: "2026-11-30T10:00:00Z",
  document_count: 2,
  chunk_count: 7,
};

export const ERRORS_DOC: DocumentInfo = {
  id: "doc-errors",
  collection: "handbook",
  source_key: "errors.md",
  title: "Errors",
  source_uri: "errors.md",
  mime_type: "text/markdown",
  fingerprint: "f1e2d3",
  version: 2,
  size_bytes: 1536,
  chunk_count: 2,
  metadata: { team: "net" },
  created_at: "2026-11-30T10:00:00Z",
  updated_at: "2026-11-30T11:00:00Z",
};

export const ERRORS_CHUNKS: DocumentChunk[] = [0, 1].map((ordinal) => ({
  id: `chunk-${ordinal}`,
  collection: "handbook",
  text:
    ordinal === 0
      ? "ECONNRESET means the peer reset the TCP connection."
      : "ETIMEDOUT means the peer did not answer in time.",
  metadata: {
    document_id: "doc-errors",
    document_title: "Errors",
    document_version: 2,
    source_uri: "errors.md",
    mime_type: "text/markdown",
    ordinal,
    strategy: "structure",
    token_count: 12,
    location: {
      char_start: ordinal * 60,
      char_end: ordinal * 60 + 52,
      page_start: null,
      page_end: null,
      heading_path: ["Errors", ordinal === 0 ? "Connection" : "Timeouts"],
      label: null,
    },
    parent_id: null,
    user: {},
  },
}));

export function job(overrides: Partial<IngestionJob> = {}): IngestionJob {
  const now = new Date().toISOString();
  return {
    id: "job-1",
    collection: "handbook",
    status: "running",
    total: 2,
    processed: 0,
    items: [],
    created_at: now,
    updated_at: now,
    ...overrides,
  };
}

export const MODELS: ModelInfo = {
  embedding: { provider: "fastembed", model: "BAAI/bge-small-en-v1.5", dimension: 384 },
  reranker: null,
  generation: { provider: "ollama", model: "qwen2.5:3b", remote: false },
};
