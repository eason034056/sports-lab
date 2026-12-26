import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { gamelogPath } from "../src/lib/paths";

describe("SPO-210 game-log latest key", () => {
  it("requests team logs under the dateless latest prefix", () => {
    const eventRoute = readFileSync(
      path.join(import.meta.dirname, "../src/components/event-route.tsx"),
      "utf8",
    );
    expect(eventRoute).toContain("loadGamelog(game.away_abbr)");
    expect(eventRoute).toContain("loadGamelog(game.home_abbr)");
    expect(gamelogPath("POR")).toBe("/data/v1/public/latest/gamelog/POR.json");
  });
});
