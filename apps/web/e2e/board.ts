import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

import { snapshotPointSchema, type Slate } from "../src/lib/schema";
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

function publishedJson(pathname: string, slate: Slate): unknown {
  if (pathname === "latest/slate.json") {
    return slate;
  }
  if (pathname === "gate.json") {
    return syntheticGate();
  }
  const game = /^latest\/games\/([^/]+)\/([^/]+)\.json$/.exec(pathname);
  if (game) {
    return syntheticGamePoint(game[1] ?? "", snapshotPointSchema.parse(game[2]));
  }
  const log = /^gamelog\/([^/]+)\/([^/]+)\.json$/.exec(pathname);
  if (log) {
    return syntheticGamelog(log[1] ?? "", log[2] ?? "");
  }
  return null;
}

/** Serve a board through the production loader, at a fixed time. */
export async function publishBoard(page: Page, now: string = ON_TIME, slate: Slate = syntheticSlate()): Promise<void> {
  await page.clock.setFixedTime(new Date(now));
  await page.route("**/data/v1/public/**", async (route) => {
    const json = publishedJson(new URL(route.request().url()).pathname.replace("/data/v1/public/", ""), slate);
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
