"use client";

import type { ReactElement } from "react";

import { loadLatestSlate } from "../lib/load-public";
import { useLoad } from "../lib/use-load";
import { LoadNotice } from "./load-notice";
import { TodayBoard } from "./today-board";

const loadToday = () => loadLatestSlate();

export function TodayPage(): ReactElement {
  const { view, retry } = useLoad(loadToday);

  if (view.kind === "loading") {
    return <p className="loading">Loading tonight's board…</p>;
  }
  if (view.kind !== "ready") {
    return <LoadNotice problem={view.kind} onRetry={retry} />;
  }
  return <TodayBoard slate={view.value} />;
}
