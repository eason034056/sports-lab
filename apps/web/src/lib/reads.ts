import { formatLean, lineState, type Side } from "./derive";
import { MARKET_LABELS } from "./domain";
import type { Prop } from "./schema";

/** A prop where the projection is on one side of a posted line. */
export type Read = { prop: Prop; side: Side; line: number; edge: number };

export function toRead(prop: Prop): Read | null {
  const state = lineState(prop);
  if (state.kind === "unposted" || state.lean === "push") {
    return null;
  }
  return { prop, side: state.lean, line: state.line, edge: state.edge };
}

export function readText({ side, line }: Read, market: string): string {
  return `${formatLean(side)} ${line.toFixed(1)} ${market}`;
}

export function propText(prop: Prop): string {
  const label = MARKET_LABELS[prop.market];
  const read = toRead(prop);
  if (read) {
    return readText(read, label);
  }
  return prop.line === null ? `No line yet · ${label}` : `No side at ${prop.line.toFixed(1)} ${label}`;
}
