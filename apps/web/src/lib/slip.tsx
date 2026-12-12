"use client";

import { createContext, useContext, useMemo, useState, type ReactElement, type ReactNode } from "react";

export type SlipItem = {
  propId: string;
  label: string;
};

export type SlipApi = {
  count: number;
  has: (propId: string) => boolean;
  toggle: (item: SlipItem) => void;
};

const SlipContext = createContext<SlipApi | null>(null);

export function SlipProvider({ children }: { children: ReactNode }): ReactElement {
  const [items, setItems] = useState<readonly SlipItem[]>([]);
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
