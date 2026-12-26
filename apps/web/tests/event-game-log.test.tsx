import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { LoggedGame } from "../src/lib/game-log";
import { gamelogSchema, type Gamelog } from "../src/lib/schema";
import { renderEvent, usePhoneScreen } from "./render-event";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** Casey North's points, oldest first. The posted line is 26.5 and the projection is 31.0. */
const POINTS = [30, 20, 27, 10, 28, 30, 25, 31, 22, 40, 26, 33];

function loggedGame(index: number, points: number, facts: Partial<LoggedGame> = {}): LoggedGame {
  return {
    date_et: `2026-10-${index + 11}`,
    opponent: index % 3 === 0 ? "BOS" : index % 3 === 1 ? "ATL" : "ORL",
    home: index % 2 === 0,
    minutes: 30 + index,
    starter: index % 4 !== 0,
    stats: { pts: points, reb: 4, ast: 6, fg3m: 2, stl: 1, blk: 0, pr: points + 4, pa: points + 6, ra: 10, pra: points + 10 },
    ...facts,
  };
}

/** A Knicks log. Each teammate is given by the games they missed. */
function knicks({
  games = POINTS.map((points, index) => loggedGame(index, points)),
  missed = { "Micah Lang": [11], "Eden Brooks": [9, 11] },
}: { games?: LoggedGame[]; missed?: Record<string, number[]> } = {}): Gamelog {
  const teammates = Object.entries(missed).map(([player, dates], rank) => ({
    player,
    position: "F",
    games: games.map((game, index) => ({ ...game, minutes: dates.includes(index) ? 0 : 30 - 2 * rank })),
  }));
  return gamelogSchema.parse({
    sample: true,
    through: "2026-11-09",
    team: "NYK",
    players: [{ player: "Casey North", position: "G", games }, ...teammates],
  });
}

function showLog(log: Gamelog = knicks(), overrides: Parameters<typeof renderEvent>[0] = {}): void {
  renderEvent({ initialPlayer: "Casey North", gamelogs: [log], ...overrides });
}

const log = (): HTMLElement => screen.getByTestId("event-log");
const note = (): string | null => within(log()).getAllByRole("status")[0]?.textContent ?? null;
const bars = (): HTMLElement[] => within(log()).queryAllByRole("radio");
const values = (): number[] => bars().map((bar) => Number(bar.textContent));
const chosen = (): string | null => within(log()).getByRole("radio", { checked: true }).getAttribute("aria-label");
const detail = (): string | null => screen.getByTestId("log-detail").textContent;
const cards = (): (string | null)[][] =>
  screen.getAllByTestId("log-stat").map((stat) => [...stat.children].map((line) => line.textContent));
const press = async (group: string, name: string): Promise<void> =>
  userEvent.click(within(within(log()).getByRole("group", { name: group })).getByRole("button", { name }));
const pressed = (group: string): (string | null)[] =>
  within(within(log()).getByRole("group", { name: group }))
    .getAllByRole("button", { pressed: true })
    .map((button) => button.textContent);

describe("the games shown", () => {
  it("starts with the last ten, oldest on the left", () => {
    showLog();
    expect(values()).toEqual(POINTS.slice(-10));
    expect(note()).toBe("points · 10 games");
    expect(pressed("Range")).toEqual(["L10"]);
  });

  it("changes the range", async () => {
    showLog();
    await press("Range", "L5");
    expect(values()).toEqual(POINTS.slice(-5));
    await press("Range", "Season");
    expect(values()).toEqual(POINTS);
  });

  it("filters by venue, role, and opponent, and says so", async () => {
    showLog();
    await press("Range", "Season");
    await press("Venue", "Away");
    expect(note()).toBe("points · 6 games · Away");
    await press("Role", "Starter");
    expect(note()).toBe("points · 6 games · Away · Starter");
    await userEvent.selectOptions(within(log()).getByRole("combobox", { name: "Opponent" }), "BOS");
    expect(note()).toBe("points · 2 games · Away · Starter · vs BOS");
    expect(values()).toEqual([10, 40]);
    await press("Venue", "All");
    await press("Role", "Bench");
    expect(note()).toBe("points · 1 game · Bench · vs BOS");
    await userEvent.selectOptions(within(log()).getByRole("combobox", { name: "Opponent" }), "All opponents");
    expect(note()).toBe("points · 3 games · Bench");
  });

  it("offers tonight's opponent first, and only opponents already faced", () => {
    showLog();
    const options = (): string[] =>
      within(within(log()).getByRole("combobox", { name: "Opponent" }))
        .getAllByRole("option")
        .map((option) => option.textContent);
    expect(options()).toEqual(["All opponents", "vs BOS · tonight", "vs ATL", "vs ORL"]);
    cleanup();
    showLog(knicks({ games: [loggedGame(1, 20), loggedGame(2, 30)] }));
    expect(options()).toEqual(["All opponents", "vs ATL", "vs ORL"]);
  });

  it("offers roles only when a lineup was recorded", () => {
    const unknown = POINTS.map((points, index) => loggedGame(index, points, { starter: null }));
    showLog(knicks({ games: unknown }));
    expect(within(log()).queryByRole("group", { name: "Role" })).toBeNull();
    expect(detail()).not.toMatch(/Starter|Bench/);
  });

  it("resets every filter and the line, but not the range", async () => {
    showLog();
    expect(within(log()).queryByRole("button", { name: "Reset filters" })).toBeNull();
    await press("Range", "L5");
    expect(within(log()).queryByRole("button", { name: "Reset filters" })).toBeNull();
    await press("Venue", "Home");
    await press("Line", "Raise line");
    await userEvent.click(within(log()).getByRole("button", { name: "Eden Brooks" }));
    await userEvent.click(within(log()).getByRole("button", { name: "Reset filters" }));
    expect(note()).toBe("points · 5 games");
    expect(cards()[0]?.[0]).toBe("Over 26.5");
    expect(pressed("Teammate status")).toEqual(["Any"]);
    expect(within(log()).queryByRole("button", { name: "Reset filters" })).toBeNull();
    expect(document.activeElement?.textContent).toBe("points · 5 games");
  });

  it("offers a reset for a filter, a moved line, or a teammate alone", async () => {
    showLog();
    const reset = (): HTMLElement | null => within(log()).queryByRole("button", { name: "Reset filters" });
    for (const change of [
      () => press("Venue", "Home"),
      () => press("Line", "Raise line"),
      async () => {
        await userEvent.click(within(log()).getByRole("button", { name: "Eden Brooks" }));
        await press("Teammate status", "Any");
      },
    ]) {
      await change();
      expect(reset()).toBeTruthy();
      await userEvent.click(reset()!);
      expect(reset()).toBeNull();
    }
  });

  it("separates a missing log from a filter that matches nothing", async () => {
    showLog(knicks({ games: [], missed: {} }));
    expect(log().textContent).toContain("No game log available for this player yet.");
    expect(within(log()).queryByRole("group", { name: "Range" })).toBeNull();
    cleanup();

    showLog(knicks({ games: [loggedGame(1, 20)] }));
    await press("Venue", "Home");
    expect(note()).toBe("points · 0 games · Home");
    expect(log().textContent).toContain("No games match these filters. Widen the range or reset filters.");
    expect(within(log()).queryByRole("radiogroup")).toBeNull();
    expect(screen.queryAllByTestId("log-stat")).toEqual([]);
  });
});

describe("teammates", () => {
  const status = (): boolean[] =>
    within(within(log()).getByRole("group", { name: "Teammate status" }))
      .getAllByRole<HTMLButtonElement>("button")
      .map((button) => button.disabled);

  it("shows games without the first teammate picked, then with them", async () => {
    showLog();
    expect(status()).toEqual([true, true, true]);
    expect(log().textContent).toContain("Pick teammates, then Playing or Out");
    await userEvent.click(within(log()).getByRole("button", { name: "Eden Brooks" }));
    expect(status()).toEqual([false, false, false]);
    expect(values()).toEqual([40, 33]);
    expect(note()).toBe("points · 2 games · Eden Brooks out");
    expect(log().textContent).toContain("Games where Eden Brooks did not play");
    await press("Teammate status", "Playing");
    expect(values()).toHaveLength(8);
    expect(log().textContent).toContain("Games where Eden Brooks played");
    await press("Teammate status", "Any");
    expect(values()).toHaveLength(10);
    expect(log().textContent).toContain("Choose Playing or Out to filter");
  });

  it("needs every chosen teammate to match, and goes back to Any without one", async () => {
    showLog();
    await userEvent.click(within(log()).getByRole("button", { name: "Eden Brooks" }));
    await userEvent.click(within(log()).getByRole("button", { name: "Micah Lang" }));
    expect(values()).toEqual([33]);
    expect(log().textContent).toContain("Games where Eden Brooks and Micah Lang did not play");
    await userEvent.click(within(log()).getByRole("button", { name: "Eden Brooks" }));
    await userEvent.click(within(log()).getByRole("button", { name: "Micah Lang" }));
    expect(pressed("Teammate status")).toEqual(["Any"]);
    expect(status()).toEqual([true, true, true]);
    expect(within(log()).queryByRole("button", { name: "More teammates" })).toBeNull();
  });

  it("counts more than two chosen teammates instead of naming them", async () => {
    showLog(knicks({ missed: { Ann: [11], Bo: [11], Cy: [11] } }));
    for (const name of ["Ann", "Bo", "Cy"]) {
      await userEvent.click(within(log()).getByRole("button", { name }));
    }
    expect(note()).toBe("points · 1 game · 3 teammates out");
    expect(log().textContent).toContain("Games where none of the 3 played");
    await press("Teammate status", "Playing");
    expect(log().textContent).toContain("Games where all 3 played");
  });

  it("lists eight, and keeps a chosen one in view", async () => {
    const names = Array.from({ length: 11 }, (_, index) => `Mate ${index + 1}`);
    showLog(knicks({ missed: Object.fromEntries(names.map((name) => [name, [0]])) }));
    const listed = (): (string | null)[] =>
      within(within(log()).getByRole("group", { name: "Teammates" }))
        .getAllByRole("button")
        .map((button) => button.textContent);
    expect(listed()).toEqual([...names.slice(0, 8), "More"]);
    await userEvent.click(within(log()).getByRole("button", { name: "More teammates", expanded: false }));
    expect(within(log()).getByRole("button", { name: "Less teammates", expanded: true })).toBeTruthy();
    expect(listed()).toEqual([...names, "Less"]);
    await userEvent.click(within(log()).getByRole("button", { name: "Mate 10" }));
    await userEvent.click(within(log()).getByRole("button", { name: "Less teammates" }));
    expect(listed()).toEqual([...names.slice(0, 8), "Mate 10", "More"]);
  });

  it("has no teammate filter without teammates", () => {
    showLog(knicks({ missed: {} }));
    expect(within(log()).queryByRole("group", { name: "Teammates" })).toBeNull();
    expect(within(log()).queryByRole("group", { name: "Teammate status" })).toBeNull();
  });

  it("forgets the filters when the player changes", async () => {
    renderEvent({ initialPlayer: "Casey North" });
    await userEvent.click(within(log()).getByRole("button", { name: "Eden Brooks" }));
    await press("Range", "L5");
    await userEvent.click(screen.getByRole("button", { name: /^Riley West/ }));
    expect(pressed("Range")).toEqual(["L10"]);
    expect(pressed("Teammate status")).toEqual(["Any"]);
    expect(bars()).toHaveLength(10);
    expect(within(log()).getByRole("button", { name: "Parker Ellis", pressed: false })).toBeTruthy();
  });
});

describe("the line", () => {
  it("sums up the games against the posted line", () => {
    showLog();
    expect(cards()).toEqual([
      ["Over 26.5", "60%", "6 of 10 games"],
      ["Under 26.5", "40%", "4 of 10 games"],
      ["Average", "27.2", "+0.7 vs line"],
      ["Projected", "31.0", "+4.5 vs line"],
    ]);
  });

  it("moves for the game log only", async () => {
    showLog();
    const elsewhere = (): (string | null)[] =>
      ["event-read", "event-odds", "slip-bar"].map((id) => screen.getByTestId(id).textContent);
    const before = elsewhere();
    await press("Line", "Raise line");
    await press("Line", "Raise line");
    expect(within(log()).getByRole("group", { name: "Line" }).querySelector("output")?.textContent).toBe("27.5");
    expect(cards()).toEqual([
      ["Over 27.5", "50%", "5 of 10 games"],
      ["Under 27.5", "50%", "5 of 10 games"],
      ["Average", "27.2", "-0.3 vs line"],
      ["Projected", "31.0", "+3.5 vs line"],
    ]);
    expect(elsewhere()).toEqual(before);
    await press("Line", "Reset line");
    expect(cards()[0]?.[0]).toBe("Over 26.5");
    expect(within(log()).queryByRole("button", { name: "Reset line" })).toBeNull();
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Raise line");
  });

  it("counts a game exactly on the line as a push", async () => {
    showLog();
    const legend = (): (string | null)[] =>
      within(within(log()).getByRole("list", { name: "Chart colors" }))
        .getAllByRole("listitem")
        .map((item) => item.textContent);
    expect(legend()).toEqual(["Over", "Under", "Line"]);
    await press("Line", "Lower line");
    expect(note()).toBe("points · 10 games · 1 push");
    expect(cards().slice(0, 2)).toEqual([
      ["Over 26.0", "60%", "6 of 10 games"],
      ["Under 26.0", "30%", "3 of 10 games"],
    ]);
    await userEvent.click(within(log()).getByRole("radio", { name: /, 26 PTS/ }));
    expect(detail()).toContain("Push");
    expect(legend()).toEqual(["Over", "Under", "Push", "Line"]);
  });

  it("stops at 0.5", async () => {
    showLog(knicks(), { initialMarket: "stl" });
    const lower = within(log()).getByRole("button", { name: "Lower line" });
    for (let step = 0; step < 6; step += 1) {
      await userEvent.click(lower);
    }
    expect(cards()[0]?.[0]).toBe("Over 0.5");
    expect(lower.getAttribute("aria-disabled")).toBe("true");
  });

  it("goes back to the posted line for another stat, and keeps the filters", async () => {
    showLog();
    await press("Venue", "Home");
    await press("Line", "Raise line");
    await userEvent.click(screen.getByRole("button", { name: "REB" }));
    expect(note()).toBe("rebounds · 5 games · Home");
    expect(within(log()).queryByRole("button", { name: "Reset line" })).toBeNull();
  });

  it("starts near the projection when no line is posted, and takes no side", async () => {
    showLog(knicks(), { initialMarket: "fg3m" });
    expect(within(log()).getByText("No posted line")).toBeTruthy();
    expect(cards()).toEqual([
      ["Over 3.5", "0%", "0 of 10 games"],
      ["Under 3.5", "100%", "10 of 10 games"],
      ["Average", "2.0", "-1.5 vs line"],
      ["Projected", "3.5", "0.0 vs line"],
    ]);
    const sides = (): (string | undefined)[] => bars().map((bar) => bar.dataset.side);
    expect(new Set(sides())).toEqual(new Set(["none"]));
    expect(chosen()).toBe("Oct 22 @ ORL, 2 3PM");
    expect(detail()).not.toMatch(/Over|Under/);
    expect(within(log()).queryByText("Under")).toBeNull();
    await press("Line", "Lower line");
    expect(cards()[0]?.[0]).toBe("Over 3.0");
    expect(new Set(sides())).toEqual(new Set(["none"]));
  });
});

describe("one game", () => {
  it("shows the latest game until another is chosen", async () => {
    showLog();
    expect(detail()).toBe("Oct 22 @ ORL33Over41 min · Starter · Did not play: Micah Lang, Eden Brooks");
    await userEvent.click(within(log()).getByRole("radio", { name: "Oct 14 @ BOS, 10 PTS, under" }));
    expect(detail()).toBe("Oct 14 @ BOS10Under33 min · Starter · Full roster");
  });

  it("chooses a game without a pointer over it, as a screen reader does", () => {
    showLog();
    fireEvent.click(bars()[1]!);
    expect(chosen()).toContain("Oct 14");
  });

  it("follows the pointer", async () => {
    showLog();
    await userEvent.hover(bars()[2]!);
    expect(chosen()).toBe("Oct 15 vs ATL, 28 PTS, over");
    await userEvent.unhover(bars()[2]!);
    expect(chosen()).toBe("Oct 15 vs ATL, 28 PTS, over");
  });

  it("moves with the arrow keys, through one tab stop", async () => {
    showLog();
    expect(bars().filter((bar) => bar.tabIndex === 0)).toHaveLength(1);
    bars().at(-1)?.focus();
    for (const [key, day] of [
      ["{ArrowRight}", 22],
      ["{ArrowLeft}", 21],
      ["{ArrowUp}", 20],
      ["{Home}", 13],
      ["{ArrowLeft}", 13],
      ["{ArrowDown}", 14],
      ["{End}", 22],
    ] as const) {
      await userEvent.keyboard(key);
      expect(chosen(), key).toContain(`Oct ${day}`);
      expect(document.activeElement?.getAttribute("aria-label"), key).toBe(chosen());
    }
    expect(bars().filter((bar) => bar.tabIndex === 0)).toHaveLength(1);
  });

  it("does not scroll the page from the first or last game", () => {
    showLog();
    const scrolls = (key: string): boolean => fireEvent.keyDown(bars().at(-1)!, { key });
    expect(scrolls("ArrowDown")).toBe(false);
    expect(scrolls("Home")).toBe(false);
    expect(scrolls("ArrowUp")).toBe(false);
    expect(scrolls("PageDown")).toBe(true);
  });

  it("stays chosen while the filters still show it", async () => {
    showLog();
    await userEvent.click(bars().at(-3)!);
    await press("Range", "L5");
    expect(chosen()).toContain("Oct 20");
    await press("Venue", "Home");
    expect(chosen()).toContain("Oct 21");
  });

  it("names three missing teammates and counts the rest", () => {
    const names = ["Ann", "Bo", "Cy", "Di", "Ed"];
    showLog(knicks({ missed: Object.fromEntries(names.map((name) => [name, [11]])) }));
    expect(detail()).toContain("Did not play: Ann, Bo, Cy, +2");
  });

  it("leaves out teammates who have never played", () => {
    const always = POINTS.map((_, index) => index);
    showLog(knicks({ missed: { Ann: [11], Never: always } }));
    expect(detail()).toMatch(/Did not play: Ann$/);
    expect(within(log()).queryByRole("button", { name: "Never" })).toBeNull();
  });

  it("does not claim a full roster without teammates to check", () => {
    showLog(knicks({ missed: {} }));
    expect(detail()).toMatch(/41 min · Starter$/);
  });
});

describe("the chart", () => {
  const long = (count: number): Gamelog =>
    knicks({
      games: Array.from({ length: count }, (_, index) =>
        loggedGame(index, 20, { date_et: new Date(Date.UTC(2026, 8, index + 1)).toISOString().slice(0, 10) }),
      ),
    });

  it("labels the bars only while they fit", async () => {
    showLog(long(21));
    await press("Range", "L20");
    expect(screen.queryAllByTestId("log-opponent")).toHaveLength(20);
    await press("Range", "Season");
    expect(bars()).toHaveLength(21);
    expect(bars().every((bar) => bar.textContent === "")).toBe(true);
    expect(screen.queryAllByTestId("log-opponent")).toEqual([]);
  });

  it("labels at most ten bars on a phone", async () => {
    usePhoneScreen();
    showLog(long(21));
    await userEvent.click(screen.getByRole("tab", { name: "Game log" }));
    expect(screen.queryAllByTestId("log-opponent")).toHaveLength(10);
    await press("Range", "L20");
    expect(bars()).toHaveLength(20);
    expect(screen.queryAllByTestId("log-opponent")).toEqual([]);
  });

  it("puts the line and every bar on the same scale", () => {
    showLog(knicks({ games: [loggedGame(1, 20), loggedGame(2, 40)] }));
    const heights = bars().map((bar) => parseFloat(bar.style.getPropertyValue("--height")));
    const line = parseFloat(screen.getByTestId("log-line").style.bottom);
    expect(heights[1]).toBeCloseTo(100 / 1.15, 1);
    expect(heights[0]).toBeCloseTo(50 / 1.15, 1);
    expect(line).toBeCloseTo((26.5 / 40) * (100 / 1.15), 1);
    expect(screen.getByTestId("log-line").textContent).toBe("26.5");
  });
});

describe("the axis", () => {
  it("leaves out a number that the line's label would cover", async () => {
    showLog(knicks({ games: [loggedGame(1, 20), loggedGame(2, 30)] }));
    const numbers = (): (string | null)[] =>
      [...log().querySelectorAll(".log-tick")].map((tick) => tick.textContent).filter(Boolean);
    expect(numbers()).toEqual(["0", "10", "20", "30"]);
    await press("Line", "Raise line");
    await press("Line", "Raise line");
    expect(numbers()).toEqual(["0", "10", "20"]);
  });
});

describe("the table", () => {
  const rows = (): string[][] =>
    within(within(log()).getByRole("table"))
      .getAllByRole("row")
      .map((row) => [...row.children].map((cell) => cell.textContent ?? ""));

  it("is closed until asked for, and lists the same games, newest first", async () => {
    showLog();
    const summary = within(log()).getByText("View as table");
    expect(summary.closest("details")?.open).toBe(false);
    await userEvent.click(summary);
    expect(summary.closest("details")?.open).toBe(true);
    await press("Range", "L5");
    expect(rows()).toHaveLength(6);
    expect(rows().slice(0, 2)).toEqual([
      ["Date", "Game", "Min", "PTS", "Result", "REB", "AST", "3PM"],
      ["Oct 22", "@ ORL", "41", "33", "Over", "4", "6", "2"],
    ]);
  });

  it("shows the chosen stat once, and no result without a posted line", () => {
    showLog(knicks(), { initialMarket: "fg3m" });
    expect(rows()[0]).toEqual(["Date", "Game", "Min", "3PM", "PTS", "REB", "AST"]);
    cleanup();
    showLog(knicks(), { initialMarket: "pra" });
    expect(rows()[0]?.filter((name) => name === "PRA")).toHaveLength(1);
  });
});

describe("filters on a phone", () => {
  async function openLog(): Promise<void> {
    usePhoneScreen();
    showLog();
    await userEvent.click(screen.getByRole("tab", { name: "Game log" }));
  }
  const button = (): HTMLElement => within(log()).getByRole("button", { name: /^Filters/ });
  const sheet = (): HTMLElement => screen.getByRole("dialog", { name: "Filter games" });

  it("keeps the range and the line on the page, and the rest in a sheet", async () => {
    await openLog();
    expect(within(log()).getByRole("group", { name: "Range" })).toBeTruthy();
    expect(within(log()).getByRole("group", { name: "Line" })).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();
    await userEvent.click(button());
    for (const name of ["Venue", "Role", "Teammates", "Teammate status"]) {
      expect(within(sheet()).getByRole("group", { name })).toBeTruthy();
    }
    expect(within(sheet()).getByRole("combobox", { name: "Opponent" })).toBeTruthy();
    expect(within(sheet()).queryByRole("group", { name: "Range" })).toBeNull();
  });

  it("counts the filters on the button, and the games on the way out", async () => {
    await openLog();
    expect(note()).toBe("10 games");
    expect(button().textContent).toBe("Filters");
    await userEvent.click(button());
    await press("Venue", "Away");
    await userEvent.click(within(sheet()).getByRole("button", { name: /^Eden Brooks/ }));
    expect(button().textContent).toBe("Filters · 2");
    expect(within(log()).queryByRole("button", { name: "Reset filters" })).toBeNull();
    await userEvent.click(within(sheet()).getByRole("button", { name: "Show 2 games" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(button());
    expect(note()).toBe("2 games · Away · Eden Brooks out");
    await userEvent.click(button());
    await userEvent.click(within(sheet()).getByRole("button", { name: "Micah Lang 1 out" }));
    expect(within(sheet()).getByRole("button", { name: "Show 1 game" })).toBeTruthy();
  });

  it("counts the games each teammate missed in the range, whatever the other filters", async () => {
    await openLog();
    await userEvent.click(button());
    await press("Venue", "Home");
    expect(within(sheet()).getByRole("button", { name: "Eden Brooks 2 out" })).toBeTruthy();
  });

  it("resets inside the sheet without closing it", async () => {
    await openLog();
    await userEvent.click(button());
    await press("Venue", "Away");
    await userEvent.click(within(sheet()).getByRole("button", { name: "Reset" }));
    expect(within(sheet()).getByRole("button", { name: "Show 10 games" })).toBeTruthy();
    expect(button().textContent).toBe("Filters");
  });

  it("closes on a tap outside, not on a tap inside", async () => {
    await openLog();
    await userEvent.click(button());
    await userEvent.click(within(sheet()).getByRole("heading", { name: "Filter games" }));
    await userEvent.click(sheet());
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(button());
  });

  it("does not say how to use a mouse", async () => {
    await openLog();
    expect(log().textContent).toContain("Tap a bar to see that game.");
    cleanup();
    vi.unstubAllGlobals();
    showLog();
    expect(log().textContent).not.toContain("Tap a bar");
  });
});
