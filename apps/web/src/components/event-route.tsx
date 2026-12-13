"use client";

import { useEffect, useState, type ReactElement } from "react";
import { useSearchParams } from "next/navigation";

import { findSlateGame, readEventQuery } from "../lib/event-query";
import { loadGamePoint, loadGamelog, loadLatestSlate } from "../lib/load-public";
import type { Game, GamePoint, Gamelog, Slate, SnapshotPoint } from "../lib/schema";
import { EventBoard } from "./event-board";

type EventShell = {
  slate: Slate;
  game: Game;
  gamelogs: readonly Gamelog[];
};

export function EventRoute(): ReactElement {
  const params = useSearchParams();
  const query = readEventQuery(params);
  const [point, setPoint] = useState<SnapshotPoint>(query.point ?? "3h");
  const [shell, setShell] = useState<EventShell | null>(null);
  const [gamePoint, setGamePoint] = useState<GamePoint | null>(null);
  const [view, setView] = useState<"loading" | "missing" | "error" | "ready">("loading");
  const [missingId, setMissingId] = useState("");

  useEffect(() => {
    let alive = true;
    setView("loading");
    setShell(null);
    setGamePoint(null);
    void loadLatestSlate()
      .then(async (loaded) => {
        const found = findSlateGame(loaded.value, query.gameId);
        if (!alive) {
          return;
        }
        if (found.kind === "missing") {
          setMissingId(found.gameId);
          setView("missing");
          return;
        }
        const [away, home] = await Promise.all([
          loadGamelog(loaded.value.date_et, found.game.away_abbr),
          loadGamelog(loaded.value.date_et, found.game.home_abbr),
        ]);
        if (!alive) {
          return;
        }
        setShell({ slate: loaded.value, game: found.game, gamelogs: [away.value, home.value] });
        setView("ready");
      })
      .catch(() => {
        if (alive) {
          setView("error");
        }
      });
    return () => {
      alive = false;
    };
  }, [query.gameId]);

  useEffect(() => {
    if (view !== "ready" || !shell) {
      return;
    }
    let alive = true;
    setGamePoint(null);
    void loadGamePoint(shell.game.game_id, point)
      .then((loaded) => {
        if (alive) {
          setGamePoint(loaded.value);
        }
      })
      .catch(() => {
        if (alive) {
          setView("error");
        }
      });
    return () => {
      alive = false;
    };
  }, [view, shell, point]);

  if (view === "missing") {
    return <MissingGame gameId={missingId} />;
  }
  if (view === "error") {
    return <p className="loading">The published event could not be read.</p>;
  }
  if (view !== "ready" || !shell) {
    return <p className="loading">Loading event…</p>;
  }
  return (
    <EventBoard
      slate={shell.slate}
      game={shell.game}
      point={point}
      onPoint={setPoint}
      gamePoint={gamePoint}
      gamelogs={shell.gamelogs}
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
