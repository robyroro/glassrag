import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { ApiError } from "../api/errors";

/** Shown while reads fail with network errors; reads keep retrying with backoff meanwhile. */
export function NetworkBanner() {
  const client = useQueryClient();
  const [offline, setOffline] = useState(false);

  useEffect(
    () =>
      client.getQueryCache().subscribe((event) => {
        if (event.type !== "updated") {
          return;
        }
        const state = event.query.state;
        const reason = state.fetchFailureReason ?? state.error;
        if (reason instanceof ApiError && reason.status === 0) {
          setOffline(true);
        } else if (state.status === "success" && state.fetchFailureCount === 0) {
          setOffline(false);
        }
      }),
    [client],
  );

  if (!offline) {
    return null;
  }
  return (
    <div role="status" className="network-banner">
      Can't reach the server. Retrying…
    </div>
  );
}
