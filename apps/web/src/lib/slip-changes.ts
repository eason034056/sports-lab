import { latestByGame, lineState, type Side } from "./derive";
import type { Prop, Slate } from "./schema";
import { stablePropId, type SlipItem } from "./slip-types";

export type SlipChange =
  | { kind: "off-board" }
  | { kind: "line-removed" }
  | { kind: "line-moved"; line: number }
  | { kind: "read-flipped"; side: Side }
  | { kind: "read-gone" };

export function propsOnBoard(slate: Slate): ReadonlyMap<string, Prop> {
  return new Map(latestByGame(slate.props).map((prop) => [stablePropId(prop.prop_id), prop]));
}

export function readWhenSaved({ edge }: SlipItem): Side | null {
  if (edge === undefined || edge === 0) {
    return null;
  }
  return edge > 0 ? "over" : "under";
}

/** Compare a saved pick with the same prop on tonight's board. */
export function slipChanges(item: SlipItem, prop: Prop | undefined): SlipChange[] {
  if (prop === undefined) {
    return [{ kind: "off-board" }];
  }
  const now = lineState(prop);
  if (now.kind === "unposted") {
    return [{ kind: "line-removed" }];
  }
  const changes: SlipChange[] = [];
  if (item.line !== undefined && item.line !== now.line) {
    changes.push({ kind: "line-moved", line: now.line });
  }
  const before = readWhenSaved(item);
  if (before !== null && now.lean !== before) {
    changes.push(now.lean === "push" ? { kind: "read-gone" } : { kind: "read-flipped", side: now.lean });
  }
  return changes;
}
