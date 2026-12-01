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
