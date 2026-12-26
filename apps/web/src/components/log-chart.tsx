import type { CSSProperties, KeyboardEvent, ReactElement } from "react";

import { formatLean } from "../lib/derive";
import { MARKET_SHORT_LABELS } from "../lib/domain";
import {
  chartScale,
  formatLogDate,
  formatMatchup,
  formatMinutes,
  sideAgainstLine,
  type LoggedGame,
} from "../lib/game-log";
import type { MarketId } from "../lib/schema";

const TEAMMATES_NAMED = 3;

export type Measured = { market: MarketId; line: number; posted: boolean };

/** One column for each game, oldest first. The whole column selects its game, however short its bar is. */
export function LogChart({
  games,
  selected,
  onSelect,
  labelled,
  market,
  line,
  posted,
}: Measured & {
  games: readonly LoggedGame[];
  selected: LoggedGame;
  onSelect: (date: string) => void;
  labelled: boolean;
}): ReactElement {
  const { top, ticks } = chartScale(games.map((game) => game.stats[market]), line);
  const at = (value: number): string => `${(value / top) * 100}%`;

  function onKeyDown(event: KeyboardEvent<HTMLElement>): void {
    const index = games.indexOf(selected);
    const last = games.length - 1;
    const next = Math.min(index + 1, last);
    const previous = Math.max(index - 1, 0);
    const target = {
      ArrowRight: next,
      ArrowDown: next,
      ArrowLeft: previous,
      ArrowUp: previous,
      Home: 0,
      End: last,
    }[event.key];
    const game = target === undefined ? undefined : games[target];
    if (target !== undefined && game) {
      event.preventDefault();
      onSelect(game.date_et);
      event.currentTarget.querySelectorAll<HTMLElement>("[role=radio]")[target]?.focus();
    }
  }

  return (
    <div className="log-chart">
      <div className="log-plot">
        <div aria-hidden="true">
          {ticks.map((tick) => (
            <div key={tick.value} className="log-tick" style={{ bottom: at(tick.value) }}>
              {tick.labelled ? <span>{tick.value}</span> : null}
            </div>
          ))}
        </div>
        <div className="log-columns" role="radiogroup" aria-label="Games, oldest first" onKeyDown={onKeyDown}>
          {games.map((game) => {
            const value = game.stats[market];
            const side = posted ? sideAgainstLine(value, line) : "none";
            const facts = [
              `${formatLogDate(game.date_et)} ${formatMatchup(game.home, game.opponent)}`,
              `${value} ${MARKET_SHORT_LABELS[market]}`,
              ...(posted ? [side] : []),
            ];
            return (
              <button
                key={game.date_et}
                type="button"
                role="radio"
                aria-checked={game === selected}
                aria-label={facts.join(", ")}
                tabIndex={game === selected ? 0 : -1}
                className="log-column"
                data-side={side}
                style={{ "--height": at(value) } as CSSProperties}
                onClick={() => onSelect(game.date_et)}
                onMouseEnter={() => onSelect(game.date_et)}
              >
                <span className="log-bar" />
                {labelled ? <span className="log-value">{value}</span> : null}
              </button>
            );
          })}
        </div>
        <div className="log-line" data-testid="log-line" style={{ bottom: at(line) }} aria-hidden="true">
          <span>{line.toFixed(1)}</span>
        </div>
      </div>
      {labelled ? (
        <div className="log-opponents" aria-hidden="true">
          {games.map((game) => (
            <span key={game.date_et} className="log-opponent" data-testid="log-opponent">
              {game.opponent}
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function rosterNote(teammates: readonly string[], missing: readonly string[]): string | null {
  if (teammates.length === 0) {
    return null;
  }
  if (missing.length === 0) {
    return "Full roster";
  }
  const rest = missing.length - TEAMMATES_NAMED;
  return `Did not play: ${[...missing.slice(0, TEAMMATES_NAMED), ...(rest > 0 ? [`+${rest}`] : [])].join(", ")}`;
}

export function GameDetail({
  game,
  teammates,
  missing,
  market,
  line,
  posted,
}: Measured & { game: LoggedGame; teammates: readonly string[]; missing: readonly string[] }): ReactElement {
  const value = game.stats[market];
  const side = sideAgainstLine(value, line);
  const facts = [
    `${formatMinutes(game.minutes)} min`,
    typeof game.starter === "boolean" ? (game.starter ? "Starter" : "Bench") : null,
    rosterNote(teammates, missing),
  ];
  return (
    <div className="log-detail" data-testid="log-detail">
      <p className="log-detail-game">{`${formatLogDate(game.date_et)} ${formatMatchup(game.home, game.opponent)}`}</p>
      <p className="log-detail-value">{value}</p>
      {posted ? <p className={`log-result log-result-${side}`}>{formatLean(side)}</p> : null}
      <p className="log-detail-facts">{facts.filter((fact) => fact !== null).join(" · ")}</p>
    </div>
  );
}

export function LogLegend({ posted, pushes }: { posted: boolean; pushes: boolean }): ReactElement {
  const sides = posted ? (["over", "under", ...(pushes ? (["push"] as const) : [])] as const) : [];
  return (
    <ul className="log-legend" aria-label="Chart colors">
      {sides.map((side) => (
        <li key={side} data-side={side}>
          {formatLean(side)}
        </li>
      ))}
      <li data-side="line">Line</li>
    </ul>
  );
}
