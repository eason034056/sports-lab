"use client";

import type { ReactElement } from "react";

import { loadGate, loadLatestSlate, type LoadProblem } from "../lib/load-public";
import type { GateReport, Slate } from "../lib/schema";
import { useLoad } from "../lib/use-load";
import { LoadNotice } from "./load-notice";
import { PicksBoard } from "./picks-board";

type PicksView = { kind: "ready"; slate: Slate; gate: GateReport | null } | { kind: LoadProblem };

async function loadPicks(): Promise<PicksView> {
  const [slate, gate] = await Promise.all([loadLatestSlate(), loadGate()]);
  if (slate.kind !== "ready") {
    return slate;
  }
  return { kind: "ready", slate: slate.value, gate: gate.kind === "ready" ? gate.value : null };
}

export function PicksPage(): ReactElement {
  const { view, retry } = useLoad(loadPicks);

  if (view.kind === "loading") {
    return <p className="loading">Loading picks…</p>;
  }
  if (view.kind !== "ready") {
    return <LoadNotice problem={view.kind} onRetry={retry} />;
  }
  return <PicksBoard slate={view.slate} gate={view.gate} />;
}
