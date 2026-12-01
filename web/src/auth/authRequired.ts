/** A tiny publish/subscribe channel: API calls report 401/403, the shell shows the key prompt. */

type Listener = () => void;
const listeners = new Set<Listener>();

export function reportAuthRequired(): void {
  for (const listener of listeners) {
    listener();
  }
}

export function onAuthRequired(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
