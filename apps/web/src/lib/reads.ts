import { formatLean, latestByGame, lineState, rankByStandardizedEdge, type Side } from "./derive";
import type { Prop, Slate } from "./schema";

/** A prop where the projection is on one side of a posted line. */
export type Read = { prop: Prop; side: Side; line: number; edge: number };

export function toRead(prop: Prop): Read | null {
  const state = lineState(prop);
  if (state.kind === "unposted" || state.lean === "push") {
    return null;
  }
  return { prop, side: state.lean, line: state.line, edge: state.edge };
}

/** Every read in each game's newest snapshot, best first. Today and Picks count the same list. */
export function rankedReads(slate: Slate): Read[] {
  return rankByStandardizedEdge(latestByGame(slate.props))
    .map(toRead)
    .filter((read) => read !== null);
}

export function readText({ side, line }: Read, market: string): string {
  return `${formatLean(side)} ${line.toFixed(1)} ${market}`;
}
