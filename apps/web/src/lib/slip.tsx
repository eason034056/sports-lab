"use client";

import { createContext, useContext, useMemo, useSyncExternalStore, type ReactElement, type ReactNode } from "react";

import { parseSlip, SLIP_STORAGE_KEY, stablePropId, type SlipItem } from "./slip-types";

export { SLIP_STORAGE_KEY } from "./slip-types";
export type { SlipItem, SlipLean } from "./slip-types";

export type SlipApi = {
  ready: boolean;
  items: readonly SlipItem[];
  count: number;
  /** The pick saved for this prop, whichever snapshot either one comes from. */
  find: (propId: string) => SlipItem | undefined;
  /** Add a pick, or replace the one saved for the same prop. */
  save: (item: SlipItem) => void;
  remove: (propId: string) => void;
  clear: () => void;
};

const SlipContext = createContext<SlipApi | null>(null);

const listeners = new Set<() => void>();

/** The slip when the browser will not store it. It lasts until the page closes. */
let unstored: string | null = null;

let lastRead: { text: string | null; items: readonly SlipItem[] } = { text: null, items: [] };

function storedText(): string | null {
  try {
    return unstored ?? window.localStorage.getItem(SLIP_STORAGE_KEY);
  } catch {
    return null;
  }
}

function readSlip(): readonly SlipItem[] {
  const text = storedText();
  if (text !== lastRead.text) {
    lastRead = { text, items: parseSlip(text) };
  }
  return lastRead.items;
}

/** Change what is stored now, not what this page last showed: another tab may have saved since. */
function updateSlip(change: (items: readonly SlipItem[]) => readonly SlipItem[]): void {
  const text = JSON.stringify(change(readSlip()));
  try {
    window.localStorage.setItem(SLIP_STORAGE_KEY, text);
    unstored = null;
  } catch {
    unstored = text;
  }
  listeners.forEach((listener) => listener());
}

/** `storage` fires when another tab saves. `pageshow` fires when Back brings this page out of the browser's cache. */
function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  window.addEventListener("storage", listener);
  window.addEventListener("pageshow", listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", listener);
    window.removeEventListener("pageshow", listener);
  };
}

function save(item: SlipItem): void {
  updateSlip((items) =>
    items.some(({ propId }) => propId === item.propId)
      ? items.map((saved) => (saved.propId === item.propId ? item : saved))
      : [...items, item],
  );
}

function remove(propId: string): void {
  updateSlip((items) => items.filter((item) => item.propId !== stablePropId(propId)));
}

function clear(): void {
  updateSlip(() => []);
}

export function SlipProvider({ children }: { children: ReactNode }): ReactElement {
  const stored = useSyncExternalStore<readonly SlipItem[] | null>(subscribe, readSlip, () => null);
  const api = useMemo<SlipApi>(() => {
    const items = stored ?? [];
    return {
      ready: stored !== null,
      items,
      count: items.length,
      find: (propId) => items.find((item) => item.propId === stablePropId(propId)),
      save,
      remove,
      clear,
    };
  }, [stored]);

  return <SlipContext.Provider value={api}>{children}</SlipContext.Provider>;
}

export function useSlip(): SlipApi {
  const value = useContext(SlipContext);
  if (value === null) {
    throw new Error("useSlip must be used inside SlipProvider");
  }
  return value;
}
