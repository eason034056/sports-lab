"use client";

import { useEffect, useState, type ReactElement } from "react";

import { loadLatestSlate, type Loaded } from "../lib/load-public";
import type { Slate } from "../lib/schema";
import { LoadNotice } from "./load-notice";
import { TodayBoard } from "./today-board";

type LoadState = { kind: "loading" } | Loaded<Slate>;

export function TodayPage(): ReactElement {
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    let alive = true;
    void loadLatestSlate()
      .then((loaded) => {
        if (alive) {
          setState(loaded);
        }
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
    return <p className="loading">Loading tonight's board…</p>;
  }
  if (state.kind !== "ready") {
    return <LoadNotice problem={state.kind} />;
  }
  return <TodayBoard slate={state.value} />;
}
