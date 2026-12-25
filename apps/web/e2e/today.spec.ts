import { expect, test, type Page } from "@playwright/test";

import type { Slate } from "../src/lib/schema";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { expectAccessible, ON_TIME, openPage, publishBoard } from "./board";

const PHONE_WIDTHS = [320, 360, 390, 600, 800];
const DESKTOP_WIDTHS = [801, 860, 900, 1100, 1180, 1200, 1280, 1440];

const TEAMS = {
  ATL: "Atlanta Hawks", BKN: "Brooklyn Nets", BOS: "Boston Celtics", CHA: "Charlotte Hornets",
  CHI: "Chicago Bulls", CLE: "Cleveland Cavaliers", DAL: "Dallas Mavericks", DEN: "Denver Nuggets",
  DET: "Detroit Pistons", GSW: "Golden State Warriors", HOU: "Houston Rockets", IND: "Indiana Pacers",
  LAC: "LA Clippers", LAL: "Los Angeles Lakers", MEM: "Memphis Grizzlies", MIA: "Miami Heat",
  MIL: "Milwaukee Bucks", MIN: "Minnesota Timberwolves", NOP: "New Orleans Pelicans", NYK: "New York Knicks",
  OKC: "Oklahoma City Thunder", ORL: "Orlando Magic", PHI: "Philadelphia 76ers", PHX: "Phoenix Suns",
  POR: "Portland Trail Blazers", SAC: "Sacramento Kings", SAS: "San Antonio Spurs", TOR: "Toronto Raptors",
  UTA: "Utah Jazz", WAS: "Washington Wizards",
} as const;

/** Every team both home and away, at the widest tip time, with the longest reads. */
function crowdedSlate(): Slate {
  const slate = syntheticSlate();
  const teams = Object.entries(TEAMS);
  const games = teams.map(([away, awayName], index) => {
    const [home, homeName] = teams[(index + 9) % teams.length] ?? ["", ""];
    return {
      game_id: `crowded-${index}`,
      away_abbr: away,
      home_abbr: home,
      away_name: awayName,
      home_name: homeName,
      tip_et: "10:30 PM",
    };
  });
  const row = slate.props.find((prop) => prop.market === "reb");
  if (!row) {
    throw new Error("the sample board has no rebounds");
  }
  const props = games.map((game, index) => ({
    ...row,
    prop_id: `crowded-${index}`,
    game_id: game.game_id,
    team: game.away_abbr,
    player: "Alexander Kingsley-Rowan Jr.",
    prediction: 25,
    line: 13.5,
  }));
  return { ...slate, games, props };
}

/** Parts of one card that touch each other, or that leave the space inside its padding. */
async function collisions(page: Page, card: string, parts: string[]): Promise<string[]> {
  return page.locator(card).evaluateAll(
    (cards, selectors) =>
      cards.flatMap((element) => {
        const frame = element.getBoundingClientRect();
        const { paddingLeft, paddingRight } = getComputedStyle(element);
        const left = frame.left + parseFloat(paddingLeft) - 0.5;
        const right = frame.right - parseFloat(paddingRight) + 0.5;
        const boxes = selectors
          .flatMap((selector) => [...element.querySelectorAll(selector)])
          .flatMap((part) => {
            const text = document.createRange();
            text.selectNodeContents(part);
            const painted = getComputedStyle(part).backgroundColor !== "rgba(0, 0, 0, 0)" || part.matches(".team-badge");
            const rects = painted ? [part.getBoundingClientRect()] : [...text.getClientRects()];
            return rects.map((rect) => ({ part, name: part.textContent, rect }));
          });
        const outside = boxes
          .filter(({ rect }) => rect.left < left || rect.right > right)
          .map(({ name }) => `${name} leaves the card`);
        const touching = boxes.flatMap((a, index) =>
          boxes
            .slice(index + 1)
            .filter(
              (b) =>
                a.part !== b.part &&
                a.rect.left < b.rect.right - 0.5 &&
                b.rect.left < a.rect.right - 0.5 &&
                a.rect.top < b.rect.bottom - 0.5 &&
                b.rect.top < a.rect.bottom - 0.5,
            )
            .map((b) => `${a.name} touches ${b.name}`),
        );
        return [...outside, ...touching];
      }),
    parts,
  );
}

test("matches the approved Today page", async ({ page }, { project }) => {
  await publishBoard(page);
  await openPage(page, "/");
  await expectAccessible(page);
  // A fixed tab bar would cover the middle of a full-page picture.
  const height = await page.evaluate(() => document.documentElement.scrollHeight);
  await page.setViewportSize({ width: Number(project.name), height });
  await expect(page).toHaveScreenshot("today.png");
});

test("keeps every team name clear of the badges and the tip time", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "this test sets its own widths");
  await publishBoard(page, ON_TIME, crowdedSlate());
  await openPage(page, "/");
  await expect(page.locator(".game-card")).toHaveCount(30);
  for (const width of [...PHONE_WIDTHS, ...DESKTOP_WIDTHS]) {
    await page.setViewportSize({ width, height: 844 });
    const found = await collisions(page, ".game-card", [".team-badge", ".team-name", ".tip", ".read-line", ".edge-tag"]);
    expect(found, `${width}px wide`).toEqual([]);
    const broken = await page.locator(".game-card .team-name").evaluateAll((names) =>
      names.filter((name) => name.getClientRects()[0]!.height > 1.5 * parseFloat(getComputedStyle(name).lineHeight)).map((name) => name.textContent),
    );
    expect(broken, `${width}px wide`).toEqual([]);
  }
});

test("keeps the top reads readable at every width", async ({ page }, { project }) => {
  test.skip(project.name !== "1280", "this test sets its own widths");
  await publishBoard(page, ON_TIME, crowdedSlate());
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
  await publishBoard(page, ON_TIME, {
    ...slate,
    props: slate.props.map((prop) => ({ ...prop, market: "fg3m" as const, prediction: 2.5, line: 1.5 })),
  });
  await openPage(page, "/");
  for (const selector of [".top-read-foot p:first-child", ".read-line"]) {
    const spaces = await page.locator(selector).evaluateAll((reads) =>
      reads.map((read) => {
        const text = read.firstChild as Text;
        const beforePoint = document.createRange();
        beforePoint.setStart(text, text.data.indexOf("1.5"));
        beforePoint.setEnd(text, text.data.indexOf("1.5") + 2);
        return beforePoint.getBoundingClientRect().width / parseFloat(getComputedStyle(read).fontSize);
      }),
    );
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
