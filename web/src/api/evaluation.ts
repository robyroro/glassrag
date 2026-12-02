import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { isActive } from "../lib/evaluation";
import { apiJson } from "./client";
import type {
  EvalComparison,
  EvalResultPage,
  EvalRun,
  EvalRunPage,
  EvalSetCreated,
  EvalSetDetail,
  EvalSetPage,
} from "./types";

const enc = encodeURIComponent;
const POLL_MS = 1000;
export const RESULTS_PAGE_SIZE = 50;

function base(collection: string): string {
  return `/collections/${enc(collection)}`;
}

export const evalKeys = {
  all: (c: string) => ["evaluation", c] as const,
  sets: (c: string) => ["evaluation", c, "sets"] as const,
  set: (c: string, id: string) => ["evaluation", c, "set", id] as const,
  runs: (c: string, setId: string) => ["evaluation", c, "runs", setId] as const,
  run: (c: string, id: string) => ["evaluation", c, "run", id] as const,
  results: (c: string, id: string, sort: string, errorsOnly: boolean, offset: number) =>
    ["evaluation", c, "results", id, sort, errorsOnly, offset] as const,
  compare: (c: string, baseId: string, candidateId: string, metric: string | null) =>
    ["evaluation", c, "compare", baseId, candidateId, metric ?? ""] as const,
};

export function useEvalSets(collection: string) {
  return useQuery({
    queryKey: evalKeys.sets(collection),
    queryFn: () => apiJson<EvalSetPage>(`${base(collection)}/eval-sets?limit=500`),
  });
}

export function useEvalSet(collection: string, setId: string, enabled = true) {
  return useQuery({
    queryKey: evalKeys.set(collection, setId),
    enabled: enabled && setId !== "",
    queryFn: () => apiJson<EvalSetDetail>(`${base(collection)}/eval-sets/${enc(setId)}`),
  });
}

/** Polls every second while a run is queued or running; then refreshes the set list. */
export function useEvalRuns(collection: string, setId: string) {
  const client = useQueryClient();
  return useQuery({
    queryKey: evalKeys.runs(collection, setId),
    queryFn: async () => {
      const runs = await apiJson<EvalRunPage>(
        `${base(collection)}/eval-sets/${enc(setId)}/runs?limit=500`,
      );
      if (!runs.items.some((run) => isActive(run.status))) {
        void client.invalidateQueries({ queryKey: evalKeys.sets(collection) });
      }
      return runs;
    },
    refetchInterval: (query) =>
      query.state.data?.items.some((run) => isActive(run.status)) ? POLL_MS : false,
  });
}

/** Polls every second until the run ends, then refreshes its set's run list. */
export function useEvalRun(collection: string, runId: string) {
  const client = useQueryClient();
  return useQuery({
    queryKey: evalKeys.run(collection, runId),
    queryFn: async () => {
      const run = await apiJson<EvalRun>(`${base(collection)}/eval-runs/${enc(runId)}`);
      if (!isActive(run.status)) {
        void client.invalidateQueries({ queryKey: evalKeys.runs(collection, run.set_id) });
      }
      return run;
    },
    refetchInterval: (query) => {
      const run = query.state.data;
      return run && isActive(run.status) ? POLL_MS : false;
    },
  });
}

export function useEvalResults(
  collection: string,
  runId: string,
  options: { sort: string; errorsOnly: boolean; offset: number; enabled: boolean },
) {
  const { sort, errorsOnly, offset, enabled } = options;
  return useQuery({
    queryKey: evalKeys.results(collection, runId, sort, errorsOnly, offset),
    enabled,
    queryFn: () => {
      const search = new URLSearchParams({
        limit: String(RESULTS_PAGE_SIZE),
        offset: String(offset),
        sort,
      });
      if (errorsOnly) {
        search.set("filter", "errors");
      }
      return apiJson<EvalResultPage>(
        `${base(collection)}/eval-runs/${enc(runId)}/results?${search.toString()}`,
      );
    },
    placeholderData: keepPreviousData,
  });
}

export function useEvalComparison(
  collection: string,
  baseId: string,
  candidateId: string,
  metric: string | null,
) {
  return useQuery({
    queryKey: evalKeys.compare(collection, baseId, candidateId, metric),
    queryFn: () => {
      const search = new URLSearchParams({ base: baseId, candidate: candidateId });
      if (metric) {
        search.set("metric", metric);
      }
      return apiJson<EvalComparison>(`${base(collection)}/eval-runs/compare?${search.toString()}`);
    },
    placeholderData: keepPreviousData,
  });
}

export function useUploadEvalSet(collection: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, description, file }: { name: string; description: string; file: File }) => {
      const form = new FormData();
      form.append("name", name);
      if (description) {
        form.append("description", description);
      }
      form.append("file", file, file.name);
      return apiJson<EvalSetCreated>(`${base(collection)}/eval-sets`, { method: "POST", body: form });
    },
    onSuccess: () => client.invalidateQueries({ queryKey: evalKeys.sets(collection) }),
  });
}

export function useDeleteEvalSet(collection: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (setId: string) =>
      apiJson<void>(`${base(collection)}/eval-sets/${enc(setId)}`, { method: "DELETE" }),
    onSuccess: (_result, setId) => {
      client.removeQueries({ queryKey: evalKeys.set(collection, setId) });
      client.removeQueries({ queryKey: evalKeys.runs(collection, setId) });
      return client.invalidateQueries({ queryKey: evalKeys.sets(collection) });
    },
  });
}

/** Starting a run refreshes every evaluation query of the collection, which starts polling. */
export function useStartEvalRun(collection: string, setId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      apiJson<EvalRun>(`${base(collection)}/eval-sets/${enc(setId)}/runs`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: evalKeys.all(collection) }),
  });
}

export function useCancelEvalRun(collection: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (runId: string) =>
      apiJson<EvalRun>(`${base(collection)}/eval-runs/${enc(runId)}/cancel`, { method: "POST" }),
    onSuccess: () => client.invalidateQueries({ queryKey: evalKeys.all(collection) }),
  });
}
