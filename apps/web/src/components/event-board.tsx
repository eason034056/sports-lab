"use client";

import { useEffect, useState, type ReactElement, type ReactNode } from "react";

import { OPEN_MARKET_IDS } from "../lib/board-rules";
import { MARKET_LABELS } from "../lib/domain";
import { formatAsOf, formatEdge, formatEventDate, formatLean, lineState, rankByAbsoluteEdge } from "../lib/derive";
import { renderedSnapshotPoint, staleSnapshotCopy } from "../lib/event-query";
import { formatHitRate } from "../lib/game-log";
import type { LoadProblem } from "../lib/load-public";
import { formatAmericanOdds } from "../lib/odds";
import type { Game, GamePoint, GameProp, Gamelog, GateReport, MarketId, Slate, SnapshotPoint } from "../lib/schema";
import { buildSlipItem, useSlip } from "../lib/slip";
import { StatusTag } from "./board-stamp";
import { EventGameLog } from "./event-game-log";
import { SnapshotSwitcher } from "./snapshot-switcher";
import { UnvalidatedTag } from "./unvalidated-tag";

const EVENT_TABS = [
  { id: "read", label: "Our Read" },
  { id: "log", label: "Game Log" },
  { id: "odds", label: "Odds" },
] as const;

type EventTab = (typeof EVENT_TABS)[number]["id"];

export function EventBoard({
  slate,
  gate = null,
  game,
  point,
  onPoint,
  gamePoint,
  problem = null,
  gamelogs,
  initialMarket,
  initialPlayer,
}: {
  slate: Slate;
  gate?: GateReport | null;
  game: Game;
  point: SnapshotPoint;
  onPoint: (point: SnapshotPoint) => void;
  gamePoint: GamePoint | null;
  problem?: LoadProblem | null;
  gamelogs: readonly Gamelog[];
  initialMarket: MarketId;
  initialPlayer: string | null;
}): ReactElement {
  const slip = useSlip();
  const [market, setMarket] = useState<MarketId>(initialMarket);
  const [playerName, setPlayerName] = useState<string | null>(initialPlayer);
  const [tab, setTab] = useState<EventTab>("read");
  const aligned = gamePoint && gamePoint.snapshot_point === point ? gamePoint : null;
  const rows = aligned ? rankByAbsoluteEdge(aligned.props.filter((prop) => prop.market === market)) : [];
  const selected = rows.find((prop) => prop.player === playerName) ?? rows[0] ?? null;
  const banner = aligned ? staleSnapshotCopy(point, aligned) : null;
  const selectedId = selected?.prop_id ?? null;
  const selectedLine = selected?.line ?? null;

  useEffect(() => {
    if (selectedId === null || selectedLine !== null) {
      return;
    }
    slip.remove(selectedId);
  }, [selectedId, selectedLine, slip]);

  return (
    <div className="stack event-shell">
      <a className="text-link" href="/">
        ← All games
      </a>
      {aligned?.sample ? (
        <p className="sample-banner">Sample data. These reads are synthetic until a live snapshot is published.</p>
      ) : null}
      {banner ? (
        <p className="stale-banner" role="status">
          {banner}
        </p>
      ) : null}
      <EventHeader slate={slate} game={game} point={point} onPoint={onPoint} />
      {aligned ? <p className="event-as-of">{formatAsOf(aligned.as_of)}</p> : null}
      <div className="event-market">
        <p className="eyebrow">Market</p>
        <div className="chip-row" role="group" aria-label="Market">
          {OPEN_MARKET_IDS.map((id) => (
            <Chip key={id} pressed={market === id} onClick={() => setMarket(id)}>
              {MARKET_LABELS[id]}
            </Chip>
          ))}
        </div>
      </div>
      {!aligned || !selected ? (
        <SnapshotNotice problem={aligned ? "not-posted" : problem} />
      ) : (
        <div className="event-layout">
          <aside className="player-rail" aria-label="Players in this game">
            {rows.map((prop) => (
              <PlayerButton
                key={prop.prop_id}
                prop={prop}
                pressed={prop.player === selected.player}
                onSelect={() => setPlayerName(prop.player)}
              />
            ))}
          </aside>
          <div className="event-main">
            <div className="event-tabs" role="tablist" aria-label="Event sections">
              {EVENT_TABS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className="event-tab"
                  id={`event-tab-${item.id}`}
                  role="tab"
                  aria-selected={tab === item.id}
                  aria-controls={`event-panel-${item.id}`}
                  onClick={() => setTab(item.id)}
                >
                  {item.label}
                </button>
              ))}
            </div>
            <div
              className="event-panel"
              role="tabpanel"
              id={`event-panel-${tab}`}
              aria-labelledby={`event-tab-${tab}`}
              data-testid={`event-${tab}`}
            >
              {tab === "read" ? (
                <ReadPanel game={game} gate={gate} prop={selected} point={renderedSnapshotPoint(point, aligned)} />
              ) : null}
              {tab === "log" ? (
                <EventGameLog
                  key={selected.player}
                  roster={gamelogs.find((log) => log.team === selected.team)?.players ?? []}
                  player={selected.player}
                  market={selected.market}
                  line={selected.line}
                  prediction={selected.prediction}
                  opponent={opponentFor(game, selected.team)}
                />
              ) : null}
              {tab === "odds" ? <OddsPanel prop={selected} /> : null}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function SnapshotNotice({ problem }: { problem: LoadProblem | null }): ReactElement {
  if (problem === null) {
    return <p className="loading">Loading snapshot…</p>;
  }
  if (problem === "not-posted") {
    return <p className="empty">No picks posted for this snapshot yet.</p>;
  }
  return <p className="empty">This snapshot did not load. Reload the page to try again.</p>;
}

function EventHeader({
  slate,
  game,
  point,
  onPoint,
}: {
  slate: Slate;
  game: Game;
  point: SnapshotPoint;
  onPoint: (point: SnapshotPoint) => void;
}): ReactElement {
  return (
    <section className="event-header">
      <div className="event-kicker-row">
        <div className="board-stamp">
          <p className="event-kicker">{formatEventDate(slate.date_et)}</p>
          <StatusTag slate={slate} game={game} />
        </div>
        <SnapshotSwitcher value={point} onChange={onPoint} />
      </div>
      <div className="event-matchup">
        <MatchSide abbr={game.away_abbr} name={game.away_name} role="Away" />
        <span className="tip">{formatTip(game.tip_et)}</span>
        <MatchSide abbr={game.home_abbr} name={game.home_name} role="Home" align="end" />
      </div>
    </section>
  );
}

function ReadPanel({
  game,
  gate,
  prop,
  point,
}: {
  game: Game;
  gate: GateReport | null;
  prop: GameProp;
  point: SnapshotPoint;
}): ReactElement {
  const slip = useSlip();
  const state = lineState(prop);
  const saved = state.kind === "posted" && slip.has(prop.prop_id);
  const label = MARKET_LABELS[prop.market];
  return (
    <div className="event-read">
      <p className="event-kicker">
        {prop.team} · {prop.position} · {label} · {point}
      </p>
      <h1>{prop.player}</h1>
      <UnvalidatedTag gate={gate} market={prop.market} point={point} />
      <p className="event-prediction">{prop.prediction.toFixed(1)}</p>
      <div className="event-facts">
        <Fact label="Line" value={state.kind === "posted" ? state.line.toFixed(1) : "Not yet posted"} />
        <Fact label="Edge" value={state.kind === "posted" ? formatEdge(state.edge) : "Not yet posted"} />
        <Fact label="Lean" value={<LeanBadge prop={prop} />} />
        <Fact label="L10" value={formatHitRate(prop.l10_hits, prop.l10_n)} />
      </div>
      <button
        type="button"
        className={saved ? "slip-add slip-add-on" : "slip-add"}
        disabled={state.kind === "unposted"}
        aria-pressed={state.kind === "posted" ? saved : undefined}
        aria-label={
          state.kind === "unposted"
            ? `${prop.player} line is not posted`
            : saved
              ? `Remove ${prop.player} from bet slip`
              : `Add ${prop.player} to bet slip`
        }
        onClick={() => {
          if (state.kind !== "posted") {
            return;
          }
          slip.toggle(
            buildSlipItem({
              propId: prop.prop_id,
              player: prop.player,
              market: prop.market,
              point,
              prediction: prop.prediction,
              team: prop.team,
              gameId: prop.game_id,
              line: state.line,
              edge: state.edge,
              lean: state.lean,
              matchup: `${game.away_abbr} @ ${game.home_abbr}`,
            }),
          );
        }}
      >
        {state.kind === "unposted" ? "Not yet posted" : saved ? "In slip" : "Add to Bet Slip"}
      </button>
    </div>
  );
}

function OddsPanel({ prop }: { prop: GameProp }): ReactElement {
  const state = lineState(prop);
  if (state.kind === "unposted" || prop.books.length === 0) {
    return <p className="empty">No sportsbook odds posted for this line yet.</p>;
  }
  return (
    <div className="event-odds">
      <p className="event-median">Median line {state.line.toFixed(1)}</p>
      <div className="log-table-wrap">
        <table className="log-table">
          <thead>
            <tr>
              <th>Book</th>
              <th>Line</th>
              <th>Over</th>
              <th>Under</th>
            </tr>
          </thead>
          <tbody>
            {prop.books.map((book, index) => (
              <tr key={`${book.bookmaker}-${index}`}>
                <td>{book.bookmaker}</td>
                <td>{book.line === null ? "Not yet posted" : book.line.toFixed(1)}</td>
                <td>{formatAmericanOdds(book.over_odds)}</td>
                <td>{formatAmericanOdds(book.under_odds)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function PlayerButton({
  prop,
  pressed,
  onSelect,
}: {
  prop: GameProp;
  pressed: boolean;
  onSelect: () => void;
}): ReactElement {
  const state = lineState(prop);
  return (
    <button
      type="button"
      className={pressed ? "player-card player-card-on" : "player-card"}
      aria-pressed={pressed}
      onClick={onSelect}
    >
      <span className="player-card-name">{prop.player}</span>
      <span className="player-card-meta">
        {prop.team} · {prop.position}
      </span>
      <span>{state.kind === "posted" ? state.line.toFixed(1) : "Not yet posted"}</span>
      {state.kind === "posted" ? (
        <span className={`edge-badge edge-${state.lean}`}>{formatEdge(state.edge)}</span>
      ) : (
        <span className="edge-badge edge-push">Not yet posted</span>
      )}
    </button>
  );
}

function LeanBadge({ prop }: { prop: GameProp }): ReactElement {
  const state = lineState(prop);
  if (state.kind === "unposted") {
    return <span className="lean-pill lean-push">Not yet posted</span>;
  }
  return <span className={`lean-pill lean-${state.lean}`}>{formatLean(state.lean)}</span>;
}

function Fact({ label, value }: { label: string; value: ReactNode }): ReactElement {
  return (
    <div className="log-stat">
      <p className="eyebrow">{label}</p>
      <p className="log-stat-value">{value}</p>
    </div>
  );
}

function MatchSide({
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
    <div className={align === "end" ? "team team-end event-side" : "team event-side"}>
      <span className="team-badge">{abbr}</span>
      <span className="team-copy">
        <span className="team-name">{name}</span>
        <span className="team-role">{role}</span>
      </span>
    </div>
  );
}

function Chip({
  pressed,
  onClick,
  children,
}: {
  pressed: boolean;
  onClick: () => void;
  children: string;
}): ReactElement {
  return (
    <button type="button" className={pressed ? "chip chip-on" : "chip"} aria-pressed={pressed} onClick={onClick}>
      {children}
    </button>
  );
}

function opponentFor(game: Game, team: string): string {
  if (team === game.away_abbr) {
    return game.home_abbr;
  }
  return game.away_abbr;
}

function formatTip(tip: string): string {
  return tip.includes("ET") ? tip : `${tip} ET`;
}
