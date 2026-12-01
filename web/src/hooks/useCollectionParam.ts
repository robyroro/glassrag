import { useCallback } from "react";
import { useSearchParams } from "react-router";

/** The active collection, kept in ?collection= so links can be shared. */
export function useCollectionParam(): [string | null, (name: string | null) => void] {
  const [params, setParams] = useSearchParams();
  const value = params.get("collection");
  const set = useCallback(
    (name: string | null) => {
      setParams(
        (current) => {
          const next = new URLSearchParams(current);
          if (name) {
            next.set("collection", name);
          } else {
            next.delete("collection");
          }
          return next;
        },
        { replace: true },
      );
    },
    [setParams],
  );
  return [value, set];
}
