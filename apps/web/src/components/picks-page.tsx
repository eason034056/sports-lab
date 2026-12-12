"use client";

import { useEffect, useState, type ReactElement } from "react";

import { loadGate, loadLatestSlate } from "../lib/load-public";
import type { GateReport, Slate } from "../lib/schema";
import { PicksBoard } from "./picks-board";

type LoadState =
  | { kind: "loading" }
  | { kind: "ready"; slate: Slate; gate: GateReport }
  | { kind: "error" };

export function PicksPage(): ReactElement {
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    let alive = true;
    void Promise.all([loadLatestSlate(), loadGate()])
      .then(([slate, gate]) => {
        if (alive) {
          setState({ kind: "ready", slate: slate.value, gate: gate.value });
        }
      })
      .catch(() => {
        if (alive) {
          setState({ kind: "error" });
        }
      });
    return () => {
      alive = false;
    };
  }, []);

  if (state.kind === "loading") {
    return <p className="loading">Loading picks…</p>;
  }
  if (state.kind === "error") {
    return <p className="loading">The published board could not be read.</p>;
  }
  return <PicksBoard slate={state.slate} gate={state.gate} />;
}
