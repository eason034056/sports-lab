"use client";

import { useState, type ReactElement } from "react";

import { MARKET_LABELS } from "../lib/domain";
import { formatEdge, formatLean, lineState } from "../lib/derive";
import {
  chronological,
  dnpTeammates,
  filterGameLog,
  formatLogDate,
  formatLogTick,
  formatMatchup,
  formatMinutes,
  sideAgainstLine,
  summarizeGames,
  type GamelogPlayer,
  type LoggedGame,
  type LogWindow,
  type TeammateMode,
  type VenueFilter,
} from "../lib/game-log";
import type { MarketId } from "../lib/schema";

const WINDOWS: readonly { id: LogWindow; label: string }[] = [
  { id: "l5", label: "Last 5" },
  { id: "l10", label: "Last 10" },
  { id: "l20", label: "Last 20" },
  { id: "season", label: "Season" },
  { id: "h2h", label: "H2H" },
];

const VENUES: readonly { id: VenueFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "home", label: "Home" },
  { id: "away", label: "Away" },
];

const MODES: readonly { id: TeammateMode; label: string }[] = [
  { id: "any", label: "Any" },
  { id: "played", label: "Played" },
  { id: "out", label: "Did not play" },
];

export function EventGameLog({
  roster,
  player,
  market,
  line,
  prediction,
  opponent,
}: {
  roster: readonly GamelogPlayer[];
  player: string;
  market: MarketId;
  line: number | null;
  prediction: number;
  opponent: string;
}): ReactElement {
  const [windowId, setWindowId] = useState<LogWindow>("l10");
  const [venue, setVenue] = useState<VenueFilter>("all");
  const [teammates, setTeammates] = useState<readonly string[]>([]);
  const [mode, setMode] = useState<TeammateMode>("any");
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const playerGames = roster.find((person) => person.player === player)?.games ?? [];
  const teammateNames = roster.filter((person) => person.player !== player).map((person) => person.player);

  if (playerGames.length === 0) {
    return <p className="empty">No game log available for this player yet.</p>;
  }

  const filtered = filterGameLog({
    games: playerGames,
    window: windowId,
    venue,
    opponent,
    roster,
    teammates,
    teammateMode: mode,
  });

  function resetFilters(): void {
    setWindowId("l10");
    setVenue("all");
    setTeammates([]);
    setMode("any");
    setSelectedDate(null);
    setHover(null);
  }

  function toggleTeammate(name: string): void {
    setTeammates((current) => (current.includes(name) ? current.filter((item) => item !== name) : [...current, name]));
  }

  return (
    <div className="event-log">
      <div className="event-filters">
        <div>
          <p className="eyebrow">Window</p>
          <div className="chip-row" role="group" aria-label="Window">
            {WINDOWS.map((item) => (
              <FilterChip key={item.id} pressed={windowId === item.id} onClick={() => setWindowId(item.id)}>
                {item.label}
              </FilterChip>
            ))}
          </div>
        </div>
        <div>
          <p className="eyebrow">Venue</p>
          <div className="chip-row" role="group" aria-label="Venue">
            {VENUES.map((item) => (
              <FilterChip key={item.id} pressed={venue === item.id} onClick={() => setVenue(item.id)}>
                {item.label}
              </FilterChip>
            ))}
          </div>
        </div>
        {teammateNames.length > 0 ? (
          <div>
            <p className="eyebrow">Teammates</p>
            <div className="chip-row" role="group" aria-label="Teammates">
              {teammateNames.map((name) => (
                <FilterChip key={name} pressed={teammates.includes(name)} onClick={() => toggleTeammate(name)}>
                  {name}
                </FilterChip>
              ))}
            </div>
            <div className="chip-row" role="group" aria-label="Teammate status">
              {MODES.map((item) => (
                <FilterChip key={item.id} pressed={mode === item.id} onClick={() => setMode(item.id)}>
                  {item.label}
                </FilterChip>
              ))}
            </div>
          </div>
        ) : null}
        <button type="button" className="clear-filters" onClick={resetFilters}>
          Clear filters
        </button>
      </div>
      {filtered.length === 0 ? (
        <p className="empty">No games match these filters.</p>
      ) : (
        <>
          <SummaryStrip games={filtered} market={market} line={line} prediction={prediction} />
          <LogChart
            games={chronological(filtered)}
            market={market}
            line={line}
            roster={roster}
            player={player}
            hover={hover}
            selectedDate={selectedDate}
            onHover={setHover}
            onSelect={setSelectedDate}
          />
          <LogTable
            games={filtered}
            market={market}
            line={line}
            selectedDate={selectedDate}
            onSelect={setSelectedDate}
          />
        </>
      )}
    </div>
  );
}

function SummaryStrip({
  games,
  market,
  line,
  prediction,
}: {
  games: readonly LoggedGame[];
  market: MarketId;
  line: number | null;
  prediction: number;
}): ReactElement {
  const summary = summarizeGames(games, market, line);
  const state = lineState({ prediction, line });
  const average = summary.average === null ? "—" : summary.average.toFixed(1);
  const delta = summary.delta === null ? "Not yet posted" : `${formatEdge(summary.delta)} vs line`;
  const edge = state.kind === "posted" ? `${formatEdge(state.edge)} vs line` : "Not yet posted";
  return (
    <div className="log-summary" data-testid="log-summary">
      <Stat label="Over" value={line === null ? "Not yet posted" : `${summary.overs}/${summary.count}`} note={line === null ? "Line not posted" : hitPct(summary.overs, summary.count)} />
      <Stat label="Under" value={line === null ? "Not yet posted" : `${summary.unders}/${summary.count}`} note={line === null ? "Line not posted" : hitPct(summary.unders, summary.count)} />
      <Stat label="Average" value={average} note={delta} />
      <Stat label="Prediction" value={prediction.toFixed(1)} note={edge} />
    </div>
  );
}

function hitPct(hits: number, total: number): string {
  if (total <= 0) {
    return "0%";
  }
  return `${Math.round((hits / total) * 100)}%`;
}

function Stat({ label, value, note }: { label: string; value: string; note: string }): ReactElement {
  return (
    <div className="log-stat">
      <p className="eyebrow">{label}</p>
      <p className="log-stat-value">{value}</p>
      <p className="log-stat-note">{note}</p>
    </div>
  );
}

function LogChart({
  games,
  market,
  line,
  roster,
  player,
  hover,
  selectedDate,
  onHover,
  onSelect,
}: {
  games: readonly LoggedGame[];
  market: MarketId;
  line: number | null;
  roster: readonly GamelogPlayer[];
  player: string;
  hover: string | null;
  selectedDate: string | null;
  onHover: (date: string | null) => void;
  onSelect: (date: string) => void;
}): ReactElement {
  const values = games.map((game) => game.stats[market]);
  const peak = Math.max(1, line ?? 0, ...values);
  const activeDate = hover ?? selectedDate;
  const active = games.find((game) => game.date_et === activeDate) ?? null;
  return (
    <div className="log-chart">
      <div className="log-plot">
        {line !== null ? (
          <div className="log-line" data-testid="log-line" style={{ bottom: `${(line / peak) * 100}%` }} aria-hidden="true" />
        ) : null}
        <div className="log-columns">
          {games.map((game, index) => {
            const value = game.stats[market];
            const side = line === null ? "neutral" : sideAgainstLine(value, line);
            const highlighted = game.date_et === activeDate;
            return (
              <div className="log-column" key={`${game.date_et}-${index}`}>
                <div className="log-bar-slot">
                  <button
                    type="button"
                    className={highlighted ? `log-bar log-bar-${side} log-bar-on` : `log-bar log-bar-${side}`}
                    style={{ height: `${(value / peak) * 100}%` }}
                    data-testid="log-bar"
                    aria-label={`${formatLogDate(game.date_et)} ${formatMatchup(game.home, game.opponent)} ${value}`}
                    aria-pressed={game.date_et === selectedDate}
                    onMouseEnter={() => onHover(game.date_et)}
                    onMouseLeave={() => onHover(null)}
                    onFocus={() => onHover(game.date_et)}
                    onBlur={() => onHover(null)}
                    onClick={() => onSelect(game.date_et)}
                  />
                </div>
              </div>
            );
          })}
        </div>
      </div>
      <div className="log-ticks" aria-hidden="true">
        {games.map((game, index) => (
          <span className="log-tick" key={`${game.date_et}-${index}`}>
            {formatLogTick(game.date_et)}
          </span>
        ))}
      </div>
      {active ? <DetailStrip game={active} market={market} line={line} roster={roster} player={player} /> : (
        <p className="muted">Select a bar or a row to see that game.</p>
      )}
    </div>
  );
}

function DetailStrip({
  game,
  market,
  line,
  roster,
  player,
}: {
  game: LoggedGame;
  market: MarketId;
  line: number | null;
  roster: readonly GamelogPlayer[];
  player: string;
}): ReactElement {
  const value = game.stats[market];
  const side = line === null ? null : sideAgainstLine(value, line);
  const mates = dnpTeammates(roster, player, game.date_et);
  return (
    <div className="log-detail" data-testid="log-detail">
      <p>{formatLogDate(game.date_et)}</p>
      <p>{formatMatchup(game.home, game.opponent)}</p>
      <p>
        {value} {MARKET_LABELS[market]}
        {side ? <span className={`lean-pill lean-${side}`}>{formatLean(side)}</span> : null}
      </p>
      <p>Min {formatMinutes(game.minutes)}</p>
      <p>DNP teammates: {mates.length > 0 ? mates.join(", ") : "None"}</p>
    </div>
  );
}

function LogTable({
  games,
  market,
  line,
  selectedDate,
  onSelect,
}: {
  games: readonly LoggedGame[];
  market: MarketId;
  line: number | null;
  selectedDate: string | null;
  onSelect: (date: string) => void;
}): ReactElement {
  return (
    <div className="log-table-wrap">
      <table className="log-table">
        <thead>
          <tr>
            <th>Date</th>
            <th>Matchup</th>
            <th>Min</th>
            <th>{MARKET_LABELS[market]}</th>
            <th>PTS</th>
            <th>REB</th>
            <th>AST</th>
            <th>3PM</th>
          </tr>
        </thead>
        <tbody>
          {games.map((game, index) => {
            const value = game.stats[market];
            const side = line === null ? null : sideAgainstLine(value, line);
            const selected = game.date_et === selectedDate;
            return (
              <tr
                key={`${game.date_et}-${index}`}
                data-testid="log-row"
                className={selected ? "log-row log-row-on" : "log-row"}
                tabIndex={0}
                onClick={() => onSelect(game.date_et)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    onSelect(game.date_et);
                  }
                }}
              >
                <td>{formatLogDate(game.date_et)}</td>
                <td>{formatMatchup(game.home, game.opponent)}</td>
                <td>{formatMinutes(game.minutes)}</td>
                <td>
                  <span className="log-stat-cell">
                    {value}
                    {side ? <span className={`lean-pill lean-${side}`}>{formatLean(side)}</span> : null}
                  </span>
                </td>
                <td>{game.stats.pts}</td>
                <td>{game.stats.reb}</td>
                <td>{game.stats.ast}</td>
                <td>{game.stats.fg3m}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function FilterChip({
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
