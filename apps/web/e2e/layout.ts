import type { Locator, Page } from "@playwright/test";

import type { Slate } from "../src/lib/schema";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";

export const PHONE_WIDTHS = [320, 360, 390, 600, 800];
export const DESKTOP_WIDTHS = [801, 860, 900, 1100, 1180, 1200, 1280, 1440];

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
export function crowdedSlate(): Slate {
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
export async function collisions(page: Page, card: string, parts: string[]): Promise<string[]> {
  return page.locator(card).evaluateAll(
    (cards, selectors) =>
      cards.flatMap((element) => {
        const frame = element.getBoundingClientRect();
        const { paddingLeft, paddingRight } = getComputedStyle(element);
        const left = frame.left + parseFloat(paddingLeft) - 0.5;
        const right = frame.right - parseFloat(paddingRight) + 0.5;
        const boxes = selectors
          .flatMap((selector) => [...element.querySelectorAll(selector)])
          .filter((part) => part.getClientRects().length > 0)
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

/** The width of "1." in each "1.5", in ems. Below about 0.7 the point disappears. */
export async function digitSpacing(lines: Locator): Promise<number[]> {
  return lines.evaluateAll((elements) =>
    elements.map((element) => {
      const text = element.firstChild as Text;
      const beforePoint = document.createRange();
      beforePoint.setStart(text, text.data.indexOf("1.5"));
      beforePoint.setEnd(text, text.data.indexOf("1.5") + 2);
      return beforePoint.getBoundingClientRect().width / parseFloat(getComputedStyle(element).fontSize);
    }),
  );
}

/** The narrowest space in each text, in ems. Below about 0.25 small words run together on a 1x screen. */
export async function wordSpacing(lines: Locator): Promise<number[]> {
  return lines.evaluateAll((elements) =>
    elements.map((element) => {
      const text = element.firstChild as Text;
      const spaces = [...text.data.matchAll(/ /g)].map(({ index }) => {
        const space = document.createRange();
        space.setStart(text, index);
        space.setEnd(text, index + 1);
        return space.getBoundingClientRect().width;
      });
      return Math.min(...spaces) / parseFloat(getComputedStyle(element).fontSize);
    }),
  );
}

/** Text in the body font whose decimal point could disappear, because its digits are not tabular. */
export async function tightDecimals(area: Locator): Promise<string[]> {
  return area.evaluateAll((elements) =>
    elements
      .flatMap((element) => [element, ...element.querySelectorAll("*")])
      .filter((element) => {
        const text = [...element.childNodes].filter((node) => node.nodeType === Node.TEXT_NODE).map((node) => node.textContent);
        const style = getComputedStyle(element);
        return (
          /\d\.\d/.test(text.join("")) &&
          style.fontFamily.startsWith('"Instrument Sans"') &&
          style.fontVariantNumeric !== "tabular-nums"
        );
      })
      .map((element) => element.textContent ?? ""),
  );
}

/** Grow the window to the page, so that a fixed tab bar does not cover the middle of the picture. */
export async function showWholePage(page: Page, width: number): Promise<void> {
  const height = await page.evaluate(() => document.documentElement.scrollHeight);
  await page.setViewportSize({ width, height });
}
