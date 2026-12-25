"use client";

import { useMemo, useRef, useState, type ReactElement, type ReactNode, type Ref } from "react";
import { flushSync } from "react-dom";
import { z } from "zod";

import {
  formatEdge,
  lastTenForSide,
  latestByGame,
  lineState,
  rankByStandardizedEdge,
  type Side,
} from "../lib/derive";
import { MARKET_LABELS, MARKET_SHORT_LABELS, MORE_MARKETS, POSITIONS, PRIMARY_MARKETS } from "../lib/domain";
import { eventHref } from "../lib/paths";
import { foldName } from "../lib/player-names";
import { readText, toRead } from "../lib/reads";
import { positionSchema, type Game, type GateReport, type MarketId, type Position, type Prop, type Slate } from "../lib/schema";
import { buildSlipItem, useSlip } from "../lib/slip";
import { BoardStamp } from "./board-stamp";
import { UnvalidatedTag } from "./unvalidated-tag";

const TOP_PICKS = 50;

const SIDES = { all: "All", over: "Over", under: "Under" } as const satisfies Record<Side | "all", string>;

type Filters = {
  side: Side | "all";
  market: MarketId | "all";
  position: Position | "all";
  query: string;
};

const positionFilterSchema = positionSchema.or(z.literal("all"));

const NO_FILTERS: Filters = { side: "all", market: "all", position: "all", query: "" };

function filterPicks(ranked: readonly Prop[], { side, market, position, query }: Filters): Prop[] {
  const typed = foldName(query);
  return ranked.filter(
    (prop) =>
      (side === "all" || toRead(prop)?.side === side) &&
      (market === "all" || prop.market === market) &&
      (position === "all" || prop.position === position) &&
      foldName(`${prop.player} ${prop.team}`).includes(typed),
  );
}

function propText(prop: Prop): string {
  const label = MARKET_LABELS[prop.market];
  const read = toRead(prop);
  if (read) {
    return readText(read, label);
  }
  return prop.line === null ? `No line yet · ${label}` : `No side at ${prop.line.toFixed(1)} ${label}`;
}

export function PicksBoard({ slate, gate }: { slate: Slate; gate: GateReport | null }): ReactElement {
  const [filters, setFilters] = useState(NO_FILTERS);
  const [showAll, setShowAll] = useState(false);
  const firstHidden = useRef<HTMLAnchorElement>(null);
  const ranked = useMemo(() => rankByStandardizedEdge(latestByGame(slate.props)), [slate]);
  const picks = filterPicks(ranked, filters);
  const shown = showAll ? picks : picks.slice(0, TOP_PICKS);

  function filterBy(change: Partial<Filters>): void {
    setFilters((current) => ({ ...current, ...change }));
    setShowAll(false);
  }

  function showEveryPick(): void {
    flushSync(() => setShowAll(true));
    firstHidden.current?.focus();
  }

  return (
    <div className="picks">
      <header className="picks-head">
        <div className="picks-intro">
          <BoardStamp slate={slate} />
          <h1>Daily Picks</h1>
          <p className="picks-lead">Every prop on the board. Bigger edges on steadier stats rank first.</p>
        </div>
        <p className="picks-count" role="status">
          <b>{picks.length.toLocaleString("en-US")}</b> {picks.length === 1 ? "pick" : "picks"}
        </p>
      </header>
      <PickFilters filters={filters} onChange={filterBy} />
      {picks.length === 0 ? (
        <p className="picks-empty">
          {ranked.length === 0
            ? "No picks posted yet. Check back closer to tip-off."
            : "No picks match these filters."}
        </p>
      ) : (
        <ol className="pick-list">
          {shown.map((prop, index) => (
            <PickRow
              key={prop.prop_id}
              prop={prop}
              rank={index + 1}
              game={slate.games.find((game) => game.game_id === prop.game_id)}
              gate={gate}
              linkRef={index === TOP_PICKS ? firstHidden : undefined}
            />
          ))}
        </ol>
      )}
      {shown.length < picks.length ? (
        <button type="button" className="show-all" onClick={showEveryPick}>
          {`Show all ${picks.length.toLocaleString("en-US")} picks`}
        </button>
      ) : null}
      <p className="picks-note">
        Lines are the median across sportsbooks. Proj is our projection. L10 counts the last ten games that landed on the
        same side.
        {gate?.cells.some((cell) => !cell.passed) ? (
          <>
            {" "}
            Unvalidated means the market has not passed our backtest at this snapshot. <a href="/method/">How we test</a>
          </>
        ) : null}
      </p>
    </div>
  );
}

function PickFilters({
  filters,
  onChange,
}: {
  filters: Filters;
  onChange: (change: Partial<Filters>) => void;
}): ReactElement {
  const [showMore, setShowMore] = useState(false);
  const markets = [...PRIMARY_MARKETS, ...MORE_MARKETS.filter((id) => showMore || id === filters.market)];
  return (
    <div className="pick-filters">
      <div className="pick-chips" role="group" aria-label="Side">
        {(Object.keys(SIDES) as (keyof typeof SIDES)[]).map((side) => (
          <Chip key={side} pressed={filters.side === side} onClick={() => onChange({ side })}>
            {SIDES[side]}
          </Chip>
        ))}
      </div>
      <div className="pick-chips pick-markets" role="group" aria-label="Market">
        <Chip pressed={filters.market === "all"} onClick={() => onChange({ market: "all" })}>
          ALL
        </Chip>
        {markets.map((market) => (
          <Chip key={market} pressed={filters.market === market} onClick={() => onChange({ market })}>
            {MARKET_SHORT_LABELS[market]}
          </Chip>
        ))}
        <button type="button" className="chip" aria-expanded={showMore} onClick={() => setShowMore(!showMore)}>
          {showMore ? "Less" : "More"}
        </button>
      </div>
      <div className="pick-find">
        <input
          type="search"
          aria-label="Search players"
          placeholder="Search players"
          value={filters.query}
          onChange={(event) => onChange({ query: event.target.value })}
        />
        <select
          aria-label="Position"
          value={filters.position}
          onChange={(event) => onChange({ position: positionFilterSchema.parse(event.target.value) })}
        >
          <option value="all">All positions</option>
          {POSITIONS.map((position) => (
            <option key={position}>{position}</option>
          ))}
        </select>
      </div>
    </div>
  );
}

function PickRow({
  prop,
  rank,
  game,
  gate,
  linkRef,
}: {
  prop: Prop;
  rank: number;
  game: Game | undefined;
  gate: GateReport | null;
  linkRef: Ref<HTMLAnchorElement> | undefined;
}): ReactElement {
  const slip = useSlip();
  const saved = slip.has(prop.prop_id);
  const state = lineState(prop);
  const read = toRead(prop);
  const lastTen = read ? lastTenForSide(prop, read.side) : null;
  const text = propText(prop);
  return (
    <li className={saved ? "pick-row pick-saved" : "pick-row"} data-testid="pick-row">
      <div className="pick-who">
        <span className="pick-rank">{String(rank).padStart(2, "0")}</span>
        <span className="team-badge">{prop.team}</span>
        <div className="pick-name">
          <a ref={linkRef} href={eventHref(prop.game_id, prop)} aria-label={`${prop.player}, ${text}`}>
            {prop.player}
          </a>
          {game ? <p className="pick-game">{`${game.away_abbr} @ ${game.home_abbr} · ${game.tip_et}`}</p> : null}
        </div>
      </div>
      <div className="pick-what">
        <p className="pick-text">{text}</p>
        <div className="pick-tags">
          {lastTen ? <span className="tag">{`L10 ${lastTen.hits}/${lastTen.n}`}</span> : null}
          <span className="tag">{`Proj ${prop.prediction.toFixed(1)}`}</span>
          <UnvalidatedTag gate={gate} market={prop.market} point={prop.snapshot_point} />
        </div>
      </div>
      {state.kind === "posted" ? (
        <p className="pick-edge">
          <span>Edge</span> <b>{formatEdge(state.edge)}</b>
        </p>
      ) : null}
      {read || saved ? (
        <button
          type="button"
          className={saved ? "slip-add slip-add-on" : "slip-add"}
          aria-label={
            saved
              ? `In slip: remove ${prop.player} ${MARKET_LABELS[prop.market]}`
              : `Add ${prop.player} ${MARKET_LABELS[prop.market]} to slip`
          }
          onClick={() =>
            slip.toggle(
              buildSlipItem({
                propId: prop.prop_id,
                player: prop.player,
                market: prop.market,
                point: prop.snapshot_point,
                prediction: prop.prediction,
                team: prop.team,
                gameId: prop.game_id,
                line: read?.line ?? null,
                edge: read?.edge ?? null,
                lean: read?.side ?? null,
                matchup: game ? `${game.away_abbr} @ ${game.home_abbr}` : undefined,
              }),
            )
          }
        >
          {saved ? "✓ In slip" : "+ Slip"}
        </button>
      ) : null}
    </li>
  );
}

function Chip({
  pressed,
  onClick,
  children,
}: {
  pressed: boolean;
  onClick: () => void;
  children: ReactNode;
}): ReactElement {
  return (
    <button type="button" className={pressed ? "chip chip-on" : "chip"} aria-pressed={pressed} onClick={onClick}>
      {children}
    </button>
  );
}
