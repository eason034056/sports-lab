"use client";

import { useState, type ReactElement } from "react";

import { boardStatus } from "../lib/board-status";
import { formatEventDate, formatSlateKicker, formatUpdated } from "../lib/derive";
import type { Game, Slate } from "../lib/schema";

const TAG_LABELS = { delayed: "Delayed", past: "Past slate" } as const;
const NO_BREAK_SPACE = "\u00a0";

/** When the board is from, when it was updated, and whether it is behind. */
export function BoardStamp({ slate, showGames = false }: { slate: Slate; showGames?: boolean }): ReactElement {
  const date = showGames ? formatSlateKicker(slate.date_et, slate.games.length) : formatEventDate(slate.date_et);
  const updated = `UPDATED ${formatUpdated(slate.as_of)}`.replaceAll(" ", NO_BREAK_SPACE);
  return (
    <div className="board-stamp">
      <p className="kicker">{`${date} · ${updated}`}</p>
      <StatusTag slate={slate} />
    </div>
  );
}

export function StatusTag({ slate, game }: { slate: Slate; game?: Game }): ReactElement | null {
  const [openedAt] = useState(() => new Date());
  const status = boardStatus(slate, openedAt, game ? [game] : slate.games);
  if (status === "current") {
    return null;
  }
  return <span className={`status-tag status-${status}`}>{TAG_LABELS[status]}</span>;
}
