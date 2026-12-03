import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { isFinal } from "../lib/ingestion";
import { apiJson } from "./client";
import type { MetadataPatch } from "../lib/metadataValues";
import type {
  BulkDeleteReport,
  ChunkList,
  CollectionInfo,
  CollectionPage,
  DeletedDocument,
  DocumentInfo,
  DocumentPage,
  IngestionJob,
  MetadataUpdateReport,
  MetricsSnapshot,
  ModelInfo,
  Readiness,
} from "./types";

const enc = encodeURIComponent;
export const DOCUMENTS_PAGE_SIZE = 50;

export const keys = {
  collections: ["collections"] as const,
  collection: (name: string) => ["collections", name] as const,
  documents: (name: string, offset: number, q = "") =>
    ["collections", name, "documents", offset, q] as const,
  document: (name: string, id: string) => ["collections", name, "document", id] as const,
  chunks: (name: string, id: string) => ["collections", name, "document", id, "chunks"] as const,
  job: (id: string) => ["ingestion", id] as const,
  models: ["models"] as const,
  readiness: ["readiness"] as const,
  metrics: ["metrics"] as const,
};

export function useCollections() {
  return useQuery({
    queryKey: keys.collections,
    queryFn: () => apiJson<CollectionPage>("/collections?limit=500"),
  });
}

export function useCollection(name: string) {
  return useQuery({
    queryKey: keys.collection(name),
    queryFn: () => apiJson<CollectionInfo>(`/collections/${enc(name)}`),
  });
}

export function useDocuments(name: string, offset: number, q = "") {
  const search = q ? `&q=${enc(q)}` : "";
  return useQuery({
    queryKey: keys.documents(name, offset, q),
    queryFn: () =>
      apiJson<DocumentPage>(
        `/collections/${enc(name)}/documents?limit=${DOCUMENTS_PAGE_SIZE}&offset=${offset}${search}`,
      ),
    placeholderData: keepPreviousData,
  });
}

export function useDocument(name: string, id: string) {
  return useQuery({
    queryKey: keys.document(name, id),
    queryFn: () => apiJson<DocumentInfo>(`/collections/${enc(name)}/documents/${enc(id)}`),
  });
}

export function useChunks(name: string, id: string) {
  return useQuery({
    queryKey: keys.chunks(name, id),
    queryFn: () => apiJson<ChunkList>(`/collections/${enc(name)}/documents/${enc(id)}/chunks`),
  });
}

export function useCreateCollection() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      apiJson<CollectionInfo>("/collections", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.collections }),
  });
}

export function useDeleteCollection() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => apiJson<void>(`/collections/${enc(name)}`, { method: "DELETE" }),
    onSuccess: (_result, name) => {
      client.removeQueries({ queryKey: keys.collection(name) });
      return client.invalidateQueries({ queryKey: keys.collections });
    },
  });
}

export function useDeleteDocument(name: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      apiJson<DeletedDocument>(`/collections/${enc(name)}/documents/${enc(id)}`, {
        method: "DELETE",
      }),
    onSuccess: (_result, id) => {
      // Refresh the collection but leave the deleted document's own queries alone: the page
      // showing it is still mounted until the caller navigates away, and removing or refetching
      // them would request a document that no longer exists. They expire from the cache unused.
      const gone = keys.document(name, id);
      return client.invalidateQueries({
        queryKey: keys.collection(name),
        predicate: (query) => !gone.every((part, i) => query.queryKey[i] === part),
      });
    },
  });
}

function jsonBody(method: string, body: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

/** Set and remove metadata keys of one document; refreshes the collection's queries. */
export function usePatchDocument(name: string, id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (patch: MetadataPatch) =>
      apiJson<DocumentInfo>(
        `/collections/${enc(name)}/documents/${enc(id)}`,
        jsonBody("PATCH", patch),
      ),
    onSuccess: (document) => {
      client.setQueryData(keys.document(name, id), document);
      return client.invalidateQueries({ queryKey: keys.collection(name) });
    },
  });
}

/** Apply one metadata patch to several documents. */
export function usePatchDocuments(name: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ ids, patch }: { ids: string[]; patch: MetadataPatch }) =>
      apiJson<MetadataUpdateReport>(
        `/collections/${enc(name)}/documents`,
        jsonBody("PATCH", { document_ids: ids, ...patch }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.collection(name) }),
  });
}

/** Delete several documents; their own cached queries are dropped. */
export function useDeleteDocuments(name: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (ids: string[]) =>
      apiJson<BulkDeleteReport>(
        `/collections/${enc(name)}/documents/delete`,
        jsonBody("POST", { document_ids: ids }),
      ),
    onSuccess: (report) => {
      for (const { document_id } of report.deleted) {
        client.removeQueries({ queryKey: keys.document(name, document_id) });
      }
      return client.invalidateQueries({ queryKey: keys.collection(name) });
    },
  });
}

export function useUpload() {
  return useMutation({
    mutationFn: ({ collection, files }: { collection: string; files: File[] }) => {
      const form = new FormData();
      form.append("collection", collection);
      for (const file of files) {
        form.append("files", file, file.name);
      }
      return apiJson<IngestionJob>("/ingestion", { method: "POST", body: form });
    },
  });
}

/** Polls every second until the job is completed or failed, then refreshes collection data. */
export function useIngestionJob(id: string | null) {
  const client = useQueryClient();
  return useQuery({
    queryKey: keys.job(id ?? ""),
    enabled: id !== null,
    queryFn: async () => {
      const job = await apiJson<IngestionJob>(`/ingestion/${enc(id ?? "")}`);
      if (isFinal(job.status)) {
        void client.invalidateQueries({ queryKey: keys.collections });
      }
      return job;
    },
    refetchInterval: (query) => {
      const job = query.state.data;
      return job && isFinal(job.status) ? false : 1000;
    },
  });
}

export function useModels() {
  return useQuery({ queryKey: keys.models, queryFn: () => apiJson<ModelInfo>("/models") });
}

export function useReadiness() {
  return useQuery({
    queryKey: keys.readiness,
    queryFn: () => apiJson<Readiness>("/health/ready", {}, [503]),
  });
}

export function useMetrics() {
  return useQuery({ queryKey: keys.metrics, queryFn: () => apiJson<MetricsSnapshot>("/metrics") });
}
