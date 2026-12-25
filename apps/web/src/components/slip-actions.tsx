"use client";

import type { ReactElement } from "react";

import { formatLean, type Side } from "../lib/derive";
import { MARKET_LABELS } from "../lib/domain";
import { toRead, type Read } from "../lib/reads";
import type { Game, Prop } from "../lib/schema";
import { buildSlipItem, useSlip, type SlipItem } from "../lib/slip";

function savedSide(item: SlipItem): Side | null {
  return item.lean === "Over" ? "over" : item.lean === "Under" ? "under" : null;
}

function slipItem({ prop, line, edge }: Read, side: Side, game: Game): SlipItem {
  return buildSlipItem({
    propId: prop.prop_id,
    player: prop.player,
    market: prop.market,
    point: prop.snapshot_point,
    prediction: prop.prediction,
    team: prop.team,
    gameId: prop.game_id,
    line,
    edge,
    lean: side,
    matchup: `${game.away_abbr} @ ${game.home_abbr}`,
  });
}

/** The read's side first, then the other. The slip holds one of them at most. */
export function SlipActions({ prop, game, note }: { prop: Prop; game: Game; note?: string }): ReactElement | null {
  const slip = useSlip();
  const read = toRead(prop);
  const item = slip.items.find(({ propId }) => propId === prop.prop_id);
  const who = `${prop.player} ${MARKET_LABELS[prop.market]}`;
  const remove = (): void => slip.remove(prop.prop_id);

  if (read === null) {
    if (item === undefined) {
      return null;
    }
    const text = [item.lean, item.line?.toFixed(1), item.lean ? "in slip" : "In slip"].filter(Boolean).join(" ");
    return <SlipButton saved text={text} label={`${text}: ${who}, remove`} note={note} onClick={remove} />;
  }

  const saved = item ? (savedSide(item) ?? read.side) : null;
  const other = read.side === "over" ? "under" : "over";
  const main = `${formatLean(read.side)} ${(saved === read.side ? (item?.line ?? read.line) : read.line).toFixed(1)}`;
  const mainText = saved === read.side ? `${main} in slip` : `Add ${main} to slip`;
  const otherText = saved === other ? `${formatLean(other)} in slip` : `${formatLean(other)} instead`;
  return (
    <>
      <SlipButton
        saved={saved === read.side}
        text={mainText}
        label={saved === read.side ? `${mainText}: ${who}, remove` : `${mainText}: ${who}`}
        note={note}
        onClick={saved === read.side ? remove : () => slip.save(slipItem(read, read.side, game))}
      />
      <SlipButton
        minor
        saved={saved === other}
        text={otherText}
        label={saved === other ? `${otherText}: ${who}, remove` : `${otherText}: ${who}`}
        onClick={saved === other ? remove : () => slip.save(slipItem(read, other, game))}
      />
    </>
  );
}

function SlipButton({
  saved,
  minor = false,
  text,
  label,
  note,
  onClick,
}: {
  saved: boolean;
  minor?: boolean;
  text: string;
  label: string;
  note?: string | undefined;
  onClick: () => void;
}): ReactElement {
  const look = saved ? "slip-choice-saved" : minor ? "slip-choice-minor" : "slip-choice-main";
  return (
    <button type="button" className={`slip-choice ${look}`} aria-label={label} onClick={onClick}>
      <span>
        {saved ? <span className="slip-check">✓ </span> : null}
        {text}
      </span>
      {note ? <span className="slip-choice-note">{` ${note}`}</span> : null}
    </button>
  );
}

/** The slip buttons, always in reach at the bottom of a phone. */
export function SlipBar({ prop, game }: { prop: Prop; game: Game }): ReactElement | null {
  const slip = useSlip();
  if (toRead(prop) === null && !slip.has(prop.prop_id)) {
    return null;
  }
  return (
    <div className="slip-bar" data-testid="slip-bar">
      <SlipActions prop={prop} game={game} note={`${prop.player} · ${MARKET_LABELS[prop.market]}`} />
    </div>
  );
}
