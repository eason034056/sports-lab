"use client";

import { useMemo, useRef, useState, type ReactElement, type Ref } from "react";
import { flushSync } from "react-dom";
import { z } from "zod";

import { formatEdge, lastTenForSide, latestByGame, lineState, type Side } from "../lib/derive";
import { MARKET_LABELS, POSITIONS } from "../lib/domain";
import { eventHref } from "../lib/paths";
import { foldName } from "../lib/player-names";
import { rankedReads, readText, type Read } from "../lib/reads";
import { positionSchema, type Game, type GateReport, type MarketId, type Position, type Slate } from "../lib/schema";
import { useSlip } from "../lib/slip";
import { sideOf, slipItem } from "../lib/slip-types";
import { BoardStamp } from "./board-stamp";
import { Chip, MarketChips } from "./chips";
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

const NO_LINES_YET = "No picks yet. They appear once sportsbooks post lines.";
const ALL_PUSHES = "No picks right now. Every posted line matches our projection, so there is no side to take.";
const SOME_LINES_MISSING =
  "No picks right now. Posted lines all match our projection, and some lines are not posted yet.";

function emptyBoardMessage(slate: Slate): string {
  const kinds = latestByGame(slate.props).map((prop) => lineState(prop).kind);
  const posted = kinds.includes("posted");
  const unposted = kinds.includes("unposted");
  if (posted && unposted) {
    return SOME_LINES_MISSING;
  }
  return posted ? ALL_PUSHES : NO_LINES_YET;
}

function searchFindsNoRead(reads: readonly Read[], query: string): boolean {
  return foldName(query) !== "" && filterPicks(reads, { ...NO_FILTERS, query }).length === 0;
}

function filterPicks(reads: readonly Read[], { side, market, position, query }: Filters): Read[] {
  const typed = foldName(query);
  return reads.filter(
    ({ prop, side: lean }) =>
      (side === "all" || lean === side) &&
      (market === "all" || prop.market === market) &&
      (position === "all" || prop.position === position) &&
      foldName(`${prop.player} ${prop.team}`).includes(typed),
  );
}

export function PicksBoard({ slate, gate }: { slate: Slate; gate: GateReport | null }): ReactElement {
  const [filters, setFilters] = useState(NO_FILTERS);
  const [showAll, setShowAll] = useState(false);
  const firstHidden = useRef<HTMLAnchorElement>(null);
  const reads = useMemo(() => rankedReads(slate), [slate]);
  const picks = filterPicks(reads, filters);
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
          <p className="picks-lead">Every prop where we lean over or under. Bigger edges on steadier stats rank first.</p>
        </div>
        <p className="picks-count" role="status">
          <b>{picks.length.toLocaleString("en-US")}</b> {picks.length === 1 ? "pick" : "picks"}
        </p>
      </header>
      <PickFilters filters={filters} onChange={filterBy} />
      {picks.length === 0 ? (
        <div className="picks-empty">
          {reads.length === 0 ? (
            <p>{emptyBoardMessage(slate)}</p>
          ) : (
            <>
              <p>No picks match these filters.</p>
              {searchFindsNoRead(reads, filters.query) ? (
                <p className="picks-empty-hint">
                  A player without a line or without a side is not listed here. Open the game from{" "}
                  <a href="/">Today</a>.
                </p>
              ) : null}
            </>
          )}
        </div>
      ) : (
        <ol className="pick-list">
          {shown.map((read, index) => (
            <PickRow
              key={read.prop.prop_id}
              read={read}
              rank={index + 1}
              game={slate.games.find((game) => game.game_id === read.prop.game_id)}
              dateEt={slate.date_et}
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
        <MarketChips value={filters.market} onChange={(market) => onChange({ market })} />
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
  read,
  rank,
  game,
  dateEt,
  gate,
  linkRef,
}: {
  read: Read;
  rank: number;
  game: Game | undefined;
  dateEt: string;
  gate: GateReport | null;
  linkRef: Ref<HTMLAnchorElement> | undefined;
}): ReactElement {
  const { prop, side, edge } = read;
  const slip = useSlip();
  const saved = slip.find(prop.prop_id);
  const otherSide = saved?.lean && sideOf(saved.lean) !== side ? saved.lean : null;
  const who = `${prop.player} ${MARKET_LABELS[prop.market]}`;
  const lastTen = lastTenForSide(prop, side);
  const text = readText(read, MARKET_LABELS[prop.market]);
  return (
    <li className={saved ? "pick-row pick-saved" : "pick-row"} data-testid="pick-row">
      <div className="pick-who">
        <span className="pick-rank">{String(rank).padStart(2, "0")}</span>
        <span className="team-badge">{prop.team}</span>
        <div className="pick-name">
          <a ref={linkRef} href={eventHref(prop.game_id, prop, "picks")} aria-label={`${prop.player}, ${text}`}>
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
      <p className="pick-edge">
        <span>Edge</span> <b>{formatEdge(edge)}</b>
      </p>
      {saved ? (
        <button
          type="button"
          className="slip-add slip-add-on"
          aria-label={`${otherSide ? `${otherSide} in slip` : "In slip"}: remove ${who}`}
          onClick={() => slip.remove(prop.prop_id)}
        >
          {`✓ ${otherSide ?? "In slip"}`}
        </button>
      ) : (
        <button
          type="button"
          className="slip-add"
          aria-label={`Add ${who} to slip`}
          onClick={() => slip.save(slipItem(read, side, game, dateEt))}
        >
          + Slip
        </button>
      )}
    </li>
  );
}
