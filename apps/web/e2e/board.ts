import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

import { snapshotPointSchema, type Gamelog, type GateReport, type Slate } from "../src/lib/schema";
import {
  syntheticGamePoint,
  syntheticGamelog,
  syntheticGate,
  syntheticSlate,
} from "../src/lib/synthetic-fixtures";

/** Every snapshot due by this time is posted. */
export const ON_TIME = "2026-11-10T16:45:00-05:00";

/** The Spurs game has been missing its 3h snapshot for 45 minutes. */
export const SPURS_BEHIND = "2026-11-10T18:15:00-05:00";

export function gateWithNoPasses(): GateReport {
  const gate = syntheticGate();
  return { ...gate, cells: gate.cells.map((cell) => ({ ...cell, passed: false })) };
}

/** A whole season for a full roster, with every name long. */
export function fullSeason(through: string, team: string): Gamelog {
  const log = syntheticGamelog(through, team);
  const player = log.players[0];
  const last = player?.games[0];
  if (!player || !last) {
    throw new Error("the sample log is empty");
  }
  const games = Array.from({ length: 82 }, (_, index) => ({
    ...last,
    minutes: 34.5,
    date_et: new Date(Date.UTC(2026, 10, 9 - index * 2)).toISOString().slice(0, 10),
    opponent: ["BOS", "ATL", "OKC", "MIN"][index % 4] ?? "BOS",
    home: index % 3 === 0,
    starter: index % 5 !== 0,
    stats: { ...last.stats, pts: 8 + ((index * 7) % 45) },
  }));
  const teammates = Array.from({ length: 17 }, (_, rank) => ({
    ...player,
    player: `Alexander Kingsley-Rowan ${rank + 1}`,
    games: games.map((game, index) => ({ ...game, minutes: index % (rank + 2) === 0 ? 0 : 36 - rank })),
  }));
  return { ...log, players: [{ ...player, games }, ...teammates] };
}

type Published = { now: string; slate: Slate; gate: GateReport | null; gamelog: typeof syntheticGamelog };

function publishedJson(pathname: string, { slate, gate, gamelog }: Published): unknown {
  if (pathname === "latest/slate.json") {
    return slate;
  }
  if (pathname === "gate.json") {
    return gate;
  }
  const game = /^latest\/games\/([^/]+)\/([^/]+)\.json$/.exec(pathname);
  if (game) {
    return syntheticGamePoint(game[1] ?? "", snapshotPointSchema.parse(game[2]), slate);
  }
  const log = /^latest\/gamelog\/([^/]+)\.json$/.exec(pathname);
  if (log) {
    return gamelog(slate.date_et, log[1] ?? "");
  }
  return null;
}

/** Serve a board through the production loader, at a fixed time. */
export async function publishBoard(page: Page, board: Partial<Published> = {}): Promise<void> {
  const published = { now: ON_TIME, slate: syntheticSlate(), gate: syntheticGate(), gamelog: syntheticGamelog, ...board };
  await page.clock.setFixedTime(new Date(published.now));
  await page.route("**/data/v1/public/**", async (route) => {
    const json = publishedJson(new URL(route.request().url()).pathname.replace("/data/v1/public/", ""), published);
    await (json === null ? route.fulfill({ status: 403 }) : route.fulfill({ json: { ...json, sample: false } }));
  });
}

export async function openPage(page: Page, url: string): Promise<void> {
  await page.goto(url);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
}

/** Fail on the accessibility problems that block people, within `area`. */
export async function expectAccessible(page: Page, area = "body"): Promise<void> {
  const { violations } = await new AxeBuilder({ page }).include(area).analyze();
  const blocking = violations.filter(({ impact }) => impact === "serious" || impact === "critical");
  expect(blocking.map(({ id, nodes }) => `${id}: ${nodes.map((node) => node.html).join(" | ")}`)).toEqual([]);
}
