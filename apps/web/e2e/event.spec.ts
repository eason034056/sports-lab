import { expect, test, type Page } from "@playwright/test";

import type { Slate } from "../src/lib/schema";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { expectAccessible, gateWithNoPasses, openPage, publishBoard, SPURS_BEHIND } from "./board";
import { collisions, digitSpacing, DESKTOP_WIDTHS, PHONE_WIDTHS, showWholePage, tightDecimals } from "./layout";

const CASEY = "/event/?gameId=syn-bos-nyk&market=pts&player=Casey+North";

/** The Spurs game with as many players as a real one. Every other name is long, and the last player ranks last. */
function fullGame(): Slate {
  const slate = syntheticSlate();
  const row = slate.props.find(({ prop_id }) => prop_id === "sam-ortiz-stl-6h");
  if (!row) {
    throw new Error("the sample board has no Sam Ortiz steals");
  }
  const props = Array.from({ length: 20 }, (_, index) => ({
    ...row,
    prop_id: `full-${index + 1}`,
    player: index % 2 ? `Player ${index + 1}` : `Alexander Kingsley-Rowan ${index + 1}`,
    team: index % 2 ? "SAS" : "DAL",
    position: "F-C" as const,
    prediction: 31.5 - index / 2,
    line: 11.5,
    std_10: 12,
  }));
  return { ...slate, props };
}

const LAST_PLAYER = "/event/?gameId=syn-sas-dal&market=stl&player=Player+20";

function card(page: Page, player: string) {
  return page.getByRole("list", { name: "2 · Player" }).getByRole("button", { name: new RegExp(`^${player} `) });
}

async function scrollToEnd(page: Page): Promise<void> {
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
}

/** The game log gets its new design, and its pictures, in the next change. */
async function hideGameLog(page: Page): Promise<void> {
  await page.addStyleTag({ content: "#event-log { display: none }" });
}

test("matches the approved Event page", async ({ page }, { project }) => {
  await publishBoard(page);
  await openPage(page, CASEY);
  await expectAccessible(page);
  await hideGameLog(page);
  await showWholePage(page, Number(project.name));
  await expect(page).toHaveScreenshot("event.png");
});

test("matches the approved full game", async ({ page }) => {
  await publishBoard(page, { now: SPURS_BEHIND, slate: fullGame(), gate: gateWithNoPasses() });
  await openPage(page, LAST_PLAYER);
  await page.getByRole("button", { name: /^Under instead/ }).click();
  await page.getByRole("heading", { level: 1 }).hover();
  await expectAccessible(page);
  await hideGameLog(page);
  await expect(page).toHaveScreenshot("event-full-game.png");
});

test("matches the approved prices on a phone", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "only phones have tabs");
  await publishBoard(page);
  await openPage(page, CASEY);
  await page.getByRole("tab", { name: "Odds" }).click();
  await expectAccessible(page);
  await expect(page).toHaveScreenshot("event-prices.png");
});

test("keeps everything readable at every width", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "this test sets its own widths");
  await publishBoard(page, { now: SPURS_BEHIND, slate: fullGame(), gate: gateWithNoPasses() });
  await openPage(page, LAST_PLAYER.replace("Player+20", "Alexander+Kingsley-Rowan+1"));
  await expect(card(page, "Alexander Kingsley-Rowan 1")).toHaveAttribute("aria-pressed", "true");
  for (const saved of [false, true]) {
    if (saved) {
      await page.setViewportSize({ width: 1280, height: 844 });
      await page.getByRole("button", { name: /^Under instead/ }).click();
    }
    for (const width of [...PHONE_WIDTHS, ...DESKTOP_WIDTHS]) {
      await page.setViewportSize({ width, height: 844 });
      const wide = width > 800;
      const found = [
        ...(await collisions(page, ".event-title", ["h1", ".event-teams span:last-child", ".event-when", ".event-stamp > *"])),
        ...(wide ? await collisions(page, ".stat-chips", [".chip"]) : []),
        ...(await collisions(page, ".player-card", [".player-name", ".player-team", ".player-line", ".player-lean"])),
        ...(await collisions(page, ".read-main", [...(wide ? [".step-title"] : []), ".read-who", ".tag", "h3", ".read-summary", ".edge p span", ".edge b", ".edge-note", ".slip-choice"])),
        ...(await collisions(page, ".signal", [".signal-label", ".signal-detail", ".signal-value", ".signal-verdict"])),
        ...(await collisions(page, ".slip-bar", [".slip-choice"])),
      ];
      expect(found, `${width}px wide, ${saved ? "saved" : "not saved"}`).toEqual([]);
      const cut = await page.locator(".slip-choice > span:first-child, .player-lean, .chip").evaluateAll((labels) =>
        labels.filter((label) => label.scrollWidth > label.clientWidth + 1 && label.clientWidth > 0).map((label) => label.textContent),
      );
      expect(cut, `${width}px wide`).toEqual([]);
    }
  }
});

test("keeps the prices readable at every phone width", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "this test sets its own phone widths");
  await publishBoard(page);
  await openPage(page, CASEY);
  await page.getByRole("tab", { name: "Odds" }).click();
  for (const width of PHONE_WIDTHS) {
    await page.setViewportSize({ width, height: 844 });
    expect(await collisions(page, ".section-odds", [".price-table th", ".price-table td"]), `${width}px wide`).toEqual([]);
  }
});

test("keeps 1.5 from looking like 15", async ({ page }) => {
  const slate = syntheticSlate();
  await publishBoard(page, {
    slate: { ...slate, props: slate.props.map((prop) => ({ ...prop, market: "fg3m" as const, prediction: 2.5, line: 1.5 })) },
  });
  await openPage(page, "/event/?gameId=syn-bos-nyk&market=fg3m");
  const phone = await page.getByRole("tablist").isVisible();
  const button = phone ? ".slip-bar .slip-choice-main > span:first-child" : ".read-actions .slip-choice-main > span";
  for (const selector of [button, ".signal:nth-child(2) .signal-detail", ".player-line"]) {
    expect(Math.min(...(await digitSpacing(page.locator(selector)))), selector).toBeGreaterThan(0.7);
  }
});

test("gives every decimal on the page room for its point", async ({ page }) => {
  await publishBoard(page);
  for (const market of ["pts", "fg3m"]) {
    await openPage(page, `/event/?gameId=syn-bos-nyk&market=${market}&player=Casey+North`);
    await expect(page.locator(".read-summary")).toHaveText(market === "pts" ? /signals agree/ : /We project 3.5 threes/);
    expect(await tightDecimals(page.locator(".event-head, .event-select, .section-read, .section-odds, .slip-bar"))).toEqual([]);
  }
});

test("puts the choices beside the read only when both fit", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "this test sets its own widths");
  await publishBoard(page);
  await openPage(page, CASEY);
  for (const [width, beside] of [[800, false], [801, false], [1099, false], [1100, true], [1440, true]] as const) {
    await page.setViewportSize({ width, height: 844 });
    const choices = await page.locator(".event-select").boundingBox();
    const read = await page.locator(".event-main").boundingBox();
    expect((choices?.x ?? 0) + (choices?.width ?? 0) <= (read?.x ?? 0), `${width}px wide`).toBe(beside);
    await expect(page.getByRole("tablist")).toHaveCount(width <= 800 ? 1 : 0);
    await expect(page.locator(".slip-bar")).toBeVisible({ visible: width <= 800 });
    await expect(page.locator(".read-actions")).toBeVisible({ visible: width > 800 });
  }
});

/** How far the player's card sticks out of the list, in pixels. */
async function hiddenPart(page: Page, player: string): Promise<number> {
  const list = await page.locator(".player-list").boundingBox();
  const chosen = await card(page, player).boundingBox();
  if (!list || !chosen) {
    throw new Error("the player list is missing");
  }
  return Math.max(
    list.x - chosen.x,
    chosen.x + chosen.width - list.x - list.width,
    list.y - chosen.y,
    chosen.y + chosen.height - list.y - list.height,
  );
}

test("shows a linked player who is far down the list, without moving the page", async ({ page }) => {
  await publishBoard(page, { slate: fullGame() });
  await openPage(page, LAST_PLAYER);
  await expect(card(page, "Player 20")).toHaveAttribute("aria-pressed", "true");
  await expect.poll(() => hiddenPart(page, "Player 20")).toBeLessThanOrEqual(1);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
});

test("keeps a linked player in view when the fonts arrive after the page", async ({ page }) => {
  let sendFonts = (): void => undefined;
  const fontsMaySend = new Promise<void>((resolve) => {
    sendFonts = resolve;
  });
  await page.route("**/*.woff2", async (route) => {
    await fontsMaySend;
    await route.continue();
  });
  await publishBoard(page, { slate: fullGame() });
  await page.goto(LAST_PLAYER, { waitUntil: "commit" });
  await expect(card(page, "Player 20")).toHaveAttribute("aria-pressed", "true");
  const width = async (): Promise<number> => (await card(page, "Alexander Kingsley-Rowan 19").boundingBox())?.width ?? 0;
  const before = await width();
  sendFonts();
  await page.evaluate(() => document.fonts.ready);
  if (await page.getByRole("tablist").isVisible()) {
    await expect.poll(width, "the fonts change the width of a card").not.toBe(before);
  }
  await expect.poll(() => hiddenPart(page, "Player 20")).toBeLessThanOrEqual(1);
});

test("keeps the choices in reach while the page scrolls", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "only wide screens have two columns");
  await publishBoard(page, { slate: fullGame() });
  await openPage(page, LAST_PLAYER);
  for (const height of [500, 844]) {
    await page.setViewportSize({ width: 1280, height });
    await scrollToEnd(page);
    await page.getByRole("heading", { name: "Sportsbook prices" }).scrollIntoViewIfNeeded();
    await expect(page.getByRole("button", { name: "PTS" })).toBeInViewport({ ratio: 1 });
    await card(page, "Alexander Kingsley-Rowan 1").focus();
    await expect(card(page, "Alexander Kingsley-Rowan 1")).toBeInViewport({ ratio: 1 });
    await card(page, "Player 20").focus();
    await expect(card(page, "Player 20")).toBeInViewport({ ratio: 1 });
  }
});

test("keeps the tabs under the header and starts each section at its top", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "only phones have tabs");
  await publishBoard(page);
  await openPage(page, CASEY);
  await page.getByRole("tab", { name: "Game log" }).click();
  await scrollToEnd(page);
  const header = await page.getByRole("banner").boundingBox();
  const tabs = await page.locator(".event-tabs").boundingBox();
  expect(tabs?.y).toBe((header?.y ?? 0) + (header?.height ?? 0));

  await page.getByRole("tab", { name: "Our read" }).click();
  const read = await page.getByRole("tabpanel").boundingBox();
  const stuck = await page.locator(".event-tabs").boundingBox();
  const gap = (read?.y ?? 0) - (stuck?.y ?? 0) - (stuck?.height ?? 0);
  expect(gap).toBeGreaterThanOrEqual(0);
  expect(gap).toBeLessThanOrEqual(16);
});

test("keeps the slip bar above the tab bar on every tab", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "only phones have the bar");
  await publishBoard(page);
  await openPage(page, CASEY);
  for (const name of ["Our read", "Game log", "Odds"]) {
    await page.getByRole("tab", { name }).click();
    await scrollToEnd(page);
    const bar = await page.getByTestId("slip-bar").boundingBox();
    const nav = await page.getByRole("navigation").boundingBox();
    const footer = await page.getByRole("contentinfo").getByText(/not betting advice/).boundingBox();
    expect((bar?.y ?? 0) + (bar?.height ?? 0)).toBe(nav?.y);
    expect((footer?.y ?? 0) + (footer?.height ?? 0)).toBeLessThanOrEqual(bar?.y ?? 0);
  }
  await page.getByTestId("slip-bar").getByRole("button", { name: /^Add Over 26.5 to slip/ }).click();
  await expect(page.getByRole("navigation").getByRole("link", { name: "Bet Slip 1 saved" })).toBeVisible();
});

test("gives every control a 40px target on a phone", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "touch targets matter on phones");
  await publishBoard(page);
  await openPage(page, "/event/?gameId=syn-bos-nyk&market=stl");
  const small = await page
    .getByRole("main")
    .locator("a, button")
    .evaluateAll((controls) =>
      controls
        .map((control) => ({ name: control.textContent, box: control.getBoundingClientRect() }))
        .filter(({ box }) => box.width > 0 && Math.min(box.width, box.height) < 40)
        .map(({ name, box }) => `${name} is ${box.width} by ${box.height}`),
    );
  expect(small).toEqual([]);
});
