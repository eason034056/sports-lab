"use client";

import { Fragment, useRef, type ReactElement } from "react";
import { flushSync } from "react-dom";

import { formatGameDay } from "../lib/derive";
import { loadLatestSlate, type Loaded } from "../lib/load-public";
import type { Slate } from "../lib/schema";
import { useSlip, type SlipItem } from "../lib/slip";
import { propsOnBoard, slipChanges, type SlipChange } from "../lib/slip-changes";
import { slipEdge, slipHref, slipPlayer, slipTags, slipText, toShareCard } from "../lib/slip-view";
import { useLoad } from "../lib/use-load";
import { SharePanel } from "./share-panel";

type Board = Loaded<Slate> | { kind: "loading" };

export function SlipPage(): ReactElement {
  const { view } = useLoad(loadLatestSlate);
  return <SlipBoard board={view} />;
}

/** The slip opens without the board. It only cannot say what changed. */
export function SlipBoard({ board }: { board: Board }): ReactElement {
  const slip = useSlip();
  const page = useRef<HTMLDivElement>(null);
  const slate = board.kind === "ready" ? board.value : null;
  const onBoard = slate ? propsOnBoard(slate) : null;
  const picks = slip.items.map((item) => ({
    item,
    changes: onBoard ? slipChanges(item, onBoard.get(item.propId)) : [],
  }));

  /** The button that was pressed is gone, so a keyboard visitor needs a new place to stand. */
  function edit(change: () => void, position: number): void {
    flushSync(change);
    const buttons = page.current?.querySelectorAll<HTMLElement>(".slip-remove") ?? [];
    const next = buttons[Math.min(position, buttons.length - 1)] ?? page.current?.querySelector<HTMLElement>("h2");
    next?.focus();
  }

  return (
    <div ref={page} className="slip">
      <header className="slip-head">
        <h1>Bet Slip</h1>
        <p>Your saved picks for tonight.</p>
      </header>
      {!slip.ready ? <p className="loading">Loading saved picks…</p> : null}
      {slip.ready && picks.length === 0 ? <EmptySlip /> : null}
      {picks.length > 0 ? (
        <div className="slip-layout">
          <div className="slip-main">
            <ul className="slip-list">
              {picks.map(({ item, changes }, index) => (
                <SlipPick
                  key={item.propId}
                  item={item}
                  changes={changes}
                  board={board}
                  onRemove={() => edit(() => slip.remove(item.propId), index)}
                />
              ))}
            </ul>
            <button type="button" className="slip-clear" onClick={() => edit(slip.clear, 0)}>
              Clear all
            </button>
            <p className="slip-note">
              Each pick keeps the line and edge from when you saved it. Edge is our projection minus the line.
            </p>
          </div>
          <div className="slip-side">
            <SlipSummary
              items={slip.items}
              moved={onBoard ? picks.filter(({ changes }) => changes.some(({ kind }) => kind === "line-moved")).length : null}
            />
            <SharePanel card={toShareCard(slip.items, slate)} />
          </div>
        </div>
      ) : null}
    </div>
  );
}

function EmptySlip(): ReactElement {
  return (
    <section className="state-card">
      <h2 tabIndex={-1}>Nothing saved yet</h2>
      <p>Add picks from Daily Picks or any game page. They'll collect here for review and sharing.</p>
      <a className="pill-cta" href="/picks/">
        Browse Daily Picks
      </a>
    </section>
  );
}

function SlipPick({
  item,
  changes,
  board,
  onRemove,
}: {
  item: SlipItem;
  changes: readonly SlipChange[];
  board: Board;
  onRemove: () => void;
}): ReactElement {
  const player = slipPlayer(item);
  const text = slipText(item);
  const name = [player, text].filter(Boolean).join(" ");
  const tags = slipTags(item, changes);
  return (
    <li className="slip-pick" data-testid="slip-pick">
      {item.team ? <span className="team-badge">{item.team}</span> : null}
      <div className="slip-what">
        <p className="slip-player">{player}</p>
        {text ? <p className="slip-text">{text}</p> : null}
        <SlipGame item={item} board={board} name={name} />
      </div>
      {tags.length > 0 ? (
        <div className="slip-tags">
          {tags.map((tag) => (
            <span key={tag} className="tag">
              {tag}
            </span>
          ))}
        </div>
      ) : null}
      <p className="slip-edge">
        <b>{slipEdge(item) ?? "—"}</b> <span>Edge</span>
      </p>
      <button type="button" className="slip-remove" aria-label={`Remove ${name}`} onClick={onRemove}>
        ×
      </button>
    </li>
  );
}

function SlipGame({ item, board, name }: { item: SlipItem; board: Board; name: string }): ReactElement | null {
  const game = board.kind === "ready" ? board.value.games.find(({ game_id }) => game_id === item.gameId) : undefined;
  const day = item.dateEt && board.kind !== "loading" ? formatGameDay(item.dateEt) : undefined;
  const facts = [item.matchup, game?.tip_et ?? day].filter((fact) => fact !== undefined);
  const href = board.kind === "ready" && !game ? null : slipHref(item);
  if (facts.length === 0 && !href) {
    return null;
  }
  return (
    <p className="slip-game">
      {facts.map((fact, index) => (
        <Fragment key={fact}>
          {index > 0 ? " · " : null}
          <span>{fact}</span>
        </Fragment>
      ))}
      {facts.length > 0 && href ? " · " : null}
      {href ? (
        <a href={href} aria-label={`Details: ${name}`}>
          Details
        </a>
      ) : null}
    </p>
  );
}

function SlipSummary({ items, moved }: { items: readonly SlipItem[]; moved: number | null }): ReactElement {
  const count = (lean: SlipItem["lean"]): number => items.filter((item) => item.lean === lean).length;
  return (
    <section className="slip-summary" aria-label="Slip summary">
      <p>
        <b>{items.length}</b> {items.length === 1 ? "pick" : "picks"}
      </p>
      <p>
        <b>{`${count("Over")} / ${count("Under")}`}</b> over / under
      </p>
      <p>
        <b>{moved ?? "—"}</b> {moved === 1 ? "line moved" : "lines moved"}
      </p>
    </section>
  );
}
