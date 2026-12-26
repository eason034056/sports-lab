import { expect, test } from "@playwright/test";

import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { expectAccessible, gateWithNoPasses, openPage, publishBoard } from "./board";
import { collisions, crowdedSlate, digitSpacing, DESKTOP_WIDTHS, PHONE_WIDTHS, showWholePage } from "./layout";

test("matches the approved Today page", async ({ page }, { project }) => {
  await publishBoard(page);
  await openPage(page, "/");
  await expectAccessible(page);
  await showWholePage(page, Number(project.name));
  await expect(page).toHaveScreenshot("today.png");
});

test("keeps every team name clear of the badges and the tip time", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "this test sets its own widths");
  await publishBoard(page, { slate: crowdedSlate(), gate: gateWithNoPasses() });
  await openPage(page, "/");
  await expect(page.locator(".game-card")).toHaveCount(30);
  for (const width of [...PHONE_WIDTHS, ...DESKTOP_WIDTHS]) {
    await page.setViewportSize({ width, height: 844 });
    const found = await collisions(page, ".game-card", [".team-badge", ".team-name", ".tip", ".eyebrow", ".read-line", ".tag"]);
    expect(found, `${width}px wide`).toEqual([]);
    const broken = await page.locator(".game-card .team-name").evaluateAll((names) =>
      names.filter((name) => name.getClientRects()[0]!.height > 1.5 * parseFloat(getComputedStyle(name).lineHeight)).map((name) => name.textContent),
    );
    expect(broken, `${width}px wide`).toEqual([]);
  }
});

test("keeps the top reads readable at every width", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "this test sets its own widths");
  await publishBoard(page, { slate: crowdedSlate(), gate: gateWithNoPasses() });
  await openPage(page, "/");
  await expect(page.getByTestId("top-read")).toHaveCount(3);
  for (const width of [...PHONE_WIDTHS, ...DESKTOP_WIDTHS]) {
    await page.setViewportSize({ width, height: 844 });
    const found = await collisions(page, ".top-read", ["h2", ".rank", ".tag", ".top-read-game", ".top-read-foot p:first-child", ".big-edge"]);
    expect(found, `${width}px wide`).toEqual([]);
  }
});

test("keeps 1.5 from looking like 15", async ({ page }) => {
  const slate = syntheticSlate();
  await publishBoard(page, {
    slate: {
      ...slate,
      props: slate.props.map((prop) => ({ ...prop, market: "fg3m" as const, prediction: 2.5, line: 1.5 })),
    },
  });
  await openPage(page, "/");
  for (const selector of [".top-read-foot p:first-child", ".read-line"]) {
    const spaces = await digitSpacing(page.locator(selector));
    expect(spaces.length, selector).toBeGreaterThan(2);
    expect(Math.min(...spaces), selector).toBeGreaterThan(0.75);
  }
});

test("slides through the top reads on a phone", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "only phones slide");
  await publishBoard(page);
  await openPage(page, "/");
  const cards = page.getByTestId("top-read");
  await expect(cards).toHaveCount(3);
  await expect(cards.nth(0)).toBeInViewport({ ratio: 1 });
  await expect(cards.nth(1)).toBeInViewport();
  await expect(cards.nth(2)).not.toBeInViewport();
  await cards.nth(2).focus();
  await expect(cards.nth(2)).toBeInViewport({ ratio: 1 });
});

test("opens the read that a card shows", async ({ page }) => {
  await publishBoard(page);
  await openPage(page, "/");
  await page.getByTestId("top-read").first().click();
  await expect(page).toHaveURL("/event/?gameId=syn-den-min&market=ast&player=Blake+Rowan");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
});
