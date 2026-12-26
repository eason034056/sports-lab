import { expect, test, type Locator, type Page } from "@playwright/test";

import type { Slate } from "../src/lib/schema";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { expectAccessible, fullSeason, gateWithNoPasses, openPage, publishBoard, SPURS_BEHIND } from "./board";
import { collisions, digitSpacing, DESKTOP_WIDTHS, PHONE_WIDTHS, showWholePage, tightDecimals, wordSpacing } from "./layout";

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

function onPhone(page: Page): boolean {
  return (page.viewportSize()?.width ?? 0) <= 800;
}

/** Open the game log's tab where the page has tabs. */
async function openLog(page: Page): Promise<Locator> {
  if (onPhone(page)) {
    await page.getByRole("tab", { name: "Game log" }).click();
  }
  return page.getByTestId("event-log");
}

/** Reach the filters that a phone keeps in a sheet. */
async function openFilters(page: Page): Promise<void> {
  if (onPhone(page)) {
    await page.getByRole("button", { name: /^Filters/ }).click();
  }
}

async function closeFilters(page: Page): Promise<void> {
  if (onPhone(page)) {
    await page.getByRole("button", { name: /^Show \d+ games?$/ }).click();
  }
}

test("matches the approved Event page", async ({ page }, { project }) => {
  await publishBoard(page);
  await openPage(page, CASEY);
  await expectAccessible(page);
  await showWholePage(page, Number(project.name));
  await expect(page).toHaveScreenshot("event.png");
});

test("matches the approved full game", async ({ page }) => {
  await publishBoard(page, { now: SPURS_BEHIND, slate: fullGame(), gate: gateWithNoPasses() });
  await openPage(page, LAST_PLAYER);
  await page.getByRole("button", { name: /^Under instead/ }).click();
  await page.getByRole("heading", { level: 1 }).hover();
  await expectAccessible(page);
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

test("matches the approved game log on a phone", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "wide screens show it in the Event picture");
  await publishBoard(page);
  await openPage(page, CASEY);
  await openLog(page);
  await expectAccessible(page);
  await showWholePage(page, 390);
  await expect(page).toHaveScreenshot("log.png");
});

test("matches the approved filtered game log", async ({ page }, { project }) => {
  await publishBoard(page);
  await openPage(page, CASEY);
  const log = await openLog(page);
  await log.getByRole("button", { name: "Season" }).click();
  await log.getByRole("button", { name: "Lower line" }).click();
  await openFilters(page);
  await page.getByRole("button", { name: /^Eden Brooks/ }).click();
  await page.getByRole("button", { name: "Playing" }).click();
  await closeFilters(page);
  await log.getByText("View as table").click();
  const table = log.getByRole("region", { name: "Game log table" });
  expect(await table.evaluate((area) => area.scrollWidth - area.clientWidth), "columns cut off").toBe(0);
  await expectAccessible(page);
  await showWholePage(page, Number(project.name));
  await expect(log).toHaveScreenshot("log-filtered.png");
});

test("matches the approved game log without a posted line", async ({ page }, { project }) => {
  await publishBoard(page);
  await openPage(page, CASEY.replace("pts", "fg3m"));
  const log = await openLog(page);
  await expectAccessible(page);
  await showWholePage(page, Number(project.name));
  await expect(log).toHaveScreenshot("log-no-line.png");
});

test("matches the approved filter sheet", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "only phones have the sheet");
  await publishBoard(page);
  await openPage(page, CASEY);
  await openLog(page);
  await openFilters(page);
  await page.getByRole("button", { name: /^Eden Brooks/ }).click();
  await expectAccessible(page);
  await expect(page).toHaveScreenshot("log-sheet.png");
});

for (const [range, filtered] of [["L10", false], ["L20", false], ["Season", false], ["Season", true]] as const) {
  const shown = filtered ? `${range} with long filters` : range;
  test(`keeps a full game log readable at every width: ${shown}`, async ({ page }, { project }) => {
    test.skip(project.name !== "1280", "this test sets its own widths");
    await publishBoard(page, { gamelog: fullSeason });
    await openPage(page, CASEY);
    await page.setViewportSize({ width: 390, height: 844 });
    const log = await openLog(page);
    await log.getByRole("button", { name: range }).click();
    if (filtered) {
      await log.getByRole("button", { name: "Raise line" }).click();
      await openFilters(page);
      await page.getByRole("button", { name: "Away" }).click();
      await page.getByRole("button", { name: "Starter" }).click();
      await page.getByRole("button", { name: "More teammates" }).click();
      for (const mate of [15, 16]) {
        await page.getByRole("button", { name: new RegExp(`^Alexander Kingsley-Rowan ${mate}( |$)`) }).click();
      }
      await page.getByRole("button", { name: "Playing" }).click();
      await closeFilters(page);
    }
    for (const width of [...PHONE_WIDTHS, ...DESKTOP_WIDTHS]) {
      await page.setViewportSize({ width, height: 844 });
      await expect(page.getByRole("tablist")).toHaveCount(onPhone(page) ? 1 : 0);
      const where = `${width}px wide`;
      await openFilters(page);
      const filters = ["h3", ".field-label", ".segments button", ".chip", ".log-hint"];
      expect(await collisions(page, onPhone(page) ? ".log-sheet-filters" : ".event-log", filters), `filters, ${where}`).toEqual([]);
      await closeFilters(page);
      const parts = ["h2", ".log-note", ".log-reset", ".log-line-field .field-label", "output", ".line-reset", ".log-value", ".log-opponent", ".log-stat > *", ".log-detail p", ".log-legend li"];
      expect(await collisions(page, ".event-log", parts), where).toEqual([]);
      const plot = await log.getByRole("radiogroup").boundingBox();
      const boxes = await log.locator(".log-bar").evaluateAll((bars) => bars.map((bar) => bar.getBoundingClientRect().toJSON()));
      expect(Math.min(...boxes.map((box) => box.width)), where).toBeGreaterThan(1.5);
      expect(Math.max(...boxes.map((box) => box.right)), where).toBeLessThanOrEqual((plot?.x ?? 0) + (plot?.width ?? 0) + 0.5);
      expect(await page.evaluate(() => document.documentElement.scrollWidth), where).toBeLessThanOrEqual(width);
      const cut = await page
        .locator(".segments button, .log-stat > *, .log-opponent, .log-filters-button, .line-stepper output")
        .evaluateAll((labels) => labels.filter((label) => label.scrollWidth > label.clientWidth + 1 && label.clientWidth > 0).map((label) => label.textContent));
      expect(cut, where).toEqual([]);
    }
  });
}

test("keeps the number centered between the line buttons on a phone", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "wide screens put the reset beside the number");
  await publishBoard(page);
  await openPage(page, CASEY);
  const log = await openLog(page);
  const offCenter = (): Promise<number> =>
    log.locator(".line-stepper").evaluate((stepper) => {
      const middle = (element: Element | null): number => {
        const box = element?.getBoundingClientRect();
        return box ? box.left + box.width / 2 : NaN;
      };
      return Math.abs(middle(stepper) - middle(stepper.querySelector("output")));
    });
  expect(await offCenter()).toBeLessThanOrEqual(1);
  await log.getByRole("button", { name: "Raise line" }).click();
  await expect(log.getByRole("button", { name: "Reset line" })).toBeVisible();
  expect(await offCenter()).toBeLessThanOrEqual(1);
});

test("chooses a game with a tap anywhere in its column", async ({ page }) => {
  await publishBoard(page);
  await openPage(page, CASEY);
  const log = await openLog(page);
  const oldest = log.getByRole("radio").first();
  await oldest.click({ position: { x: 4, y: 4 } });
  await expect(oldest).toBeChecked();
  const name = (await oldest.getAttribute("aria-label"))?.split(",")[0] ?? "";
  await expect(log.getByTestId("log-detail")).toContainText(name);
});

test("keeps the filter sheet in charge until it closes", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "only phones have the sheet");
  await publishBoard(page, { gamelog: fullSeason });
  await openPage(page, CASEY);
  await openLog(page);
  const button = page.getByRole("button", { name: /^Filters/ });
  const sheet = page.getByRole("dialog", { name: "Filter games" });
  await button.click();
  await expect(sheet).toBeVisible();
  const scrolled = await page.evaluate(() => window.scrollY);
  await page.mouse.move(195, 40);
  await page.mouse.wheel(0, 600);
  for (let step = 0; step < 30; step += 1) {
    await page.keyboard.press("Tab");
    expect(await page.evaluate(() => document.activeElement === document.body || !!document.activeElement?.closest("dialog"))).toBe(true);
  }
  expect(await page.evaluate(() => window.scrollY)).toBe(scrolled);
  const show = page.getByRole("button", { name: /^Show \d+ games$/ });
  await expect(show).toBeInViewport({ ratio: 1 });
  const hint = sheet.getByText("Pick teammates, then Playing or Out");
  await hint.scrollIntoViewIfNeeded();
  const hintBox = await hint.boundingBox();
  expect((hintBox?.y ?? 0) + (hintBox?.height ?? 0)).toBeLessThanOrEqual((await show.boundingBox())?.y ?? 0);
  await page.keyboard.press("Escape");
  await expect(sheet).toBeHidden();
  await expect(button).toBeFocused();

  await button.click();
  await page.mouse.click(195, 40);
  await expect(sheet).toBeHidden();
  await expect(button).toBeFocused();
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
  await publishBoard(page, { gamelog: fullSeason });
  for (const market of ["pts", "fg3m"]) {
    await openPage(page, `/event/?gameId=syn-bos-nyk&market=${market}&player=Casey+North`);
    await expect(page.locator(".read-summary")).toHaveText(market === "pts" ? /signals agree/ : /We project 3.5 threes/);
    expect(await tightDecimals(page.locator(".event-head, .event-select, .event-panels, .slip-bar"))).toEqual([]);
  }
});

test("keeps the words of the game summary apart", async ({ page }) => {
  await publishBoard(page);
  await openPage(page, CASEY);
  await openLog(page);
  for (const selector of [".log-detail-game", ".log-detail-facts", ".log-stat-note"]) {
    expect(Math.min(...(await wordSpacing(page.locator(selector)))), selector).toBeGreaterThan(0.25);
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
    await page.getByRole("heading", { name: "Sportsbook prices" }).evaluate((title) => title.scrollIntoView({ block: "center" }));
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
  const small = (): Promise<string[]> =>
    page
      .getByRole("main")
      .locator("a, button:not([role=radio]), select, summary")
      .evaluateAll((controls) =>
        controls
          .map((control) => ({ name: control.textContent, box: control.getBoundingClientRect() }))
          .filter(({ box }) => box.width > 0 && Math.min(box.width, box.height) < 40)
          .map(({ name, box }) => `${name} is ${box.width} by ${box.height}`),
      );
  expect(await small()).toEqual([]);
  await openPage(page, CASEY);
  const log = await openLog(page);
  await log.getByRole("button", { name: "Raise line" }).click();
  await expect(log.getByRole("button", { name: "Reset line" })).toBeVisible();
  expect(await small()).toEqual([]);
  await openFilters(page);
  expect(await small()).toEqual([]);
});
