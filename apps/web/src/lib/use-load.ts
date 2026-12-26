import { useCallback, useEffect, useState } from "react";

type Pending = { kind: "loading" } | { kind: "invalid" };

/**
 * Run `load` on mount, when `load` changes, and on `retry`. A result that
 * arrives after a newer run has started is dropped.
 */
export function useLoad<T extends { kind: string }>(load: () => Promise<T>): { view: T | Pending; retry: () => void } {
  const [view, setView] = useState<T | Pending>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let current = true;
    const show = (next: T | Pending): void => {
      if (current) {
        setView(next);
      }
    };
    show({ kind: "loading" });
    load().then(show, () => show({ kind: "invalid" }));
    return () => {
      current = false;
    };
  }, [load, attempt]);

  const retry = useCallback(() => setAttempt((count) => count + 1), []);
  return { view, retry };
}
