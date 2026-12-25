import type { ReactElement } from "react";

import { formatEdge, lastTenForSide, latestByGame, rankByStandardizedEdge } from "../lib/derive";
import { MARKET_SHORT_LABELS } from "../lib/domain";
import { eventHref } from "../lib/paths";
import { lastName } from "../lib/player-names";
import { readText, toRead, type Read } from "../lib/reads";
import type { Game, GateReport, Slate } from "../lib/schema";
import { teamShortName } from "../lib/team-names";
import { BoardStamp } from "./board-stamp";
import { UnvalidatedTag } from "./unvalidated-tag";

const TOP_READS = 3;

/** Fewer recent games than this say too little to lead the page. */
const MIN_RECENT_GAMES = 5;

/** Points, PRA, and P+R move together, so one player could otherwise fill every card. */
function onePerPlayer(ranked: readonly Read[]): Read[] {
  const seen = new Set<string>();
  return ranked.filter(({ prop }) => {
    const player = `${prop.team} ${prop.player}`;
    const isFirst = !seen.has(player);
    seen.add(player);
    return isFirst;
  });
}

function shortText(read: Read): string {
  return readText(read, MARKET_SHORT_LABELS[read.prop.market]);
}

export function TodayBoard({ slate, gate = null }: { slate: Slate; gate?: GateReport | null }): ReactElement {
  const ranked = rankByStandardizedEdge(latestByGame(slate.props));
  const reads = ranked.map(toRead).filter((read) => read !== null);
  const top = onePerPlayer(reads.filter(({ prop }) => prop.l10_n >= MIN_RECENT_GAMES)).slice(0, TOP_READS);
  const pickCount = ranked.length > 0 ? `${ranked.length.toLocaleString("en-US")} ` : "";

  return (
    <div className="today">
      {slate.sample ? (
        <p className="sample-banner">Sample board. These reads are synthetic until a live slate is published.</p>
      ) : null}
      <section className="hero">
        <div className="hero-copy">
          <BoardStamp slate={slate} showGames />
          <h1>Tonight’s best reads</h1>
          <p className="hero-note">
            Edge is our projection minus the median sportsbook line. Bigger edges on steadier stats rank first. Start
            here, or open any game.
          </p>
        </div>
        <a className="button-accent all-picks" href="/picks/">{`All ${pickCount}picks →`}</a>
        {top.length > 0 ? (
          <div className="top-grid">
            {top.map((read, index) => (
              <TopRead
                key={read.prop.prop_id}
                read={read}
                rank={index + 1}
                game={slate.games.find((game) => game.game_id === read.prop.game_id)}
                gate={gate}
              />
            ))}
          </div>
        ) : (
          <p className="top-empty">No top reads yet. Check back closer to tip-off.</p>
        )}
      </section>
      <section className="games">
        <div className="section-head">
          <h2>Games</h2>
          <p>
            <span className="games-hint">Tap a game to check any player prop · </span>Times in ET
          </p>
        </div>
        <div className="game-grid">
          {slate.games.map((game) => (
            <GameCard
              key={game.game_id}
              game={game}
              read={reads.find(({ prop }) => prop.game_id === game.game_id) ?? null}
              gate={gate}
            />
          ))}
        </div>
      </section>
    </div>
  );
}

function TopRead({
  read,
  rank,
  game,
  gate,
}: {
  read: Read;
  rank: number;
  game: Game | undefined;
  gate: GateReport | null;
}): ReactElement {
  const { prop, side, edge } = read;
  const lastTen = lastTenForSide(prop, side);
  return (
    <a className="top-read" data-testid="top-read" href={eventHref(prop.game_id, prop)}>
      <div className="top-read-head">
        <span className="rank">#{rank}</span>
        <span className="top-read-tags">
          <UnvalidatedTag gate={gate} market={prop.market} point={prop.snapshot_point} />
          {lastTen ? <span className="tag">{`L10 ${lastTen.hits}/${lastTen.n}`}</span> : null}
        </span>
      </div>
      <div>
        <h2>{prop.player}</h2>
        {game ? (
          <p className="top-read-game">{`${game.away_abbr} @ ${game.home_abbr} · ${game.tip_et}`}</p>
        ) : null}
      </div>
      <div className="top-read-foot">
        <p>{shortText(read)}</p>
        <p className="big-edge">
          <span>Edge</span> <b>{formatEdge(edge)}</b>
        </p>
      </div>
    </a>
  );
}

function GameCard({
  game,
  read,
  gate,
}: {
  game: Game;
  read: Read | null;
  gate: GateReport | null;
}): ReactElement {
  return (
    <a className="game-card" href={eventHref(game.game_id, read?.prop)}>
      <div className="matchup">
        <TeamSide abbr={game.away_abbr} name={game.away_name} role="Away" />
        <span className="tip">{game.tip_et}</span>
        <TeamSide abbr={game.home_abbr} name={game.home_name} role="Home" />
      </div>
      <div className="game-read">
        <div className="read">
          <p className="eyebrow">Top read</p>
          <p className="read-line">{read ? `${lastName(read.prop.player)} ${shortText(read)}` : "No read yet"}</p>{" "}
          {read ? <UnvalidatedTag gate={gate} market={read.prop.market} point={read.prop.snapshot_point} /> : null}
        </div>
        {read ? (
          <span className="tag edge-tag">
            <span className="sr-only">Edge </span>
            {formatEdge(read.edge)}
          </span>
        ) : null}
      </div>
    </a>
  );
}

function TeamSide({ abbr, name, role }: { abbr: string; name: string; role: "Away" | "Home" }): ReactElement {
  return (
    <div className={`team team-${role.toLowerCase()}`}>
      <span className="team-badge" aria-hidden="true">
        {abbr}
      </span>
      <span className="team-copy">
        <span className="team-name">{teamShortName(abbr, name)}</span>
        <span className="team-role">{role}</span>
      </span>
    </div>
  );
}
