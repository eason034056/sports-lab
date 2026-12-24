"use client";

import { useEffect, useState, type ReactElement } from "react";

import { loadGate, loadLatestSlate, type LoadProblem } from "../lib/load-public";
import type { GateReport, Slate } from "../lib/schema";
import { LoadNotice } from "./load-notice";
import { PicksBoard } from "./picks-board";

type LoadState =
  | { kind: "loading" }
  | { kind: "ready"; slate: Slate; gate: GateReport | null }
  | { kind: LoadProblem };

export function PicksPage(): ReactElement {
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    let alive = true;
    void Promise.all([loadLatestSlate(), loadGate()])
      .then(([slate, gate]) => {
        if (!alive) {
          return;
        }
        if (slate.kind !== "ready") {
          setState(slate);
          return;
        }
        setState({ kind: "ready", slate: slate.value, gate: gate.kind === "ready" ? gate.value : null });
      })
      .catch(() => {
        if (alive) {
          setState({ kind: "invalid" });
        }
      });
    return () => {
      alive = false;
    };
  }, []);

  if (state.kind === "loading") {
    return <p className="loading">Loading picks…</p>;
  }
  if (state.kind !== "ready") {
    return <LoadNotice problem={state.kind} />;
  }
  return <PicksBoard slate={state.slate} gate={state.gate} />;
}
