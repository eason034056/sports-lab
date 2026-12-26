import { expect, test } from "@playwright/test";

import type { GateReport } from "../src/lib/schema";
import { syntheticGate } from "../src/lib/synthetic-fixtures";
import { expectAccessible, openPage, publishBoard } from "./board";
import { collisions, DESKTOP_WIDTHS, PHONE_WIDTHS, showWholePage, tightDecimals } from "./layout";

const PASSED = ["pts", "reb", "pra", "pr"];

/** Results that pass, that fall short, that have too few picks, and that have none. */
function mixedGate(): GateReport {
  const gate = syntheticGate();
  return {
    ...gate,
    as_of: "2026-12-21T20:00:00.000Z",
    cells: gate.cells.map((cell, index) => {
      if (cell.market === "stl") {
        return { ...cell, passed: false, n: 412, hit_rate: 0.5716 };
      }
      if (cell.market === "blk") {
        return { ...cell, passed: false, n: 0, hit_rate: null };
      }
      const passed = PASSED.includes(cell.market) && index % 8 !== 7;
      return { ...cell, passed, n: 9800 + index * 97, hit_rate: (passed ? 0.541 : 0.507) + (index % 5) / 400 };
    }),
  };
}

test("matches the approved Method page", async ({ page }, { project }) => {
  await publishBoard(page, { gate: mixedGate() });
  await openPage(page, "/method/");
  await expect(page.getByRole("heading", { name: "14 of 40 passed" })).toBeVisible();
  await expectAccessible(page);
  await showWholePage(page, Number(project.name));
  await expect(page).toHaveScreenshot("method.png");
});

test("keeps every step readable at every width", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "this test sets its own widths");
  await publishBoard(page, { gate: mixedGate() });
  await openPage(page, "/method/");
  await expect(page.getByRole("table")).toBeVisible();
  for (const width of [...PHONE_WIDTHS, ...DESKTOP_WIDTHS]) {
    await page.setViewportSize({ width, height: 844 });
    const parts = [".method-title span", ".method-title h2", ".method-formula span", ".method-formula small", ".method-formula b"];
    const rows = [".vig-row > span", ".vig-row b", ".vig-note", ".method-row-text p", ".method-score b", ".method-turns span", ".method-own"];
    const results = [".gate h3", ".gate-head p", ".gate th", ".gate td b", ".gate td span:not(.sr-only)", ".gate-note"];
    expect(await collisions(page, ".method-step", [...parts, ...rows, ...results]), `${width}px wide`).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${width}px wide`).toBeLessThanOrEqual(0);
  }
  expect(await tightDecimals(page.locator(".method"))).toEqual([]);
});

test("explains the method before any results are posted", async ({ page }) => {
  await publishBoard(page, { gate: null });
  await openPage(page, "/method/");
  await expect(page.getByText("The results aren't available right now.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2 })).toHaveCount(4);
  await expectAccessible(page);
});
