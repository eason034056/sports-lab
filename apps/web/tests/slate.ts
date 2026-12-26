import type { Prop, Slate } from "../src/lib/schema";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";

const DEFAULTS: Prop = {
  prop_id: "default",
  game_id: "syn-den-min",
  snapshot_point: "3h",
  player: "Drew Lane",
  team: "MIN",
  position: "G",
  market: "pts",
  prediction: 25,
  line: 24.5,
  l10_hits: 7,
  l10_n: 10,
  l10_pushes: 0,
  std_10: 5,
  as_of: "2026-11-10T14:42:00.000Z",
};

/** The sample games, with only the given props. */
export function slateWith(...props: Partial<Prop>[]): Slate {
  return {
    ...syntheticSlate(),
    props: props.map((prop, index) => ({ ...DEFAULTS, prop_id: `prop-${index}`, ...prop })),
  };
}
