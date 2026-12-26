"use client";

import { useId, useRef, useState, type ReactElement, type ReactNode } from "react";

import type { LogChoices, RoleFilter, TeammateMode, VenueFilter } from "../lib/game-log";
import { Chip } from "./chips";

type Option<Value> = { value: Value; label: string };

const VENUES: readonly Option<VenueFilter>[] = [
  { value: "all", label: "All" },
  { value: "home", label: "Home" },
  { value: "away", label: "Away" },
];

const ROLES: readonly Option<RoleFilter>[] = [
  { value: "all", label: "All" },
  { value: "starter", label: "Starter" },
  { value: "bench", label: "Bench" },
];

const TEAMMATE_STATUS: readonly Option<TeammateMode>[] = [
  { value: "any", label: "Any" },
  { value: "played", label: "Playing" },
  { value: "out", label: "Out" },
];

const TEAMMATES_LISTED = 8;

export type Teammate = { name: string; missed: number };

function FieldLabel({ children }: { children: string }): ReactElement {
  return (
    <p className="field-label" aria-hidden="true">
      {children}
    </p>
  );
}

function SegmentButtons<Value extends string>({
  options,
  value,
  onChange,
  disabled = false,
}: {
  options: readonly Option<Value>[];
  value: Value;
  onChange: (value: Value) => void;
  disabled?: boolean;
}): ReactElement {
  return (
    <div className="segments">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          disabled={disabled}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function Segments<Value extends string>({
  label,
  className = "",
  ...segments
}: {
  label: string;
  className?: string;
  options: readonly Option<Value>[];
  value: Value;
  onChange: (value: Value) => void;
}): ReactElement {
  return (
    <div className={`log-field ${className}`} role="group" aria-label={label}>
      <FieldLabel>{label}</FieldLabel>
      <SegmentButtons {...segments} />
    </div>
  );
}

export function LineStepper({
  line,
  posted,
  lowest,
  changed,
  onMove,
  onReset,
}: {
  line: number;
  posted: boolean;
  lowest: boolean;
  changed: boolean;
  onMove: (direction: "up" | "down") => void;
  onReset: () => void;
}): ReactElement {
  const raise = useRef<HTMLButtonElement>(null);
  return (
    <div className="log-field log-line-field" role="group" aria-label="Line">
      <FieldLabel>Line</FieldLabel>
      {posted ? null : <p className="log-hint">No posted line</p>}
      <div className="line-stepper">
        <button type="button" aria-label="Lower line" aria-disabled={lowest} onClick={() => onMove("down")}>
          −
        </button>
        <div>
          <output>{line.toFixed(1)}</output>
          {changed ? (
            <button
              type="button"
              className="line-reset"
              aria-label="Reset line"
              onClick={() => {
                onReset();
                raise.current?.focus();
              }}
            >
              reset
            </button>
          ) : null}
        </div>
        <button ref={raise} type="button" aria-label="Raise line" onClick={() => onMove("up")}>
          +
        </button>
      </div>
    </div>
  );
}

/** Every filter a phone keeps in the sheet. */
export function GameFilters({
  choices,
  onChange,
  hasRoles,
  opponents,
  tonight,
  teammates,
  phone,
}: {
  choices: LogChoices;
  onChange: (change: Partial<LogChoices>) => void;
  hasRoles: boolean;
  opponents: readonly string[];
  tonight: string;
  teammates: readonly Teammate[];
  phone: boolean;
}): ReactElement {
  const listed = [...opponents.filter((team) => team === tonight), ...opponents.filter((team) => team !== tonight)];
  return (
    <>
      <Segments label="Venue" options={VENUES} value={choices.venue} onChange={(venue) => onChange({ venue })} />
      {hasRoles ? (
        <Segments label="Role" options={ROLES} value={choices.role} onChange={(role) => onChange({ role })} />
      ) : null}
      <label className="log-field">
        <span className="field-label">Opponent</span>
        <select value={choices.opponent ?? ""} onChange={(event) => onChange({ opponent: event.target.value || null })}>
          <option value="">All opponents</option>
          {listed.map((team) => (
            <option key={team} value={team}>
              {team === tonight ? `vs ${team} · tonight` : `vs ${team}`}
            </option>
          ))}
        </select>
      </label>
      {teammates.length > 0 ? (
        <TeammateFilter
          teammates={teammates}
          chosen={choices.teammates}
          mode={choices.teammateMode}
          onChange={onChange}
          phone={phone}
        />
      ) : null}
    </>
  );
}

function teammateHint(chosen: readonly string[], mode: TeammateMode): string {
  if (chosen.length === 0) {
    return "Pick teammates, then Playing or Out";
  }
  if (mode === "any") {
    return "Choose Playing or Out to filter";
  }
  if (chosen.length > 2) {
    return mode === "played" ? `Games where all ${chosen.length} played` : `Games where none of the ${chosen.length} played`;
  }
  return `Games where ${chosen.join(" and ")} ${mode === "played" ? "played" : "did not play"}`;
}

function TeammateFilter({
  teammates,
  chosen,
  mode,
  onChange,
  phone,
}: {
  teammates: readonly Teammate[];
  chosen: readonly string[];
  mode: TeammateMode;
  onChange: (change: Partial<LogChoices>) => void;
  phone: boolean;
}): ReactElement {
  const [showAll, setShowAll] = useState(false);
  const listed = teammates.filter(({ name }, rank) => showAll || rank < TEAMMATES_LISTED || chosen.includes(name));

  function toggle(name: string): void {
    const next = chosen.includes(name) ? chosen.filter((item) => item !== name) : [...chosen, name];
    const nextMode = mode === "any" ? "out" : mode;
    onChange({ teammates: next, teammateMode: next.length === 0 ? "any" : nextMode });
  }

  return (
    <div className="log-mates">
      <FieldLabel>Teammates</FieldLabel>
      <p className="log-hint">{teammateHint(chosen, mode)}</p>
      <div className="chip-row" role="group" aria-label="Teammates">
        {listed.map(({ name, missed }) => (
          <Chip key={name} pressed={chosen.includes(name)} onClick={() => toggle(name)}>
            {phone ? (
              <>
                {name} <span className="log-missed">{`${missed} out`}</span>
              </>
            ) : (
              name
            )}
          </Chip>
        ))}
        {teammates.length > TEAMMATES_LISTED ? (
          <button
            type="button"
            className="chip"
            aria-expanded={showAll}
            aria-label={showAll ? "Less teammates" : "More teammates"}
            onClick={() => setShowAll(!showAll)}
          >
            {showAll ? "Less" : "More"}
          </button>
        ) : null}
      </div>
      <div role="group" aria-label="Teammate status">
        <SegmentButtons
          options={TEAMMATE_STATUS}
          value={mode}
          onChange={(teammateMode) => onChange({ teammateMode })}
          disabled={chosen.length === 0}
        />
      </div>
    </div>
  );
}

export function FilterSheet({
  active,
  games,
  note,
  onReset,
  children,
}: {
  active: number;
  games: string;
  note: string;
  onReset: () => void;
  children: ReactNode;
}): ReactElement {
  const opener = useRef<HTMLButtonElement>(null);
  const sheet = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  return (
    <>
      <button
        ref={opener}
        type="button"
        className={active > 0 ? "log-filters-button log-filters-on" : "log-filters-button"}
        aria-haspopup="dialog"
        onClick={() => sheet.current?.showModal()}
      >
        {active > 0 ? `Filters · ${active}` : "Filters"}
      </button>
      <dialog
        ref={sheet}
        className="log-sheet"
        aria-labelledby={titleId}
        onClose={() => opener.current?.focus()}
        onClick={(event) => {
          if (event.target === event.currentTarget) {
            event.currentTarget.close();
          }
        }}
      >
        <div className="log-sheet-head">
          <h3 id={titleId}>Filter games</h3>
          <p className="log-note" role="status">
            {note}
          </p>
        </div>
        <div className="log-sheet-filters">{children}</div>
        <div className="log-sheet-actions">
          <button type="button" onClick={onReset}>
            Reset
          </button>
          <button type="button" className="log-sheet-show" onClick={() => sheet.current?.close()}>
            {`Show ${games}`}
          </button>
        </div>
      </dialog>
    </>
  );
}
