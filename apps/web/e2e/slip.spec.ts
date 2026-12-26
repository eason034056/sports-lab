import { readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";

import type { SlipItem } from "../src/lib/slip-types";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { expectAccessible, openPage, publishBoard } from "./board";
import { collisions, DESKTOP_WIDTHS, digitSpacing, PHONE_WIDTHS, showWholePage, tightDecimals, wordSpacing } from "./layout";

const CASEY: SlipItem = {
  propId: "casey-north-pts",
  label: "Casey North points",
  player: "Casey North",
  market: "points",
  point: "3h",
  line: 26.5,
  lean: "Over",
  prediction: 31,
  edge: 4.5,
  team: "NYK",
  gameId: "syn-bos-nyk",
  matchup: "BOS @ NYK",
  dateEt: "2026-11-10",
};

/** One pick in each state: unchanged, moved and flipped, against our read, line removed, and from another night. */
const SLIP: SlipItem[] = [
  CASEY,
  { ...CASEY, propId: "riley-west-reb", player: "Riley West", market: "rebounds", line: 5.5, edge: 1.5, team: "BOS" },
  {
    ...CASEY,
    propId: "drew-lane-pts",
    player: "Drew Lane",
    line: 27.5,
    edge: -5.5,
    team: "MIN",
    gameId: "syn-den-min",
    matchup: "DEN @ MIN",
  },
  { ...CASEY, propId: "casey-north-fg3m", market: "threes", line: 2.5, edge: 1 },
  {
    ...CASEY,
    propId: "last-week-ast",
    player: "Alexander Kingsley-Rowan",
    market: "assists",
    line: 10.5,
    lean: "Under",
    edge: -1.5,
    team: "ORL",
    gameId: "last-week",
    matchup: "ORL @ MIA",
    dateEt: "2026-11-03",
  },
];

/** Enough picks for two-digit counts, with the longest name, matchup, number, and labels a pick can have. */
const CROWDED: SlipItem[] = [
  ...SLIP,
  ...Array.from({ length: 17 }, (_, index) => ({ ...CASEY, propId: `extra-${index}`, lean: index < 10 ? ("Under" as const) : ("Over" as const) })),
].map((item) => ({
  ...item,
  player: "Giannis Antetokounmpo",
  market: "rebounds",
  line: 112.5,
  edge: item.edge && item.edge > 0 ? 12.5 : -12.5,
  team: "MIN",
  matchup: "MIN @ OKC",
}));

async function openSlip(page: Page, items: readonly SlipItem[]): Promise<void> {
  await page.addInitScript((text) => {
    if (localStorage.getItem("novig.slip") === null) {
      localStorage.setItem("novig.slip", text);
    }
    // Chrome on Linux has no share sheet. Phones do.
    Object.assign(navigator, { canShare: () => true });
  }, JSON.stringify(items));
  await publishBoard(page);
  await openPage(page, "/slip/");
}

test("matches the approved Bet Slip", async ({ page }, { project }) => {
  await openSlip(page, SLIP);
  await expect(page.getByTestId("slip-pick")).toHaveCount(5);
  await expect(page.locator(".slip-tags .tag")).toHaveText([
    "Line now 7.5",
    "Read flipped to Under",
    "Against our read",
    "Line removed",
    "Not on tonight's board",
  ]);
  await expectAccessible(page);
  await showWholePage(page, Number(project.name));
  await expect(page).toHaveScreenshot("slip.png");
});

test("matches the approved empty slip", async ({ page }, { project }) => {
  await openSlip(page, []);
  await expect(page.getByRole("heading", { name: "Nothing saved yet" })).toBeVisible();
  await expectAccessible(page);
  await showWholePage(page, Number(project.name));
  await expect(page).toHaveScreenshot("slip-empty.png");
});

test("downloads the approved share card", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "the image is the same at every width");
  await openSlip(page, SLIP);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download PNG" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("my-nba-picks.png");
  await expect(page.getByRole("status")).toHaveText("Image downloaded.");
  expect(readFileSync(await file.path())).toMatchSnapshot("share-card.png");
});

test("copies the share card as an image", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await openSlip(page, SLIP);
  await page.getByRole("button", { name: "Copy image" }).click();
  await expect(page.getByRole("status")).toHaveText("Image copied.");
  const size = await page.evaluate(async () => {
    const [item] = await navigator.clipboard.read();
    const image = await createImageBitmap((await item?.getType("image/png")) ?? new Blob());
    return [image.width, image.height];
  });
  expect(size).toEqual([1080, 3 * (22 + 22 + 5 * (14 + 55) + 14 + 13 + 22)]);
});

test("keeps every pick readable at every width", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "this test sets its own widths");
  await openSlip(page, CROWDED);
  await expect(page.locator(".slip-summary b")).toHaveText(["22", "11 / 11", /^\d$/]);
  for (const width of [...PHONE_WIDTHS, ...DESKTOP_WIDTHS]) {
    await page.setViewportSize({ width, height: 844 });
    const parts = [".team-badge", ".slip-player", ".slip-text", ".slip-game span", ".slip-game a", ".tag", ".slip-edge b", ".slip-edge span", ".slip-remove"];
    const found = [
      ...(await collisions(page, ".slip-pick", parts)),
      ...(await collisions(page, ".slip-summary", ["b", "p"].map((part) => `${part}:not(:has(*))`))),
      ...(await collisions(page, ".share-card", [".share-head h2", ".share-date", ".share-player", ".share-text", ".share-edge > p:first-child", ".share-foot"])),
      ...(await collisions(page, ".share-actions", [".share-action"])),
    ];
    expect(found, `${width}px wide`).toEqual([]);
    const cut = await page.locator(".slip-player, .slip-text, .slip-summary b, .share-action").evaluateAll((labels) =>
      labels.filter((label) => label.scrollWidth > label.clientWidth && label.clientWidth > 0).map((label) => label.textContent),
    );
    expect(cut, `${width}px wide`).toEqual([]);
  }
});

test("keeps small words and decimals apart", async ({ page }) => {
  await openSlip(page, SLIP.map((item) => ({ ...item, line: 1.5 })));
  expect(await tightDecimals(page.locator(".slip"))).toEqual([]);
  for (const selector of [".slip-text", ".share-who .share-text"]) {
    expect(Math.min(...(await digitSpacing(page.locator(selector)))), selector).toBeGreaterThan(0.75);
  }
  expect(Math.min(...(await wordSpacing(page.locator(".slip-game span"))))).toBeGreaterThan(0.25);
});

test("gives every control a 40px target on a phone", async ({ page }, { project }) => {
  test.skip(project.name !== "390", "touch targets matter on phones");
  await openSlip(page, SLIP);
  const small = await page
    .getByRole("main")
    .locator("button")
    .evaluateAll((buttons) =>
      buttons
        .map((button) => ({ name: button.textContent, box: button.getBoundingClientRect() }))
        .filter(({ box }) => Math.min(box.width, box.height) < 40)
        .map(({ name, box }) => `${name} is ${box.width} by ${box.height}`),
    );
  expect(small).toEqual([]);
  const details = page.getByRole("link", { name: /^Details: Casey North Over 26.5/ });
  const box = await details.boundingBox();
  await page.touchscreen.tap((box?.x ?? 0) - 8, (box?.y ?? 0) + (box?.height ?? 0) + 10);
  await expect(page).toHaveURL("/event/?gameId=syn-bos-nyk&market=pts&player=Casey+North");
});

test("keeps the picks that two tabs save", async ({ context }, { project }) => {
  test.skip(project.name !== "1280", "storage does not depend on the width");
  const tabs = [await context.newPage(), await context.newPage()] as const;
  for (const tab of tabs) {
    await publishBoard(tab);
    await openPage(tab, "/picks/");
  }
  await tabs[0].getByRole("button", { name: "Add Drew Lane points to slip" }).click();
  await expect(tabs[1].getByRole("button", { name: "In slip: remove Drew Lane points" })).toBeVisible();
  await tabs[1].getByRole("button", { name: "Add Blake Rowan assists to slip" }).click();
  await expect(tabs[0].getByRole("navigation").getByRole("link", { name: "Bet Slip 2 saved" })).toBeVisible();
});

test("follows a pick from one snapshot to the next", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "storage does not depend on the width");
  const slate = syntheticSlate();
  await publishBoard(page);
  await openPage(page, "/picks/");
  await page.getByRole("button", { name: "Add Drew Lane points to slip" }).click();

  const posted = slate.props
    .filter(({ game_id, snapshot_point }) => game_id === "syn-den-min" && snapshot_point === "3h")
    .map((prop) => ({
      ...prop,
      prop_id: prop.prop_id.replace("-3h", "-1h"),
      snapshot_point: "1h" as const,
      line: prop.player === "Drew Lane" && prop.market === "pts" ? 25.5 : prop.line,
    }));
  await page.unrouteAll();
  await publishBoard(page, { slate: { ...slate, props: [...slate.props, ...posted] } });
  await openPage(page, "/picks/");
  await expect(page.getByRole("button", { name: "In slip: remove Drew Lane points" })).toBeVisible();
  await openPage(page, "/slip/");
  await expect(page.locator(".slip-text")).toHaveText("Under 27.5 points");
  await expect(page.locator(".slip-tags .tag")).toHaveText("Line now 25.5");
});
