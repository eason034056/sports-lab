"use client";

import { useEffect, useState, type ReactElement } from "react";
import { useSearchParams } from "next/navigation";

import { findSlateGame, readEventQuery } from "../lib/event-query";
import { loadGamePoint, loadGamelog, loadLatestSlate, type LoadProblem, type Loaded } from "../lib/load-public";
import type { Game, GamePoint, Gamelog, Slate, SnapshotPoint } from "../lib/schema";
import { EventBoard } from "./event-board";
import { LoadNotice } from "./load-notice";

type EventShell = {
  slate: Slate;
  game: Game;
  gamelogs: readonly Gamelog[];
};

type EventView =
  | { kind: "loading" }
  | { kind: "missing"; gameId: string }
  | { kind: "ready"; shell: EventShell }
  | { kind: LoadProblem };

async function loadEvent(gameId: string | null): Promise<EventView> {
  const loaded = await loadLatestSlate();
  if (loaded.kind !== "ready") {
    return loaded;
  }
  const slate = loaded.value;
  const found = findSlateGame(slate, gameId);
  if (found.kind === "missing") {
    return found;
  }
  const logs = await Promise.all([
    loadGamelog(slate.date_et, found.game.away_abbr),
    loadGamelog(slate.date_et, found.game.home_abbr),
  ]);
  const gamelogs = logs.flatMap((log) => (log.kind === "ready" ? [log.value] : []));
  return { kind: "ready", shell: { slate, game: found.game, gamelogs } };
}

export function EventRoute(): ReactElement {
  const params = useSearchParams();
  const query = readEventQuery(params);
  const [point, setPoint] = useState<SnapshotPoint>(query.point ?? "3h");
  const [view, setView] = useState<EventView>({ kind: "loading" });
  const [gamePoint, setGamePoint] = useState<Loaded<GamePoint> | null>(null);

  useEffect(() => {
    let alive = true;
    setView({ kind: "loading" });
    void loadEvent(query.gameId)
      .catch((): EventView => ({ kind: "invalid" }))
      .then((next) => {
        if (alive) {
          setView(next);
        }
      });
    return () => {
      alive = false;
    };
  }, [query.gameId]);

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
    return <MissingGame gameId={view.gameId} />;
  }
  if (view.kind !== "ready") {
    return <LoadNotice problem={view.kind} />;
  }
  return (
    <EventBoard
      slate={view.shell.slate}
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

function MissingGame({ gameId }: { gameId: string }): ReactElement {
  return (
    <section className="placeholder">
      <a className="text-link" href="/">
        ← All games
      </a>
      <h1>Game not on the slate</h1>
      <p>No game matches {gameId}.</p>
    </section>
  );
}
