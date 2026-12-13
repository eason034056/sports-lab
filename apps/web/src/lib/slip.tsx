"use client";

import { createContext, useContext, useEffect, useMemo, useState, type ReactElement, type ReactNode } from "react";

export const SLIP_STORAGE_KEY = "novig.slip";

export type SlipItem = {
  propId: string;
  label: string;
};

export type SlipApi = {
  count: number;
  has: (propId: string) => boolean;
  toggle: (item: SlipItem) => void;
  remove: (propId: string) => void;
};

const SlipContext = createContext<SlipApi | null>(null);

function isSlipItem(value: unknown): value is SlipItem {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const record = value as { propId?: unknown; label?: unknown };
  return typeof record.propId === "string" && record.propId.length > 0 && typeof record.label === "string";
}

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
    return parsed.filter(isSlipItem);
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
      remove: (propId: string) => {
        setItems((current) =>
          current.some((saved) => saved.propId === propId)
            ? current.filter((saved) => saved.propId !== propId)
            : current,
        );
      },
    }),
    [items],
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
