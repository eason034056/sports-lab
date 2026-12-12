"use client";

import { useState, type ReactElement } from "react";

import { MARKET_LABELS } from "../lib/domain";
import {
  formatAsOf,
  formatEdge,
  formatLean,
  formatSlateKicker,
  lineState,
  rankByAbsoluteEdge,
  resolveSnapshot,
} from "../lib/derive";
import { eventHref } from "../lib/paths";
import type { Game, Slate, SnapshotPoint } from "../lib/schema";
import { SnapshotSwitcher } from "./snapshot-switcher";

function openingPoint(slate: Slate): SnapshotPoint {
  if (slate.freshness.kind === "stale") {
    return slate.freshness.served_point;
  }
  return "3h";
}

function fallbackCopy(slate: Slate, requested: SnapshotPoint): string | null {
  const resolved = resolveSnapshot(slate.props, requested);
  if (resolved.kind === "fallback") {
    return `The ${resolved.requested} run missed. Showing the ${resolved.served} snapshot instead.`;
  }
  if (
    slate.freshness.kind === "stale" &&
    resolved.kind === "exact" &&
    resolved.point === slate.freshness.served_point
  ) {
    return `Stale fallback. ${slate.freshness.reason} Showing ${slate.freshness.served_point} from ${slate.freshness.served_date_et}.`;
  }
  return null;
}

function gameMatchup(games: readonly Game[], gameId: string): string {
  const game = games.find((item) => item.game_id === gameId);
  if (!game) {
    return gameId;
  }
  return `${game.away_abbr} @ ${game.home_abbr}`;
}

export function TodayBoard({ slate }: { slate: Slate }): ReactElement {
  const [point, setPoint] = useState<SnapshotPoint>(openingPoint(slate));
  const resolved = resolveSnapshot(slate.props, point);
  const ranked = rankByAbsoluteEdge(resolved.props);
  const top = ranked.slice(0, 3);
  const banner = fallbackCopy(slate, point);

  return (
    <div className="stack">
      {slate.sample ? (
        <p className="sample-banner">Sample board. These reads are synthetic until a live slate is published.</p>
      ) : null}
      {banner ? (
        <p className="stale-banner" role="status">
          {banner}
        </p>
      ) : null}
      <section className="hero">
        <div className="hero-copy">
          <p className="kicker">{formatSlateKicker(slate.date_et, slate.games.length)}</p>
          <h1>Tonight's best reads</h1>
          <p className="hero-note">
            Each card shows a predicted stat, the median line, and the edge between them. The largest absolute edges
            come first.
          </p>
          <p className="as-of">{formatAsOf(slate.as_of)}</p>
        </div>
        <div className="hero-actions">
          <SnapshotSwitcher value={point} onChange={setPoint} />
          <a className="button-accent" href="/picks/">
            All props
          </a>
        </div>
        <div className="top-grid">
          {top.map((prop, index) => {
            const state = lineState(prop);
            const label = MARKET_LABELS[prop.market];
            return (
              <a key={prop.prop_id} className="top-read" href={eventHref(prop.game_id)}>
                <article data-testid="top-read">
                  <div className="top-read-head">
                    <span className="rank">#{index + 1}</span>
                    {state.kind === "posted" ? (
                      <span className={`lean-pill lean-${state.lean}`}>{formatLean(state.lean)}</span>
                    ) : (
                      <span className="lean-pill lean-push">Not yet posted</span>
                    )}
                  </div>
                  <h2>{prop.player}</h2>
                  <p className="muted-on-brand">{gameMatchup(slate.games, prop.game_id)}</p>
                  {state.kind === "posted" ? (
                    <div className="top-read-foot">
                      <p>
                        {formatLean(state.lean)} {state.line.toFixed(1)} {label}
                      </p>
                      <p className="big-edge">{formatEdge(state.edge)}</p>
                    </div>
                  ) : (
                    <p>Not yet posted</p>
                  )}
                  <p className="fine-on-brand">
                    Pred {prop.prediction.toFixed(1)} · L10 {prop.l10_hits}/{prop.l10_n}
                  </p>
                </article>
              </a>
            );
          })}
        </div>
      </section>
      <section className="stack">
        <div className="section-head">
          <h2>Games</h2>
          <p className="muted">Open a game to see the matchup.</p>
        </div>
        <div className="game-grid">
          {slate.games.map((game) => {
            const reads = rankByAbsoluteEdge(resolved.props.filter((prop) => prop.game_id === game.game_id));
            const best = reads[0];
            const state = best ? lineState(best) : null;
            return (
              <a
                key={game.game_id}
                className="game-card"
                href={eventHref(game.game_id)}
                aria-label={`${game.away_name} at ${game.home_name}`}
              >
                <div className="matchup">
                  <TeamSide abbr={game.away_abbr} name={game.away_name} role="Away" />
                  <span className="tip">{game.tip_et}</span>
                  <TeamSide abbr={game.home_abbr} name={game.home_name} role="Home" align="end" />
                </div>
                <div className="game-read">
                  <div>
                    <p className="eyebrow">Top read</p>
                    {best && state?.kind === "posted" ? (
                      <p className="read-line">
                        {best.player} {formatLean(state.lean)} {state.line.toFixed(1)} {MARKET_LABELS[best.market]}
                      </p>
                    ) : (
                      <p className="read-line">{best ? `${best.player} · Not yet posted` : "Not yet posted"}</p>
                    )}
                  </div>
                  {state?.kind === "posted" ? (
                    <span className={`edge-badge edge-${state.lean}`}>{formatEdge(state.edge)}</span>
                  ) : (
                    <span className="edge-badge edge-push">Not yet posted</span>
                  )}
                </div>
              </a>
            );
          })}
        </div>
      </section>
    </div>
  );
}

function TeamSide({
  abbr,
  name,
  role,
  align = "start",
}: {
  abbr: string;
  name: string;
  role: string;
  align?: "start" | "end";
}): ReactElement {
  return (
    <div className={align === "end" ? "team team-end" : "team"}>
      <span className="team-badge">{abbr}</span>
      <span className="team-copy">
        <span className="team-name">{name}</span>
        <span className="team-role">{role}</span>
      </span>
    </div>
  );
}
