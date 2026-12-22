import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import {
  currentGamePointPath,
  gamePointPath,
  gamelogPath,
  gatePath,
  latestSlatePath,
  slatePath,
} from "../src/lib/paths";
import {
  loadGamePoint,
  loadGamelog,
  loadGate,
  loadLatestSlate,
  loadSlateByDate,
  type JsonFetch,
} from "../src/lib/load-public";

const fixtureDir = path.join(import.meta.dirname, "fixtures", "synthetic");

function fixtureResponse(name: string): Response {
  const body = readFileSync(path.join(fixtureDir, name), "utf8");
  return new Response(body, {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

function fetchRoutes(routes: Record<string, Response | number>): JsonFetch {
  return async (input: string) => {
    const route = routes[input];
    if (route instanceof Response) {
      return route;
    }
    return new Response("missing", { status: route ?? 404 });
  };
}

describe("public paths", () => {
  it("builds the versioned public URLs", () => {
    expect(latestSlatePath()).toBe("/data/v1/public/latest/slate.json");
    expect(slatePath("2026-11-10")).toBe("/data/v1/public/slates/2026-11-10.json");
    expect(gamePointPath("syn-bos-nyk", "6h")).toBe("/data/v1/public/games/syn-bos-nyk/6h.json");
    expect(currentGamePointPath("syn-bos-nyk", "6h")).toBe(
      "/data/v1/public/latest/games/syn-bos-nyk/6h.json",
    );
    expect(gatePath()).toBe("/data/v1/public/gate.json");
    expect(gamelogPath("2026-11-09", "NYK")).toBe("/data/v1/public/gamelog/2026-11-09/NYK.json");
  });

  it("refuses path pieces that could escape the public prefix", () => {
    expect(() => slatePath("../secrets")).toThrow(/date/);
    expect(() => gamePointPath("syn bos", "6h")).toThrow(/game/);
    expect(() => gamelogPath("2026-11-09", "../NYK")).toThrow(/team/);
  });
});

describe("loaders", () => {
  it("reads a live slate when the file is published", async () => {
    const loaded = await loadLatestSlate(
      fetchRoutes({ [latestSlatePath()]: fixtureResponse("slate.json") }),
    );
    expect(loaded.source).toBe("live");
    expect(loaded.value.props[0]?.player).toBe("Casey North");
    expect(loaded.value.sample).toBe(true);
  });

  it("falls back to the synthetic slate on 404", async () => {
    const loaded = await loadLatestSlate(fetchRoutes({}));
    expect(loaded.source).toBe("synthetic");
    expect(loaded.value.sample).toBe(true);
    expect(loaded.value.games.length).toBe(6);
    expect(loaded.value.props.some((prop) => prop.line === null)).toBe(true);
  });

  it("does not replace a published slate that fails validation", async () => {
    const fetchImpl = fetchRoutes({
      [latestSlatePath()]: new Response(JSON.stringify({ sample: false }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    });
    await expect(loadLatestSlate(fetchImpl)).rejects.toThrow();
  });

  it("falls back when the body is not JSON", async () => {
    const loaded = await loadLatestSlate(
      fetchRoutes({
        [latestSlatePath()]: new Response("<html>missing</html>", {
          status: 200,
          headers: { "content-type": "text/html" },
        }),
      }),
    );
    expect(loaded.source).toBe("synthetic");
  });

  it("loads a dated slate, a game point with books, the gate, and a game log", async () => {
    const slate = await loadSlateByDate(
      "2026-11-10",
      fetchRoutes({ [slatePath("2026-11-10")]: fixtureResponse("slate.json") }),
    );
    expect(slate.value.date_et).toBe("2026-11-10");

    const game = await loadGamePoint(
      "syn-bos-nyk",
      "6h",
      fetchRoutes({ [gamePointPath("syn-bos-nyk", "6h")]: fixtureResponse("game-point.json") }),
    );
    expect(game.value.props[0]?.books[0]?.bookmaker).toBe("DraftKings");

    const current = await loadGamePoint(
      "syn-bos-nyk",
      "6h",
      fetchRoutes({
        [currentGamePointPath("syn-bos-nyk", "6h")]: fixtureResponse("game-point.json"),
        [gamePointPath("syn-bos-nyk", "6h")]: new Response("stale", { status: 200 }),
      }),
    );
    expect(current.source).toBe("live");
    expect(current.value.props[0]?.books[0]?.bookmaker).toBe("DraftKings");

    const missed = await loadGamePoint("syn-bos-nyk", "1h", fetchRoutes({}));
    expect(missed.source).toBe("synthetic");
    const posted = missed.value.props.filter((prop) => prop.line !== null);
    const unposted = missed.value.props.filter((prop) => prop.line === null);
    expect(posted.length).toBeGreaterThan(0);
    expect(unposted.length).toBeGreaterThan(0);
    expect(posted.every((prop) => prop.books.length === 5)).toBe(true);
    expect(unposted.every((prop) => prop.books.length === 0)).toBe(true);
    expect(posted[0]?.books.map((book) => book.bookmaker)).toEqual([
      "DraftKings",
      "FanDuel",
      "BetMGM",
      "Caesars",
      "ESPN BET",
    ]);
    expect(posted.some((prop) => prop.books.some((book) => book.over_odds !== null && book.over_odds > 0))).toBe(true);

    const gate = await loadGate(fetchRoutes({ [gatePath()]: fixtureResponse("gate.json") }));
    expect(gate.value.cells).toHaveLength(40);

    const log = await loadGamelog(
      "2026-11-09",
      "NYK",
      fetchRoutes({ [gamelogPath("2026-11-09", "NYK")]: fixtureResponse("gamelog.json") }),
    );
    expect(log.value.team).toBe("NYK");
  });
});
