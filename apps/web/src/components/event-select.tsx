"use client";

import { useLayoutEffect, useRef, type ReactElement, type Ref } from "react";

import { formatEdge, formatLean, lineState } from "../lib/derive";
import type { MarketId, Prop } from "../lib/schema";
import { MarketChips } from "./chips";

export function StatPicker({
  market,
  onChange,
}: {
  market: MarketId;
  onChange: (market: MarketId) => void;
}): ReactElement {
  return (
    <div className="stat-picker">
      <h2 id="event-stat" className="step-title">
        1 · Stat
      </h2>
      <div className="stat-chips" role="group" aria-labelledby="event-stat">
        <MarketChips value={market} onChange={onChange} />
      </div>
    </div>
  );
}

/** Center the chosen card when any of it is hidden. Only the list scrolls, never the page. */
function reveal(list: HTMLElement, card: HTMLElement): void {
  const frame = list.getBoundingClientRect();
  const box = card.getBoundingClientRect();
  if (box.left < frame.left || box.right > frame.right) {
    list.scrollLeft += (box.left + box.right - frame.left - frame.right) / 2;
  }
  if (box.top < frame.top || box.bottom > frame.bottom) {
    list.scrollTop += (box.top + box.bottom - frame.top - frame.bottom) / 2;
  }
}

export function PlayerPicker({
  rows,
  chosen,
  onChoose,
}: {
  rows: readonly Prop[];
  chosen: Prop;
  onChoose: (player: string) => void;
}): ReactElement {
  const list = useRef<HTMLUListElement>(null);
  const card = useRef<HTMLButtonElement>(null);

  useLayoutEffect(() => {
    function show(): void {
      if (list.current && card.current) {
        reveal(list.current, card.current);
      }
    }
    let current = true;
    show();
    // Cards change size when the web fonts replace the fallback fonts.
    void document.fonts.ready.then(() => {
      if (current) {
        show();
      }
    });
    return () => {
      current = false;
    };
  }, [chosen.prop_id]);

  return (
    <div className="player-picker">
      <div className="player-picker-head">
        <h2 id="event-player" className="step-title">
          2 · Player
        </h2>
        <p>Line · our lean</p>
      </div>
      <ul ref={list} className="player-list" aria-labelledby="event-player">
        {rows.map((prop) => (
          <li key={prop.prop_id}>
            <PlayerCard
              prop={prop}
              pressed={prop === chosen}
              cardRef={prop === chosen ? card : undefined}
              onClick={() => onChoose(prop.player)}
            />
          </li>
        ))}
      </ul>
    </div>
  );
}

function PlayerCard({
  prop,
  pressed,
  cardRef,
  onClick,
}: {
  prop: Prop;
  pressed: boolean;
  cardRef: Ref<HTMLButtonElement> | undefined;
  onClick: () => void;
}): ReactElement {
  const state = lineState(prop);
  return (
    <button ref={cardRef} type="button" className="player-card" aria-pressed={pressed} onClick={onClick}>
      <span className="player-who">
        <span className="player-name">{prop.player}</span>{" "}
        <span className="player-team">{`${prop.position} · ${prop.team}`}</span>
      </span>{" "}
      <span className="player-line">{state.kind === "posted" ? state.line.toFixed(1) : null}</span>{" "}
      <span className="player-lean">
        {state.kind === "unposted" || state.lean === "push" ? null : (
          <>
            <span aria-hidden="true">{state.lean === "over" ? "O" : "U"}</span>
            <span className="sr-only">{formatLean(state.lean)}</span>{" "}
          </>
        )}
        {state.kind === "unposted" ? "No line" : formatEdge(state.edge)}
      </span>
    </button>
  );
}
