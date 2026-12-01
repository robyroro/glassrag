import { useCallback, useEffect, useReducer, useRef } from "react";
import { ApiError } from "../api/errors";
import { runRetrieval, streamAnswer, StreamInterrupted } from "../api/playground";
import type { PlaygroundParams } from "../lib/playgroundParams";
import { initialState, playgroundReducer, type PlaygroundAction, type Selection } from "./state";

function asApiError(error: unknown): ApiError {
  return error instanceof ApiError
    ? error
    : new ApiError({ status: 0, code: "network_error", message: "Can't reach the server.", requestId: null });
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

/** Runs one query at a time. A new run aborts the previous one; Stop aborts the current one. */
export function usePlayground() {
  const [state, dispatch] = useReducer(playgroundReducer, initialState);
  const current = useRef<AbortController | null>(null);

  const run = useCallback(async (params: PlaygroundParams) => {
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    // Only the latest run may change state; an aborted earlier run settles silently.
    const send = (action: PlaygroundAction) => {
      if (current.current === controller) {
        dispatch(action);
      }
    };
    send({ type: "start", kind: params.kind });
    let received = false;
    try {
      if (params.kind === "retrieval") {
        send({ type: "retrieval", result: await runRetrieval(params, controller.signal) });
      } else {
        await streamAnswer(
          params,
          {
            onRetrieval: (result) => {
              received = true;
              send({ type: "retrieval", result });
            },
            onContext: (context) => send({ type: "context", context }),
            onDelta: (text) => send({ type: "delta", text }),
            onAnswer: (answer) => send({ type: "answer", answer }),
          },
          controller.signal,
        );
      }
    } catch (error) {
      if (controller.signal.aborted || isAbort(error)) {
        send({ type: "stopped" });
      } else if (error instanceof StreamInterrupted) {
        send({ type: "interrupted", error: error.apiError });
      } else if (received) {
        send({ type: "interrupted", error: asApiError(error) });
      } else {
        send({ type: "failed", error: asApiError(error) });
      }
    } finally {
      if (current.current === controller) {
        current.current = null;
      }
    }
  }, []);

  const stop = useCallback(() => current.current?.abort(), []);
  const select = useCallback((selection: Selection) => dispatch({ type: "select", selection }), []);

  useEffect(() => () => current.current?.abort(), []);

  return { state, run, stop, select };
}
