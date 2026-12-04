import type {
  Answer,
  AssembledContext,
  Citation,
  CollectionInfo,
  DocumentChunk,
  DocumentInfo,
  IngestionJob,
  ModelInfo,
  Page,
  RetrievalResult,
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
  access_groups: [],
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

const [CHUNK_RESET, CHUNK_TIMEOUT] = ERRORS_CHUNKS as [DocumentChunk, DocumentChunk];
export const QUESTION = "What does ECONNRESET mean?";

export const RETRIEVAL: RetrievalResult = {
  query: QUESTION,
  collection: "handbook",
  hits: [
    {
      chunk: CHUNK_RESET,
      rank: 1,
      score: 0.9123,
      score_kind: "rrf",
      stage_scores: { sparse: 4.2, dense: 0.83 },
    },
    {
      chunk: CHUNK_TIMEOUT,
      rank: 2,
      score: 0.4211,
      score_kind: "rrf",
      stage_scores: { sparse: 1.1 },
    },
  ],
  trace: {
    original_query: QUESTION,
    processed_query: "what does econnreset mean",
    mode: "hybrid",
    stages: [
      {
        name: "sparse",
        latency_ms: 4.1,
        score_kind: "bm25",
        candidates: [
          { chunk_id: "chunk-0", score: 4.2, rank: 1 },
          { chunk_id: "chunk-1", score: 1.1, rank: 2 },
        ],
        detail: {},
      },
      {
        name: "dense",
        latency_ms: 18.3,
        score_kind: "cosine",
        candidates: [{ chunk_id: "chunk-0", score: 0.83, rank: 1 }],
        detail: {},
      },
      {
        name: "fusion",
        latency_ms: 0.4,
        score_kind: "rrf",
        candidates: [
          { chunk_id: "chunk-0", score: 0.9123, rank: 1 },
          { chunk_id: "chunk-1", score: 0.4211, rank: 2 },
        ],
        detail: {},
      },
    ],
    total_latency_ms: 23.4,
    warnings: ["reranker unavailable; kept the fused order"],
  },
};

export const CONTEXT: AssembledContext = {
  items: [CHUNK_RESET, CHUNK_TIMEOUT].map((chunk, i) => ({
    marker: i + 1,
    chunk,
    text: chunk.text,
    token_count: 12,
    truncated: false,
    retrieval_rank: i + 1,
    retrieval_score: i === 0 ? 0.9123 : 0.4211,
    score_kind: "rrf",
  })),
  token_count: 24,
  budget_tokens: 2000,
  dropped: [{ chunk_id: "chunk-9-duplicate", retrieval_rank: 3, reason: "duplicate" }],
};

function citation(
  marker: number,
  chunk: DocumentChunk,
  excerpt: string,
  support: number,
): Citation {
  return {
    marker,
    document_id: chunk.metadata.document_id,
    document_title: chunk.metadata.document_title,
    chunk_id: chunk.id,
    source_uri: chunk.metadata.source_uri,
    location: chunk.metadata.location,
    excerpt,
    retrieval_rank: marker,
    retrieval_score: marker === 1 ? 0.9123 : 0.4211,
    score_kind: "rrf",
    lexical_support: support,
  };
}

export const ANSWER: Answer = {
  query: QUESTION,
  collection: "handbook",
  status: "answered",
  text: "The peer reset the connection [1]. It can also time out [2].",
  citations: [
    citation(1, CHUNK_RESET, "the peer reset the TCP connection.", 0.88),
    citation(2, CHUNK_TIMEOUT, "ETIMEDOUT means the peer did not answer in time.", 0.31),
  ],
  invalid_citation_markers: [],
  abstain_reason: null,
  retrieval: RETRIEVAL,
  context: CONTEXT,
  generation: {
    text: "The peer reset the connection [1]. It can also time out [2].",
    provider: "fake",
    model: "fake-model",
    usage: { prompt_tokens: 10, completion_tokens: 5 },
    finish_reason: "stop",
    latency_ms: 120,
  },
};

/** The event sequence of a successful streamed answer. */
export const STREAM: Array<[string, unknown]> = [
  ["retrieval", RETRIEVAL],
  ["context", CONTEXT],
  ["delta", "The peer reset the connection [1]. "],
  ["delta", "It can also time out [2]."],
  ["answer", ANSWER],
];
