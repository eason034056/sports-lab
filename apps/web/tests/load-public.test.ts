import { readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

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
  type Loaded,
} from "../src/lib/load-public";

afterEach(() => {
  vi.unstubAllEnvs();
});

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

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
}

function valueOf<T>(loaded: Loaded<T>): T {
  if (loaded.kind !== "ready") {
    throw new Error(`expected a loaded value, got ${loaded.kind}`);
  }
  return loaded.value;
}

function droppedBody(): Response {
  const body = new ReadableStream({
    start(controller) {
      controller.error(new TypeError("network error"));
    },
  });
  return new Response(body, { status: 200 });
}

describe("loaders", () => {
  it("reads every published file", async () => {
    const slate = await loadLatestSlate(fetchRoutes({ [latestSlatePath()]: fixtureResponse("slate.json") }));
    expect(valueOf(slate).props[0]?.player).toBe("Casey North");

    const dated = await loadSlateByDate(
      "2026-11-10",
      fetchRoutes({ [slatePath("2026-11-10")]: fixtureResponse("slate.json") }),
    );
    expect(valueOf(dated).date_et).toBe("2026-11-10");

    const gate = await loadGate(fetchRoutes({ [gatePath()]: fixtureResponse("gate.json") }));
    expect(valueOf(gate).cells).toHaveLength(40);

    const log = await loadGamelog(
      "2026-11-09",
      "NYK",
      fetchRoutes({ [gamelogPath("2026-11-09", "NYK")]: fixtureResponse("gamelog.json") }),
    );
    expect(valueOf(log).team).toBe("NYK");
  });

  it.each([403, 404])("reads a %s as a file that is not posted yet", async (status) => {
    expect(await loadLatestSlate(fetchRoutes({ [latestSlatePath()]: status }))).toEqual({ kind: "not-posted" });
  });

  it.each([429, 500, 503])("reads a %s as an unreachable site", async (status) => {
    expect(await loadLatestSlate(fetchRoutes({ [latestSlatePath()]: status }))).toEqual({ kind: "unreachable" });
  });

  it("reads a failed request and a dropped download as unreachable", async () => {
    const offline: JsonFetch = async () => {
      throw new TypeError("Failed to fetch");
    };
    expect(await loadLatestSlate(offline)).toEqual({ kind: "unreachable" });
    expect(await loadLatestSlate(async () => droppedBody())).toEqual({ kind: "unreachable" });
  });

  it("reads a body that is not JSON or breaks the schema as invalid", async () => {
    const html = new Response("<html>missing</html>", { status: 200 });
    expect(await loadLatestSlate(async () => html)).toEqual({ kind: "invalid" });
    expect(await loadLatestSlate(async () => jsonResponse({ sample: false }))).toEqual({ kind: "invalid" });
  });

  it("does not hide a programming error behind a load state", async () => {
    const broken: JsonFetch = async () => {
      throw new RangeError("bug");
    };
    await expect(loadLatestSlate(broken)).rejects.toThrow("bug");
  });
});

describe("game point files", () => {
  const current = currentGamePointPath("syn-bos-nyk", "6h");
  const versioned = gamePointPath("syn-bos-nyk", "6h");

  it("prefers the current file over the first published copy", async () => {
    const loaded = await loadGamePoint(
      "syn-bos-nyk",
      "6h",
      fetchRoutes({ [current]: fixtureResponse("game-point.json"), [versioned]: jsonResponse({}) }),
    );
    expect(valueOf(loaded).props[0]?.books[0]?.bookmaker).toBe("DraftKings");
  });

  it("uses the first published copy when there is no current file", async () => {
    const loaded = await loadGamePoint(
      "syn-bos-nyk",
      "6h",
      fetchRoutes({ [current]: 403, [versioned]: fixtureResponse("game-point.json") }),
    );
    expect(valueOf(loaded).snapshot_point).toBe("6h");
  });

  it("does not pass off the first copy as current when the current file fails", async () => {
    const routes = { [versioned]: fixtureResponse("game-point.json") };
    expect(await loadGamePoint("syn-bos-nyk", "6h", fetchRoutes({ ...routes, [current]: 500 }))).toEqual({
      kind: "unreachable",
    });
    expect(
      await loadGamePoint("syn-bos-nyk", "6h", fetchRoutes({ ...routes, [current]: jsonResponse({}) })),
    ).toEqual({ kind: "invalid" });
  });

  it("is not posted when neither file exists", async () => {
    expect(await loadGamePoint("syn-bos-nyk", "1h", fetchRoutes({}))).toEqual({ kind: "not-posted" });
  });
});

describe("sample data", () => {
  const neverFetch: JsonFetch = async () => {
    throw new Error("sample mode must not read the network");
  };

  it("serves every loader from fixtures when the build flag is on", async () => {
    vi.stubEnv("NEXT_PUBLIC_SAMPLE_DATA", "1");
    expect(valueOf(await loadLatestSlate(neverFetch)).sample).toBe(true);
    expect(valueOf(await loadSlateByDate("2026-11-10", neverFetch)).sample).toBe(true);
    expect(valueOf(await loadGamePoint("syn-bos-nyk", "3h", neverFetch)).sample).toBe(true);
    expect(valueOf(await loadGate(neverFetch)).sample).toBe(true);
    expect(valueOf(await loadGamelog("2026-11-10", "NYK", neverFetch)).sample).toBe(true);
  });

  it.each(["", "0", "true"])("stays off when the flag is %j", async (flag) => {
    vi.stubEnv("NEXT_PUBLIC_SAMPLE_DATA", flag);
    expect(await loadLatestSlate(fetchRoutes({}))).toEqual({ kind: "not-posted" });
  });
});
