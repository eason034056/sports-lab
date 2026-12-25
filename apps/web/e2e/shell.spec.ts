import { expect, test } from "@playwright/test";

import { expectAccessible, openPage, publishBoard, SPURS_BEHIND } from "./board";

const PAGES = ["/", "/picks/", "/event/?gameId=syn-cle-orl", "/slip/", "/method/"];
const WIDTHS = [320, 360, 390, 600, 800, 801, 900, 1099, 1100, 1280, 1440];

test("keeps the navigation in view while the page scrolls", async ({ page }) => {
  await publishBoard(page);
  await openPage(page, "/picks/");
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await expect(page.getByRole("banner")).toBeInViewport({ ratio: 1 });

  const nav = page.getByRole("navigation");
  await expect(nav).toHaveCount(1);
  await expect(nav).toBeInViewport({ ratio: 1 });
});

test("shows the whole disclaimer above the tab bar", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "only phones have the tab bar");
  await publishBoard(page);
  for (const url of PAGES) {
    await openPage(page, url);
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    const disclaimer = await page.getByRole("contentinfo").getByText(/not betting advice/).boundingBox();
    const tabBar = await page.getByRole("navigation").boundingBox();
    expect((disclaimer?.y ?? 0) + (disclaimer?.height ?? 0)).toBeLessThanOrEqual(tabBar?.y ?? 0);
  }
});

test("counts saved picks in the navigation", async ({ page }) => {
  await publishBoard(page);
  await openPage(page, "/picks/");
  for (const player of ["Drew Lane points", "Casey North points"]) {
    await page.getByRole("button", { name: `Add ${player} to slip` }).click();
  }
  await expect(page.getByRole("navigation").getByRole("link", { name: "Bet Slip 2 saved" })).toBeVisible();
  for (const area of ["header", "footer", ".tab-bar"]) {
    await expectAccessible(page, area);
  }
  await expect(page.getByRole("banner")).toHaveScreenshot("header.png");
  await expect(page.getByRole("navigation")).toHaveScreenshot("navigation.png");
});

test("marks a board that is behind", async ({ page }) => {
  await publishBoard(page, { now: SPURS_BEHIND });
  await openPage(page, "/picks/");
  const stamp = page.locator(".board-stamp");
  await expect(stamp).toContainText("TUE · NOV 10 · UPDATED 9:42 AM ET");
  await expect(stamp.getByText("Delayed")).toBeVisible();
  await expect(stamp).toHaveScreenshot("stamp-delayed.png");
});

test("never splits the update time across lines", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "this test sets its own phone widths");
  await publishBoard(page);
  for (const url of ["/", "/picks/"]) {
    await openPage(page, url);
    for (const width of [320, 360, 375, 390]) {
      await page.setViewportSize({ width, height: 844 });
      const lines = await page.locator(".board-stamp .kicker").evaluate((kicker) => {
        const text = kicker.firstChild as Text;
        const range = document.createRange();
        range.setStart(text, text.data.indexOf("UPDATED"));
        range.setEnd(text, text.length);
        return new Set([...range.getClientRects()].map((rect) => rect.top)).size;
      });
      expect(lines, `${url} at ${width}px`).toBe(1);
    }
  }
});

test("gives every navigation link a 40px target", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "touch targets matter on phones");
  await publishBoard(page);
  await openPage(page, "/method/");
  for (const link of await page.getByRole("navigation").getByRole("link").all()) {
    const box = await link.boundingBox();
    expect(Math.min(box?.width ?? 0, box?.height ?? 0)).toBeGreaterThanOrEqual(40);
  }
});

for (const url of PAGES) {
  test(`never scrolls sideways: ${url}`, async ({ page }, { project }) => {
    test.skip(project.name !== "1280", "this test sets its own widths");
    await publishBoard(page);
    await openPage(page, url);
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 844 });
      const extra = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(extra, `${width}px wide`).toBeLessThanOrEqual(0);
    }
  });
}
