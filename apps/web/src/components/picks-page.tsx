"use client";

import type { ReactElement } from "react";

import { loadBoard } from "../lib/load-public";
import { useLoad } from "../lib/use-load";
import { LoadNotice } from "./load-notice";
import { PicksBoard } from "./picks-board";

export function PicksPage(): ReactElement {
  const { view, retry } = useLoad(loadBoard);

  if (view.kind === "loading") {
    return <p className="loading">Loading picks…</p>;
  }
  if (view.kind !== "ready") {
    return <LoadNotice problem={view.kind} onRetry={retry} />;
  }
  return <PicksBoard slate={view.value.slate} gate={view.value.gate} />;
}
