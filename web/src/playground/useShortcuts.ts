import { useEffect, useRef } from "react";

export interface Shortcuts {
  focusQuestion: () => void;
  previous: () => void;
  next: () => void;
}

function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

/** `/` focuses the question, `[` and `]` move between citations; ignored while typing. */
export function useShortcuts(handlers: Shortcuts): void {
  const latest = useRef(handlers);
  useEffect(() => {
    latest.current = handlers;
  });
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || isTyping(event.target)) {
        return;
      }
      if (event.key === "/") {
        event.preventDefault();
        latest.current.focusQuestion();
      } else if (event.key === "[") {
        latest.current.previous();
      } else if (event.key === "]") {
        latest.current.next();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
}
