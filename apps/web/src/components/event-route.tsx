"use client";

import { useCallback, type ReactElement } from "react";
import { useSearchParams } from "next/navigation";

import { latestPoint } from "../lib/derive";
import { findSlateGame, readEventQuery } from "../lib/event-query";
import { loadBoard, loadGamePoint, loadGamelog, type LoadProblem, type Loaded } from "../lib/load-public";
import type { Game, GamePoint, Gamelog, GateReport, Slate } from "../lib/schema";
import { useLoad } from "../lib/use-load";
import { EventBoard } from "./event-board";
import { LoadNotice } from "./load-notice";
import { StateCard } from "./state-card";

type EventFiles = {
  slate: Slate;
  gate: GateReport | null;
  game: Game;
  prices: Loaded<GamePoint>;
  gamelogs: readonly Gamelog[];
};

type EventView = { kind: "missing" } | { kind: "ready"; files: EventFiles } | { kind: LoadProblem };

/** The slate has every read. The game file adds the sportsbook prices, so the page opens without it. */
async function loadEvent(gameId: string | null): Promise<EventView> {
  const loaded = await loadBoard();
  if (loaded.kind !== "ready") {
    return loaded;
  }
  const { slate, gate } = loaded.value;
  const found = findSlateGame(slate, gameId);
  if (found.kind === "missing") {
    return { kind: "missing" };
  }
  const { game } = found;
  const point = latestPoint(slate.props, game.game_id);
  const [prices, ...logs] = await Promise.all([
    point ? loadGamePoint(game.game_id, point) : ({ kind: "not-posted" } as const),
    loadGamelog(slate.date_et, game.away_abbr),
    loadGamelog(slate.date_et, game.home_abbr),
  ]);
  const gamelogs = logs.flatMap((log) => (log.kind === "ready" ? [log.value] : []));
  return { kind: "ready", files: { slate, gate, game, prices, gamelogs } };
}

export function EventRoute(): ReactElement {
  const { gameId, market, player } = readEventQuery(useSearchParams());
  const load = useCallback(() => loadEvent(gameId), [gameId]);
  const { view, retry } = useLoad(load);

  if (view.kind === "loading") {
    return <p className="loading">Loading event…</p>;
  }
  if (view.kind === "missing") {
    return (
      <StateCard
        title="This game isn't on the board"
        body="It may have already been played, or the link is out of date."
        action={
          <a className="pill-cta" href="/">
            See tonight's games
          </a>
        }
      />
    );
  }
  if (view.kind !== "ready") {
    return <LoadNotice problem={view.kind} onRetry={retry} />;
  }
  return <EventBoard {...view.files} initialMarket={market ?? "pts"} initialPlayer={player} />;
}
