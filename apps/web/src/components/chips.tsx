"use client";

import { useState, type ReactElement, type ReactNode } from "react";

import { MARKET_SHORT_LABELS, MORE_MARKETS, PRIMARY_MARKETS } from "../lib/domain";
import type { MarketId } from "../lib/schema";

export function Chip({
  pressed,
  onClick,
  children,
}: {
  pressed: boolean;
  onClick: () => void;
  children: ReactNode;
}): ReactElement {
  return (
    <button type="button" className={pressed ? "chip chip-on" : "chip"} aria-pressed={pressed} onClick={onClick}>
      {children}
    </button>
  );
}

/** Five markets, and five more behind a button. The chosen market always shows. */
export function MarketChips({
  value,
  onChange,
}: {
  value: MarketId | "all";
  onChange: (market: MarketId) => void;
}): ReactElement {
  const [showMore, setShowMore] = useState(() => MORE_MARKETS.some((id) => id === value));
  const markets = [...PRIMARY_MARKETS, ...MORE_MARKETS.filter((id) => showMore || id === value)];
  return (
    <>
      {markets.map((market) => (
        <Chip key={market} pressed={value === market} onClick={() => onChange(market)}>
          {MARKET_SHORT_LABELS[market]}
        </Chip>
      ))}
      <button type="button" className="chip" aria-expanded={showMore} onClick={() => setShowMore(!showMore)}>
        {showMore ? "Less" : "More"}
      </button>
    </>
  );
}
