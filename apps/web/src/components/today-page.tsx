"use client";

import { useEffect, useState, type ReactElement } from "react";

import { loadLatestSlate } from "../lib/load-public";
import type { Slate } from "../lib/schema";
import { TodayBoard } from "./today-board";

type LoadState = { kind: "loading" } | { kind: "ready"; value: Slate } | { kind: "error" };

export function TodayPage(): ReactElement {
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    let alive = true;
    void loadLatestSlate()
      .then((loaded) => {
        if (alive) {
          setState({ kind: "ready", value: loaded.value });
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
    return <p className="loading">Loading tonight's board…</p>;
  }
  if (state.kind === "error") {
    return <p className="loading">The published board could not be read.</p>;
  }
  return <TodayBoard slate={state.value} />;
}
