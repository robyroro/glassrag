import { QueryCache, QueryClient } from "@tanstack/react-query";
import { reportAuthRequired } from "../auth/authRequired";
import { ApiError } from "./errors";

/** Reads retry network failures and server errors (up to 3 times, with backoff), never 4xx. */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (failureCount >= 3) {
    return false;
  }
  return !(error instanceof ApiError) || error.status === 0 || error.status >= 500;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    queryCache: new QueryCache({
      onError: (error) => {
        if (error instanceof ApiError && error.needsApiKey) {
          reportAuthRequired();
        }
      },
    }),
    defaultOptions: {
      queries: { retry: shouldRetry, staleTime: 5_000, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}
