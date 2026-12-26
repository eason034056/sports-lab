import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { gamelogPath } from "../src/lib/paths";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";

describe("SPO-210 game-log date key", () => {
  it("requests team logs under the published slate date", () => {
    const slate = syntheticSlate();
    const eventRoute = readFileSync(
      path.join(import.meta.dirname, "../src/components/event-route.tsx"),
      "utf8",
    );
    expect(eventRoute).toContain("loadGamelog(slate.date_et, game.away_abbr)");
    expect(eventRoute).toContain("loadGamelog(slate.date_et, game.home_abbr)");
    expect(gamelogPath(slate.date_et, "POR")).toBe(
      `/data/v1/public/gamelog/${slate.date_et}/POR.json`,
    );
    expect(gamelogPath("2026-12-26", "POR")).toBe("/data/v1/public/gamelog/2026-12-26/POR.json");
  });
});
