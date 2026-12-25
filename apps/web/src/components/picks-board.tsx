"use client";

import { useState, type ReactElement } from "react";

import { OPEN_MARKET_IDS, openMarkets } from "../lib/board-rules";
import { MARKET_LABELS, POSITIONS } from "../lib/domain";
import {
  formatAsOf,
  formatEdge,
  formatLean,
  lineState,
  rankByAbsoluteEdge,
  resolveSnapshot,
} from "../lib/derive";
import { eventHref } from "../lib/paths";
import type { GateReport, MarketId, Position, Prop, Slate, SnapshotPoint } from "../lib/schema";
import { buildSlipItem, useSlip } from "../lib/slip";
import { SnapshotSwitcher } from "./snapshot-switcher";

type LeanFilter = "all" | "over" | "under";

function gateSentence(gate: GateReport): string {
  const closed = gate.cells.filter((cell) => !cell.passed).length;
  const cells = closed === 1 ? "1 gate cell is closed" : `${closed} gate cells are closed`;
  return `${cells}. Every market stays on this board.`;
}

function matches(prop: Prop, position: Position | "all", market: MarketId | "all", lean: LeanFilter, query: string): boolean {
  if (position !== "all" && prop.position !== position) {
    return false;
  }
  if (market !== "all" && prop.market !== market) {
    return false;
  }
  const state = lineState(prop);
  if (lean !== "all" && (state.kind !== "posted" || state.lean !== lean)) {
    return false;
  }
  const needle = query.trim().toLowerCase();
  if (needle.length > 0 && !`${prop.player} ${prop.team}`.toLowerCase().includes(needle)) {
    return false;
  }
  return true;
}

export function PicksBoard({ slate, gate }: { slate: Slate; gate: GateReport | null }): ReactElement {
  const slip = useSlip();
  const [point, setPoint] = useState<SnapshotPoint>("3h");
  const [position, setPosition] = useState<Position | "all">("all");
  const [lean, setLean] = useState<LeanFilter>("all");
  const [market, setMarket] = useState<MarketId | "all">("all");
  const [query, setQuery] = useState("");
  const resolved = resolveSnapshot(slate.props, point);
  const rows = rankByAbsoluteEdge(resolved.props).filter((prop) => matches(prop, position, market, lean, query));
  const markets = gate ? openMarkets(gate) : OPEN_MARKET_IDS;

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <p className="kicker kicker-soft">{formatAsOf(slate.as_of)}</p>
          <h1>Daily Picks</h1>
          <p className="muted">
            All 10 markets stay on the board, ranked by the absolute edge between the prediction and the median line.
          </p>
        </div>
        <SnapshotSwitcher value={point} onChange={setPoint} />
      </div>
      {gate ? <p className="gate-note">{gateSentence(gate)}</p> : null}
      <div className="filter-bar">
        <input
          className="search"
          type="search"
          aria-label="Search players"
          placeholder="Search players"
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
          }}
        />
        <div className="chip-row" role="group" aria-label="Position">
          <Chip pressed={position === "all"} onClick={() => setPosition("all")}>
            All
          </Chip>
          {POSITIONS.map((item) => (
            <Chip key={item} pressed={position === item} onClick={() => setPosition(item)}>
              {item}
            </Chip>
          ))}
        </div>
        <div className="chip-row" role="group" aria-label="Lean">
          <Chip pressed={lean === "all"} onClick={() => setLean("all")}>
            All
          </Chip>
          <Chip pressed={lean === "over"} onClick={() => setLean("over")}>
            Over
          </Chip>
          <Chip pressed={lean === "under"} onClick={() => setLean("under")}>
            Under
          </Chip>
        </div>
        <div className="chip-row" role="group" aria-label="Market">
          <Chip pressed={market === "all"} onClick={() => setMarket("all")}>
            All
          </Chip>
          {markets.map((id) => (
            <Chip key={id} pressed={market === id} onClick={() => setMarket(id)}>
              {MARKET_LABELS[id]}
            </Chip>
          ))}
        </div>
      </div>
      {resolved.props.length === 0 ? (
        <p className="empty">No picks posted for this snapshot yet.</p>
      ) : rows.length === 0 ? (
        <p className="empty">No picks match these filters.</p>
      ) : null}
      <div className="pick-list">
        {rows.map((prop, index) => {
          const state = lineState(prop);
          const label = MARKET_LABELS[prop.market];
          const game = slate.games.find((item) => item.game_id === prop.game_id);
          const saved = slip.has(prop.prop_id);
          const action = saved ? `Remove ${prop.player} ${label} from slip` : `Add ${prop.player} ${label} to slip`;
          return (
            <article key={prop.prop_id} className={saved ? "pick-row pick-saved" : "pick-row"} data-testid="pick-row">
              <div className="pick-player">
                <span className="rank-quiet">{String(index + 1).padStart(2, "0")}</span>
                <span className="team-badge">{prop.team}</span>
                <span>
                  <a href={eventHref(prop.game_id)}>{prop.player}</a>
                  <span className="pick-meta">
                    {prop.position}
                    {game ? ` · ${game.away_abbr} @ ${game.home_abbr} · ${game.tip_et}` : ""}
                  </span>
                </span>
              </div>
              <div className="pick-prop">
                {state.kind === "posted" ? (
                  <p>
                    {formatLean(state.lean)} {state.line.toFixed(1)} {label}
                  </p>
                ) : (
                  <p>Not yet posted · {label}</p>
                )}
                <p className="pick-facts">
                  Pred {prop.prediction.toFixed(1)}
                  {state.kind === "posted" ? ` · Line ${state.line.toFixed(1)} · Edge ${formatEdge(state.edge)}` : ""}
                  {` · L10 ${prop.l10_hits}/${prop.l10_n}`}
                </p>
              </div>
              <div className="pick-edge">
                {state.kind === "posted" ? (
                  <>
                    <span className={`big-edge-ink edge-${state.lean}`}>{formatEdge(state.edge)}</span>
                    <span className={`lean-pill lean-${state.lean}`}>{formatLean(state.lean)}</span>
                  </>
                ) : (
                  <span className="lean-pill lean-push">Not yet posted</span>
                )}
              </div>
              <button
                type="button"
                className={saved ? "slip-add slip-add-on" : "slip-add"}
                aria-pressed={saved}
                aria-label={action}
                onClick={() => {
                  const posted = state.kind === "posted" ? state : null;
                  slip.toggle(
                    buildSlipItem({
                      propId: prop.prop_id,
                      player: prop.player,
                      market: prop.market,
                      point: prop.snapshot_point,
                      prediction: prop.prediction,
                      team: prop.team,
                      gameId: prop.game_id,
                      line: posted ? posted.line : null,
                      edge: posted ? posted.edge : null,
                      lean: posted ? posted.lean : null,
                      matchup: game ? `${game.away_abbr} @ ${game.home_abbr}` : undefined,
                    }),
                  );
                }}
              >
                {saved ? "In slip" : "+ Slip"}
              </button>
            </article>
          );
        })}
      </div>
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
