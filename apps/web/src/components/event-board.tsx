"use client";

import { useState, type ReactElement } from "react";

import { formatGameDay, formatUpdated, latestByGame, rankByStandardizedEdge } from "../lib/derive";
import { MARKET_LABELS } from "../lib/domain";
import type { EventOrigin } from "../lib/event-query";
import type { Loaded } from "../lib/load-public";
import type { Game, GamePoint, Gamelog, GateReport, MarketId, Slate } from "../lib/schema";
import { teamNickname } from "../lib/team-names";
import { StatusTag } from "./board-stamp";
import { EventGameLog } from "./event-game-log";
import { EventPrices } from "./event-prices";
import { EventRead } from "./event-read";
import { EventSections, sectionTitleId } from "./event-sections";
import { PlayerPicker, StatPicker } from "./event-select";
import { SlipBar } from "./slip-actions";

const BACK_LINKS = {
  today: { href: "/", text: "All games" },
  picks: { href: "/picks/", text: "All picks" },
} as const satisfies Record<EventOrigin, { href: string; text: string }>;

export function EventBoard({
  slate,
  gate,
  game,
  prices,
  gamelogs,
  initialMarket,
  initialPlayer,
  from,
}: {
  slate: Slate;
  gate: GateReport | null;
  game: Game;
  prices: Loaded<GamePoint>;
  gamelogs: readonly Gamelog[];
  initialMarket: MarketId;
  initialPlayer: string | null;
  from: EventOrigin;
}): ReactElement {
  const [market, setMarket] = useState(initialMarket);
  const [player, setPlayer] = useState(initialPlayer);
  const props = latestByGame(slate.props).filter((item) => item.game_id === game.game_id);
  const rows = rankByStandardizedEdge(props.filter((item) => item.market === market));
  const prop = rows.find((row) => row.player === player) ?? rows[0];
  const roster = gamelogs.find((log) => log.team === prop?.team)?.players ?? [];
  const books =
    prices.kind === "ready" ? (prices.value.props.find((item) => item.prop_id === prop?.prop_id)?.books ?? []) : [];

  return (
    <div className="event">
      {slate.sample ? (
        <p className="sample-banner">Sample data. These reads are synthetic until a live slate is published.</p>
      ) : null}
      <EventHeader slate={slate} game={game} updated={props[0]?.as_of ?? null} from={from} />
      {props.length === 0 ? (
        <p className="event-card event-note">No picks posted for this game yet. Check back closer to tip-off.</p>
      ) : (
        <div className="event-layout">
          <div className="event-card event-select">
            <StatPicker market={market} onChange={setMarket} />
            {prop ? <PlayerPicker rows={rows} chosen={prop} onChoose={setPlayer} /> : null}
          </div>
          <div className="event-main">
            {prop ? (
              <>
                {player !== null && player !== prop.player ? (
                  <p className="event-notice" role="status">
                    {`No ${MARKET_LABELS[market]} pick for that player in the latest update. Showing ${prop.player}.`}
                  </p>
                ) : null}
                <EventSections
                  read={
                    <EventRead
                      prop={prop}
                      game={game}
                      dateEt={slate.date_et}
                      gate={gate}
                      books={books}
                      season={roster.find((person) => person.player === prop.player)?.games ?? []}
                      titleId={sectionTitleId("read")}
                    />
                  }
                  log={
                    <EventGameLog
                      key={prop.player}
                      roster={roster}
                      player={prop.player}
                      market={prop.market}
                      line={prop.line}
                      prediction={prop.prediction}
                      opponent={prop.team === game.away_abbr ? game.home_abbr : game.away_abbr}
                      titleId={sectionTitleId("log")}
                    />
                  }
                  odds={
                    <EventPrices
                      line={prop.line}
                      books={books}
                      problem={prices.kind === "ready" ? null : prices.kind}
                      titleId={sectionTitleId("odds")}
                    />
                  }
                />
              </>
            ) : (
              <p className="event-card event-note">
                {`No ${MARKET_LABELS[market]} picks for this game yet. Try another stat.`}
              </p>
            )}
          </div>
          {prop ? <SlipBar prop={prop} game={game} dateEt={slate.date_et} /> : null}
        </div>
      )}
    </div>
  );
}

function EventHeader({
  slate,
  game,
  updated,
  from,
}: {
  slate: Slate;
  game: Game;
  updated: string | null;
  from: EventOrigin;
}): ReactElement {
  const back = BACK_LINKS[from];
  const away = teamNickname(game.away_abbr, game.away_name);
  const home = teamNickname(game.home_abbr, game.home_name);
  return (
    <header className="event-head">
      <a className="event-back" href={back.href}>
        <span aria-hidden="true">←</span> <span className="event-back-text">{back.text}</span>
      </a>
      <div className="event-card event-title">
        <div className="event-teams" aria-hidden="true">
          <span>{game.away_abbr}</span>
          <span>{game.home_abbr}</span>
        </div>
        <h1>{`${away} @ ${home}`}</h1>
        <p className="event-when">{`${formatGameDay(slate.date_et)} · ${game.tip_et} ET`}</p>
        <div className="event-stamp">
          {updated ? <p>{`Updated ${formatUpdated(updated)}`}</p> : null}
          <StatusTag slate={slate} game={game} />
        </div>
      </div>
    </header>
  );
}
