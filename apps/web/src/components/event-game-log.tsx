"use client";

import { useRef, useState, type ReactElement } from "react";

import { formatEdge, formatLean, roundTenth } from "../lib/derive";
import { MARKET_LABELS, MARKET_SHORT_LABELS } from "../lib/domain";
import {
  activeFilters,
  chronological,
  DEFAULT_CHOICES,
  filterGameLog,
  formatLogDate,
  formatMatchup,
  formatMinutes,
  lineToStart,
  missedGames,
  moveLine,
  opponentsFaced,
  rankTeammates,
  sideAgainstLine,
  summarizeGames,
  type GamelogPlayer,
  type LogChoices,
  type LoggedGame,
  type LogWindow,
} from "../lib/game-log";
import type { MarketId } from "../lib/schema";
import { usePhone } from "../lib/use-phone";
import { GameDetail, LogChart, LogLegend, type Measured } from "./log-chart";
import { FilterSheet, GameFilters, LineStepper, Segments } from "./log-filters";

const RANGES: readonly { value: LogWindow; label: string }[] = [
  { value: "l5", label: "L5" },
  { value: "l10", label: "L10" },
  { value: "l20", label: "L20" },
  { value: "season", label: "Season" },
];

const MOST_LABELLED_BARS = { phone: 10, wide: 20 };

const TABLE_MARKETS = ["pts", "reb", "ast", "fg3m"] as const satisfies readonly MarketId[];

type EventGameLogProps = {
  roster: readonly GamelogPlayer[];
  player: string;
  market: MarketId;
  line: number | null;
  prediction: number;
  opponent: string;
  titleId: string;
};

export function EventGameLog(props: EventGameLogProps): ReactElement {
  const games = props.roster.find((person) => person.player === props.player)?.games ?? [];
  if (games.length === 0) {
    return (
      <>
        <h2 id={props.titleId}>Game log</h2>
        <p className="log-empty">No game log available for this player yet.</p>
      </>
    );
  }
  return <PlayerLog {...props} games={games} />;
}

function countOf(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

function PlayerLog({
  games,
  roster,
  player,
  market,
  line: postedLine,
  prediction,
  opponent,
  titleId,
}: EventGameLogProps & { games: readonly LoggedGame[] }): ReactElement {
  const phone = usePhone();
  const note = useRef<HTMLParagraphElement>(null);
  const [choices, setChoices] = useState(DEFAULT_CHOICES);
  const [movedLine, setMovedLine] = useState<{ market: MarketId; line: number } | null>(null);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);

  const firstLine = lineToStart(postedLine, prediction);
  const line = movedLine?.market === market ? movedLine.line : firstLine;
  const measured: Measured = { market, line, posted: postedLine !== null };

  const shown = chronological(filterGameLog({ ...choices, games, roster }));
  const inRange = filterGameLog({ ...DEFAULT_CHOICES, window: choices.window, games, roster });
  const selected = shown.find((game) => game.date_et === selectedDate) ?? shown.at(-1);
  const teammates = rankTeammates(roster, player);
  const summary = summarizeGames(shown, market, line);
  const filters = activeFilters(choices);
  const lineMoved = line !== firstLine;
  const gameCount = countOf(shown.length, "game", "games");
  const facts = [gameCount, ...(summary.pushes > 0 ? [countOf(summary.pushes, "push", "pushes")] : []), ...filters].join(" · ");

  function change(next: Partial<LogChoices>): void {
    setChoices((current) => ({ ...current, ...next }));
  }

  function reset(): void {
    setChoices({ ...DEFAULT_CHOICES, window: choices.window });
    setMovedLine(null);
  }

  const gameFilters = (
    <GameFilters
      choices={choices}
      onChange={change}
      hasRoles={games.some((game) => typeof game.starter === "boolean")}
      opponents={opponentsFaced(games)}
      tonight={opponent}
      teammates={teammates.map((name) => ({ name, missed: missedGames(roster, name, inRange) }))}
      phone={phone}
    />
  );

  return (
    <div className="event-log">
      <div className="log-head">
        <h2 id={titleId}>Game log</h2>
        <p ref={note} className="log-note" role="status" tabIndex={-1}>
          {phone ? facts : `${MARKET_LABELS[market]} · ${facts}`}
        </p>
        {!phone && (choices.teammates.length > 0 || filters.length > 0 || lineMoved) ? (
          <button
            type="button"
            className="log-reset"
            onClick={() => {
              reset();
              note.current?.focus();
            }}
          >
            Reset filters
          </button>
        ) : null}
      </div>
      <div className="log-controls">
        <Segments
          label="Range"
          className="log-range"
          options={RANGES}
          value={choices.window}
          onChange={(window) => change({ window })}
        />
        <LineStepper
          line={line}
          posted={measured.posted}
          lowest={moveLine(line, "down") === line}
          changed={lineMoved}
          onMove={(direction) => setMovedLine({ market, line: moveLine(line, direction) })}
          onReset={() => setMovedLine(null)}
        />
        {phone ? (
          <FilterSheet active={filters.length} games={gameCount} note={facts} onReset={reset}>
            {gameFilters}
          </FilterSheet>
        ) : (
          gameFilters
        )}
      </div>
      {selected ? (
        <>
          <LogStats {...measured} summary={summary} prediction={prediction} />
          <LogChart
            {...measured}
            games={shown}
            selected={selected}
            onSelect={setSelectedDate}
            labelled={shown.length <= (phone ? MOST_LABELLED_BARS.phone : MOST_LABELLED_BARS.wide)}
          />
          <div className="log-foot">
            <GameDetail
              {...measured}
              game={selected}
              teammates={teammates}
              missing={teammates.filter((name) => missedGames(roster, name, [selected]) > 0)}
            />
            <LogLegend posted={measured.posted} pushes={summary.pushes > 0} />
          </div>
          {phone ? <p className="log-hint">Tap a bar to see that game.</p> : null}
          <LogTable {...measured} games={[...shown].reverse()} />
        </>
      ) : (
        <p className="log-empty">No games match these filters. Widen the range or reset filters.</p>
      )}
    </div>
  );
}

function LogStats({
  line,
  summary,
  prediction,
}: Measured & { summary: ReturnType<typeof summarizeGames>; prediction: number }): ReactElement {
  const { count, overs, unders } = summary;
  const average = summary.average ?? 0;
  const rate = (hits: number): string => `${Math.round((hits / count) * 100)}%`;
  const hits = (hit: number): string => `${hit} of ${countOf(count, "game", "games")}`;
  const versusLine = (value: number): string => `${formatEdge(roundTenth(value - line))} vs line`;
  const stats = [
    { id: "over", label: `Over ${line.toFixed(1)}`, value: rate(overs), note: hits(overs) },
    { id: "under", label: `Under ${line.toFixed(1)}`, value: rate(unders), note: hits(unders) },
    { id: "average", label: "Average", value: average.toFixed(1), note: versusLine(average) },
    { id: "projected", label: "Projected", value: prediction.toFixed(1), note: versusLine(prediction) },
  ];
  return (
    <div className="log-stats">
      {stats.map(({ id, label, value, note }) => (
        <div key={id} className={`log-stat log-stat-${id}`} data-testid="log-stat">
          <p className="log-stat-label">{label}</p>
          <p className="log-stat-value">{value}</p>
          <p className="log-stat-note">{note}</p>
        </div>
      ))}
    </div>
  );
}

function LogTable({ games, market, line, posted }: Measured & { games: readonly LoggedGame[] }): ReactElement {
  const others = TABLE_MARKETS.filter((item) => item !== market);
  return (
    <details className="log-table">
      <summary>View as table</summary>
      <div className="log-table-scroll" role="region" aria-label="Game log table" tabIndex={0}>
        <table>
          <thead>
            <tr>
              {["Date", "Game", "Min", MARKET_SHORT_LABELS[market], ...(posted ? ["Result"] : [])].map((name) => (
                <th key={name} scope="col">
                  {name}
                </th>
              ))}
              {others.map((item) => (
                <th key={item} scope="col">
                  {MARKET_SHORT_LABELS[item]}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {games.map((game) => (
              <tr key={game.date_et}>
                <th scope="row">{formatLogDate(game.date_et)}</th>
                <td>{formatMatchup(game.home, game.opponent)}</td>
                <td>{formatMinutes(game.minutes)}</td>
                <td className="log-table-stat">{game.stats[market]}</td>
                {posted ? <td>{formatLean(sideAgainstLine(game.stats[market], line))}</td> : null}
                {others.map((item) => (
                  <td key={item}>{game.stats[item]}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
