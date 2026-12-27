import { expect, test } from "@playwright/test";

import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { expectAccessible, gateWithNoPasses, openPage, publishBoard } from "./board";
import { collisions, crowdedSlate, digitSpacing, DESKTOP_WIDTHS, PHONE_WIDTHS, showWholePage } from "./layout";

/** Tonight's games with as many props as a full fifteen-game night. */
function busySlate(count: number) {
  const slate = syntheticSlate();
  const row = slate.props.find((prop) => prop.snapshot_point === "3h" && prop.market === "reb");
  if (!row) {
    throw new Error("the sample board has no 3h rebounds");
  }
  const props = Array.from({ length: count }, (_, index) => ({
    ...row,
    prop_id: `busy-${index}`,
    player: `Player ${index + 1}`,
    prediction: 25 + index / 100,
    line: 24.5,
  }));
  return { ...slate, props };
}

/** One pick in each state: saved, over, under, no side, no line, a long name, and with and without the label. */
function mixedSlate() {
  const slate = syntheticSlate();
  const shown = new Set([
    "blake-rowan-ast-3h",
    "drew-lane-pts-3h",
    "jordan-hale-pts-1h",
    "alexander-kingsley-rowan-fg3m-1h",
    "quinn-vale-reb-3h",
    "riley-west-reb-3h",
    "sam-ortiz-stl-6h",
    "reese-cole-fg3m-3h",
  ]);
  const props = slate.props
    .filter(({ prop_id }) => shown.has(prop_id))
    .map((prop) => (prop.market === "stl" ? { ...prop, line: prop.prediction } : prop));
  return { ...slate, props };
}

test("matches the approved Picks page", async ({ page }, { project }) => {
  await publishBoard(page, { slate: mixedSlate() });
  await openPage(page, "/picks/");
  await expect(page.getByTestId("pick-row")).toHaveCount(8);
  await expect(page.locator(".status-tag")).toHaveCount(0);
  await page.getByRole("button", { name: "Add Blake Rowan assists to slip" }).click();
  await page.getByRole("heading", { level: 1 }).hover();
  await expectAccessible(page);
  await showWholePage(page, Number(project.name));
  await expect(page).toHaveScreenshot("picks.png");
});

test("matches the approved end of the list", async ({ page }) => {
  await publishBoard(page, { gate: gateWithNoPasses() });
  await openPage(page, "/picks/");
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await expect(page.getByRole("button", { name: "Show all 120 picks" })).toBeInViewport();
  await expectAccessible(page);
  await expect(page).toHaveScreenshot("picks-end.png");
});

test("keeps every pick readable at every width", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "this test sets its own widths");
  await publishBoard(page, { slate: crowdedSlate(), gate: gateWithNoPasses() });
  await openPage(page, "/picks/");
  await page.getByRole("button", { name: /^Add/ }).first().click();
  await expect(page.getByTestId("pick-row")).toHaveCount(30);
  for (const width of [...PHONE_WIDTHS, ...DESKTOP_WIDTHS]) {
    await page.setViewportSize({ width, height: 844 });
    const parts = [".pick-rank", ".team-badge", ".pick-name a", ".pick-game", ".pick-text", ".tag", ".pick-edge", ".slip-add"];
    const found = await collisions(page, ".pick-row", parts);
    expect(found, `${width}px wide`).toEqual([]);
  }
});

test("keeps 1.5 from looking like 15", async ({ page }) => {
  const slate = syntheticSlate();
  await publishBoard(page, {
    slate: { ...slate, props: slate.props.map((prop) => ({ ...prop, market: "fg3m" as const, prediction: 1.5, line: 1.5 })) },
  });
  await openPage(page, "/picks/");
  for (const selector of [".pick-text", ".pick-tags .tag"]) {
    expect(Math.min(...(await digitSpacing(page.locator(selector)))), selector).toBeGreaterThan(0.75);
  }
});

test("opens the exact player and market from anywhere on a pick", async ({ page }) => {
  await publishBoard(page);
  await openPage(page, "/picks/");
  await page.getByRole("button", { name: "More" }).click();
  await page.getByRole("button", { name: "STL" }).click();
  const pick = page.getByTestId("pick-row").filter({ hasText: "Taylor Moss" });
  const box = await pick.boundingBox();
  await pick.click({ position: { x: (box?.width ?? 0) / 2, y: (box?.height ?? 0) - 4 } });
  await expect(page).toHaveURL("/event/?gameId=syn-sas-dal&market=stl&player=Taylor+Moss&from=picks");
  await expect(page.getByRole("button", { name: /^Taylor Moss / })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("event-read").getByRole("heading", { level: 3 })).toHaveText("Over 1.0 steals");
});

test("comes back to Picks from a pick's game", async ({ page }) => {
  await publishBoard(page);
  await openPage(page, "/picks/");
  await page.getByRole("link", { name: /^Drew Lane, .* points$/ }).click();
  await page.getByRole("link", { name: "All picks" }).click();
  await expect(page).toHaveURL("/picks/");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Daily Picks");
});

test("adds a pick to the slip without leaving the page", async ({ page }) => {
  await publishBoard(page);
  await openPage(page, "/picks/");
  await page.getByRole("button", { name: "Add Drew Lane points to slip" }).click();
  await expect(page.getByRole("button", { name: "In slip: remove Drew Lane points" })).toHaveText("✓ In slip");
  await expect(page).toHaveURL("/picks/");
});

test("continues from the fifty-first pick after Show all", async ({ page }) => {
  await publishBoard(page, { slate: busySlate(120) });
  await openPage(page, "/picks/");
  const showAll = page.getByRole("button", { name: "Show all 120 picks" });
  await showAll.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("pick-row")).toHaveCount(120);
  const next = page.getByTestId("pick-row").nth(50).getByRole("link");
  await expect(next).toBeFocused();
  await expect(next).toBeInViewport();
});

test("gives every control a 40px target on a phone", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "touch targets matter on phones");
  await publishBoard(page, { slate: busySlate(60) });
  await openPage(page, "/picks/");
  await page.getByRole("button", { name: "More" }).click();
  const controls = page.getByRole("main").locator("button, input, select");
  const small = await controls.evaluateAll((elements) =>
    elements
      .map((element) => ({ name: element.textContent, box: element.getBoundingClientRect() }))
      .filter(({ box }) => Math.min(box.width, box.height) < 40)
      .map(({ name, box }) => `${name} is ${box.width} by ${box.height}`),
  );
  expect(small).toEqual([]);
});

test("slides through the markets on a phone", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "only phones slide");
  await publishBoard(page);
  await openPage(page, "/picks/");
  await page.getByRole("button", { name: "More" }).click();
  const last = page.getByRole("button", { name: "R+A", exact: true });
  await expect(last).not.toBeInViewport();
  await last.focus();
  await expect(last).toBeInViewport({ ratio: 1 });
});
