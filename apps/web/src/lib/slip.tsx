"use client";

import { createContext, useContext, useEffect, useMemo, useState, type ReactElement, type ReactNode } from "react";

import { normalizeSlipItem, SLIP_STORAGE_KEY, type SlipItem } from "./slip-types";

export { buildSlipItem, normalizeSlipItem, SLIP_STORAGE_KEY } from "./slip-types";
export type { SlipDraft, SlipItem, SlipLean } from "./slip-types";

export type SlipApi = {
  ready: boolean;
  items: readonly SlipItem[];
  count: number;
  has: (propId: string) => boolean;
  toggle: (item: SlipItem) => void;
  /** Add a pick, or replace the one saved for the same prop. */
  save: (item: SlipItem) => void;
  remove: (propId: string) => void;
  clear: () => void;
};

const SlipContext = createContext<SlipApi | null>(null);

function readStored(): SlipItem[] {
  if (typeof window === "undefined") {
    return [];
  }
  try {
    const raw = window.localStorage.getItem(SLIP_STORAGE_KEY);
    if (!raw) {
      return [];
    }
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      return [];
    }
    return parsed.flatMap((entry) => {
      const item = normalizeSlipItem(entry);
      return item === null ? [] : [item];
    });
  } catch {
    return [];
  }
}

export function SlipProvider({ children }: { children: ReactNode }): ReactElement {
  const [items, setItems] = useState<readonly SlipItem[]>([]);
  const [hydrated, setHydrated] = useState(false);

  useEffect(() => {
    setItems(readStored());
    setHydrated(true);
  }, []);

  useEffect(() => {
    if (!hydrated || typeof window === "undefined") {
      return;
    }
    try {
      window.localStorage.setItem(SLIP_STORAGE_KEY, JSON.stringify(items));
    } catch {
      return;
    }
  }, [hydrated, items]);

  const api = useMemo<SlipApi>(
    () => ({
      ready: hydrated,
      items,
      count: items.length,
      has: (propId: string) => items.some((item) => item.propId === propId),
      toggle: (item: SlipItem) => {
        setItems((current) => {
          if (current.some((saved) => saved.propId === item.propId)) {
            return current.filter((saved) => saved.propId !== item.propId);
          }
          return [...current, item];
        });
      },
      save: (item: SlipItem) => {
        setItems((current) =>
          current.some((saved) => saved.propId === item.propId)
            ? current.map((saved) => (saved.propId === item.propId ? item : saved))
            : [...current, item],
        );
      },
      remove: (propId: string) => {
        setItems((current) =>
          current.some((saved) => saved.propId === propId)
            ? current.filter((saved) => saved.propId !== propId)
            : current,
        );
      },
      clear: () => {
        setItems((current) => (current.length === 0 ? current : []));
      },
    }),
    [hydrated, items],
  );

  return <SlipContext.Provider value={api}>{children}</SlipContext.Provider>;
}

export function useSlip(): SlipApi {
  const value = useContext(SlipContext);
  if (value === null) {
    throw new Error("useSlip must be used inside SlipProvider");
  }
  return value;
}
