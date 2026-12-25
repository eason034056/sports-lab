"use client";

import { useCallback, useEffect, useState, type ReactElement } from "react";
import { useSearchParams } from "next/navigation";

import { findSlateGame, readEventQuery } from "../lib/event-query";
import { loadBoard, loadGamePoint, loadGamelog, type LoadProblem, type Loaded } from "../lib/load-public";
import type { Game, GamePoint, Gamelog, GateReport, Slate, SnapshotPoint } from "../lib/schema";
import { useLoad } from "../lib/use-load";
import { EventBoard } from "./event-board";
import { LoadNotice } from "./load-notice";
import { StateCard } from "./state-card";

type EventShell = {
  slate: Slate;
  gate: GateReport | null;
  game: Game;
  gamelogs: readonly Gamelog[];
};

type EventView =
  | { kind: "missing" }
  | { kind: "ready"; shell: EventShell }
  | { kind: LoadProblem };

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
  const logs = await Promise.all([
    loadGamelog(slate.date_et, found.game.away_abbr),
    loadGamelog(slate.date_et, found.game.home_abbr),
  ]);
  const gamelogs = logs.flatMap((log) => (log.kind === "ready" ? [log.value] : []));
  return { kind: "ready", shell: { slate, gate, game: found.game, gamelogs } };
}

export function EventRoute(): ReactElement {
  const params = useSearchParams();
  const query = readEventQuery(params);
  const [point, setPoint] = useState<SnapshotPoint>(query.point ?? "3h");
  const load = useCallback(() => loadEvent(query.gameId), [query.gameId]);
  const { view, retry } = useLoad(load);
  const [gamePoint, setGamePoint] = useState<Loaded<GamePoint> | null>(null);

  useEffect(() => {
    if (view.kind !== "ready") {
      return;
    }
    let alive = true;
    setGamePoint(null);
    void loadGamePoint(view.shell.game.game_id, point)
      .catch((): Loaded<GamePoint> => ({ kind: "invalid" }))
      .then((loaded) => {
        if (alive) {
          setGamePoint(loaded);
        }
      });
    return () => {
      alive = false;
    };
  }, [view, point]);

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
  return (
    <EventBoard
      slate={view.shell.slate}
      gate={view.shell.gate}
      game={view.shell.game}
      point={point}
      onPoint={setPoint}
      gamePoint={gamePoint?.kind === "ready" ? gamePoint.value : null}
      problem={gamePoint && gamePoint.kind !== "ready" ? gamePoint.kind : null}
      gamelogs={view.shell.gamelogs}
      initialMarket={query.market ?? "pts"}
      initialPlayer={query.player}
    />
  );
}
