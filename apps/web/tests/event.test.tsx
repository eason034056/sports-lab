import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EventRoute } from "../src/components/event-route";
import { findSlateGame, readEventQuery } from "../src/lib/event-query";
import type { Prop } from "../src/lib/schema";
import { SLIP_STORAGE_KEY, SlipProvider } from "../src/lib/slip";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { navigationState } from "./nav";
import { renderEvent, usePhoneScreen } from "./render-event";
import { slateWith } from "./slate";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

beforeEach(() => {
  navigationState.search = "gameId=syn-den-min";
  navigationState.pathname = "/event";
});

function section(name: string): HTMLElement {
  return screen.getByRole("region", { name });
}

function read(): HTMLElement {
  return section("3 · Our read");
}

function headline(): string {
  return within(read()).getByRole("heading", { level: 3 }).textContent ?? "";
}

function stats(): string[] {
  return within(screen.getByRole("group", { name: "1 · Stat" }))
    .getAllByRole("button")
    .map((button) => button.textContent ?? "");
}

function playerCards(): HTMLElement[] {
  return within(screen.getByRole("list", { name: "2 · Player" })).getAllByRole("button");
}

function nameOn(card: HTMLElement): string {
  return card.querySelector(".player-name")?.textContent ?? "";
}

function players(): string[] {
  return playerCards().map(nameOn);
}

function chosenPlayers(): string[] {
  return playerCards()
    .filter((card) => card.getAttribute("aria-pressed") === "true")
    .map(nameOn);
}

function saved(): Record<string, unknown>[] {
  return JSON.parse(window.localStorage.getItem(SLIP_STORAGE_KEY) ?? "[]") as Record<string, unknown>[];
}

function sampleProp(propId: string): Prop {
  const prop = syntheticSlate().props.find((item) => item.prop_id === propId);
  if (!prop) {
    throw new Error(`no sample prop ${propId}`);
  }
  return prop;
}

describe("event query", () => {
  it("reads the game, player, and market, and ignores the snapshot in old links", () => {
    expect(readEventQuery(new URLSearchParams("gameId=syn-den-min&player=Drew%20Lane&market=reb&point=12h"))).toEqual({
      gameId: "syn-den-min",
      player: "Drew Lane",
      market: "reb",
      from: "today",
    });
    expect(readEventQuery(new URLSearchParams("game=syn-den-min"))).toEqual({
      gameId: "syn-den-min",
      player: null,
      market: null,
      from: "today",
    });
    expect(readEventQuery(new URLSearchParams("market=nope&gameId=%20"))).toEqual({
      gameId: null,
      player: null,
      market: null,
      from: "today",
    });
  });

  it("falls back to the first slate game and reports an unknown id", () => {
    const slate = syntheticSlate();
    expect(findSlateGame(slate, null)).toMatchObject({ kind: "found", game: { game_id: "syn-cle-orl" } });
    expect(findSlateGame(slate, "syn-den-min")).toMatchObject({ kind: "found", game: { home_name: "Timberwolves" } });
    expect(findSlateGame(slate, "not-a-game")).toEqual({ kind: "missing", gameId: "not-a-game" });
  });
});

describe("event header", () => {
  it("names the game, its time, and when the reads were updated", () => {
    renderEvent();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Celtics @ Knicks");
    expect(screen.getByText("Tue, Nov 10 · 7:30 PM ET")).toBeTruthy();
    expect(screen.getByText("Updated 9:42 AM ET")).toBeTruthy();
    expect(screen.getByRole("link", { name: "All games" }).getAttribute("href")).toBe("/");
  });

  it("dates the update by this game, not by the newest one on the board", () => {
    const other = sampleProp("sam-ortiz-pts-6h");
    renderEvent({
      slate: slateWith({ game_id: "syn-bos-nyk", as_of: "2026-11-10T21:30:00Z" }, { ...other, as_of: "2026-11-10T23:30:00Z" }),
    });
    expect(screen.getByText("Updated 4:30 PM ET")).toBeTruthy();
  });

  it("shortens the full club names that the board publishes", () => {
    const slate = syntheticSlate();
    renderEvent({
      slate: {
        ...slate,
        games: slate.games.map((game) =>
          game.game_id === "syn-bos-nyk" ? { ...game, away_name: "Boston Celtics", home_name: "New York Knicks" } : game,
        ),
      },
    });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Celtics @ Knicks");
  });
});

describe("newest snapshot", () => {
  it("opens each game at its own newest snapshot, with no switch", () => {
    renderEvent({ gameId: "syn-sas-dal", initialPlayer: "Sam Ortiz" });
    expect(headline()).toBe("Under 20.5 points");
    expect(screen.queryByRole("button", { name: /^(12h|6h|3h|1h)$/ })).toBeNull();
  });

  it("does not list a player the newest snapshot dropped", () => {
    renderEvent({ gameId: "syn-cle-orl" });
    expect(players()).toEqual(["Alexander Kingsley-Rowan", "Jordan Hale"]);
  });

  it("says nothing about a missing player when the link names none", () => {
    renderEvent();
    expect(screen.queryByText(/^No points pick/)).toBeNull();
  });

  it("says so when a link names a player who is no longer listed", async () => {
    const user = userEvent.setup();
    renderEvent({ gameId: "syn-cle-orl", initialPlayer: "Morgan Peak" });
    const notice = "No points pick for that player in the latest update. Showing Alexander Kingsley-Rowan.";
    expect(screen.getAllByRole("status").map((status) => status.textContent)).toContain(notice);
    expect(players()).not.toContain("Morgan Peak");
    expect(read().textContent).not.toContain("Morgan Peak");
    await user.click(screen.getByRole("button", { name: /^Jordan Hale/ }));
    expect(screen.queryByText(/^No points pick/)).toBeNull();
  });
});

describe("choosing a stat", () => {
  it("shows five stats and keeps the other five under More", async () => {
    const user = userEvent.setup();
    renderEvent();
    expect(stats()).toEqual(["PTS", "REB", "AST", "3PM", "PRA", "More"]);
    const more = screen.getByRole("button", { name: "More" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    await user.click(more);
    expect(stats()).toEqual(["PTS", "REB", "AST", "3PM", "PRA", "STL", "BLK", "P+R", "P+A", "R+A", "Less"]);
    expect(screen.getByRole("button", { name: "Less" }).getAttribute("aria-expanded")).toBe("true");
  });

  it("opens More for a link to a stat inside it, and keeps that stat when More closes", async () => {
    const user = userEvent.setup();
    renderEvent({ initialMarket: "stl", initialPlayer: "Riley West" });
    expect(stats()).toHaveLength(11);
    expect(screen.getByRole("button", { name: "STL", pressed: true })).toBeTruthy();
    expect(chosenPlayers()).toEqual(["Riley West"]);
    await user.click(screen.getByRole("button", { name: "Less" }));
    expect(stats()).toEqual(["PTS", "REB", "AST", "3PM", "PRA", "STL", "More"]);
  });

  it("keeps the player when the stat changes", async () => {
    const user = userEvent.setup();
    renderEvent({ initialPlayer: "Riley West" });
    await user.click(screen.getByRole("button", { name: "REB" }));
    expect(chosenPlayers()).toEqual(["Riley West"]);
    expect(headline()).toBe("Under 7.5 rebounds");
  });

  it("says when nobody has a pick for the stat, and lets the visitor choose another", async () => {
    const user = userEvent.setup();
    renderEvent({ slate: slateWith({ game_id: "syn-bos-nyk", player: "Casey North", team: "NYK" }), initialMarket: "blk" });
    expect(screen.getByText("No blocks picks for this game yet. Try another stat.")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "2 · Player" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "PTS" }));
    expect(headline()).toBe("Over 24.5 points");
  });

  it("says when the game has no picks at all", () => {
    renderEvent({ slate: slateWith(sampleProp("sam-ortiz-pts-6h")) });
    expect(screen.getByText("No picks posted for this game yet. Check back closer to tip-off.")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "1 · Stat" })).toBeNull();
    expect(screen.queryByText(/^Updated/)).toBeNull();
  });
});

describe("choosing a player", () => {
  it("ranks players the way the other pages do", () => {
    renderEvent({
      slate: slateWith(
        { game_id: "syn-bos-nyk", player: "Big Edge", prediction: 34.5, std_10: 20 },
        { game_id: "syn-bos-nyk", player: "No Line", line: null },
        { game_id: "syn-bos-nyk", player: "Steady Edge", prediction: 22, std_10: 2 },
      ),
    });
    expect(players()).toEqual(["Steady Edge", "Big Edge", "No Line"]);
    expect(chosenPlayers()).toEqual(["Steady Edge"]);
  });

  it("shows each line and lean", () => {
    renderEvent({
      slate: slateWith(
        { game_id: "syn-bos-nyk", player: "Ann Over", team: "BOS", position: "F-C", prediction: 28 },
        { game_id: "syn-bos-nyk", player: "Bo Under", prediction: 20 },
        { game_id: "syn-bos-nyk", player: "Cy Even", prediction: 24.5 },
        { game_id: "syn-bos-nyk", player: "Di Waiting", line: null },
      ),
    });
    for (const name of [
      "Bo Under G · MIN 24.5 Under -4.5",
      "Ann Over F-C · BOS 24.5 Over +3.5",
      "Cy Even G · MIN 24.5 0.0",
      "Di Waiting G · MIN No line",
    ]) {
      expect(screen.getByRole("button", { name }), name).toBeTruthy();
    }
    const letters = playerCards().map((card) => [nameOn(card), card.querySelector("[aria-hidden]")?.textContent]);
    expect(Object.fromEntries(letters)).toEqual({ "Bo Under": "U", "Ann Over": "O" });
  });

  it("changes the read, the game log, and the prices together", async () => {
    const user = userEvent.setup();
    renderEvent();
    expect(headline()).toBe("Over 26.5 points");
    await user.click(screen.getByRole("button", { name: /^Riley West/ }));
    expect(chosenPlayers()).toEqual(["Riley West"]);
    expect(read().textContent).toContain("Riley West · G, BOS");
    expect(headline()).toBe("Over 26.0 points");
    expect(section("Game log").textContent).toContain("Parker Ellis");
    expect(section("Sportsbook prices").textContent).toContain("No-vig consensus over 26.0");
    expect(within(section("Sportsbook prices")).getByRole("row", { name: /^DraftKings/ }).textContent).toContain("26.0");
  });
});

describe("our read", () => {
  it("puts the side and line in the headline and shows the edge as the number", () => {
    renderEvent();
    expect(read().textContent).toContain("Casey North · G, NYK");
    expect(headline()).toBe("Over 26.5 points");
    expect(read().textContent).toContain("Projection 31.0");
    expect(read().textContent).toContain("Edge +4.5");
  });

  it("lists four signals and does not count the projection as agreement", () => {
    renderEvent();
    const rows = within(read()).getAllByRole("listitem").map((row) => [...row.children].map((cell) => cell.textContent));
    expect(rows).toEqual([
      ["", "Market priceNo-vig over price, 3 books", "", "50%", "Neutral"],
      ["", "Last 10 gamesOver 26.5 in 7 of 10", "", "7/10", "Supports"],
      ["", "Season hit rateSeason avg 22.5 vs line 26.5", "", "38%", "Against"],
      ["", "Projection+4.5 vs line 26.5", "", "31.0", "Our read"],
    ]);
    expect(within(read()).getByText("1 of 3 other signals agree.")).toBeTruthy();
    const meters = [...read().querySelectorAll(".signal-meter")].map((meter) => meter.querySelector("span")?.style.width);
    expect(meters).toEqual(["50%", "70%", "38%", undefined]);
  });

  it("says when no other signal has data", () => {
    renderEvent({
      slate: slateWith({ game_id: "syn-bos-nyk", l10_hits: 0, l10_n: 0 }),
      prices: { kind: "not-posted" },
      gamelogs: [],
    });
    expect(within(read()).getByText("No other signals to compare yet.")).toBeTruthy();
  });

  it("names a signal without data instead of calling it neutral", () => {
    renderEvent({ prices: { kind: "not-posted" }, gamelogs: [] });
    const rows = within(read()).getAllByRole("listitem");
    expect(rows[0]?.textContent).toContain("—No data");
    expect(rows[2]?.textContent).toContain("—No data");
    expect(within(read()).getByText("1 of 1 other signal agrees.")).toBeTruthy();
  });

  it("draws the edge from the line toward its side, against a normal swing", () => {
    renderEvent();
    const over = screen.getByTestId("edge-scale");
    expect(over.textContent).toContain("UnderLine 26.5Over");
    expect(over.textContent).toContain("Each end is 6.0 from the line, a normal swing from game to game.");
    expect(within(over).getByTestId("edge-fill").style).toMatchObject({ left: "50%", width: "37.5%" });
    cleanup();
    renderEvent({ slate: slateWith({ game_id: "syn-bos-nyk", prediction: 22, line: 24.5, std_10: 5 }) });
    expect(screen.getByTestId("edge-fill").style).toMatchObject({ right: "50%", width: "25%" });
  });

  it("stops the edge at the end of the scale", () => {
    renderEvent({ slate: slateWith({ game_id: "syn-bos-nyk", prediction: 40, line: 24.5, std_10: 5 }) });
    expect(screen.getByTestId("edge-fill").style.width).toBe("50%");
  });

  it.each([null, 0, undefined])("draws no scale when the swing is %s", (std_10) => {
    renderEvent({ slate: slateWith({ game_id: "syn-bos-nyk", std_10 }) });
    expect(screen.queryByTestId("edge-scale")).toBeNull();
    expect(read().textContent).toContain("Edge +0.5");
  });

  it("has no side to read while the line is missing", () => {
    renderEvent({ initialMarket: "fg3m", initialPlayer: "Casey North" });
    expect(headline()).toBe("No line yet");
    expect(read().textContent).toContain("We project 3.5 threes. A read appears once sportsbooks post a line.");
    expect(within(read()).queryByRole("listitem")).toBeNull();
    expect(within(read()).queryByRole("button")).toBeNull();
  });

  it("has no side to read when the projection is the line", () => {
    renderEvent({ slate: slateWith({ game_id: "syn-bos-nyk", prediction: 24.5, line: 24.5 }) });
    expect(headline()).toBe("No side at 24.5 points");
    expect(read().textContent).toContain("We project 24.5 points, the same as the line.");
    expect(within(read()).queryByRole("listitem")).toBeNull();
    expect(within(read()).queryByRole("button")).toBeNull();
  });
});

describe("adding to the slip", () => {
  it("saves the side we read, then removes it", async () => {
    const user = userEvent.setup();
    renderEvent();
    const add = within(read()).getByRole("button", { name: "Add Over 26.5 to slip: Casey North points" });
    expect(add.textContent).toBe("Add Over 26.5 to slip");
    await user.click(add);
    expect(saved()).toEqual([
      expect.objectContaining({
        propId: "casey-north-pts",
        player: "Casey North",
        lean: "Over",
        line: 26.5,
        edge: 4.5,
        point: "3h",
        matchup: "BOS @ NYK",
        dateEt: "2026-11-10",
      }),
    ]);
    expect(screen.getAllByRole("link", { name: "Bet Slip 1 saved" })).toHaveLength(2);
    const added = within(read()).getByRole("button", { name: "Over 26.5 in slip: Casey North points, remove" });
    expect(added.textContent).toBe("✓ Over 26.5 in slip");
    await user.click(added);
    expect(saved()).toEqual([]);
  });

  it("saves the other side instead, and never both", async () => {
    const user = userEvent.setup();
    renderEvent();
    await user.click(within(read()).getByRole("button", { name: /^Add Over 26.5 to slip/ }));
    await user.click(within(read()).getByRole("button", { name: "Under instead: Casey North points" }));
    expect(saved()).toEqual([expect.objectContaining({ propId: "casey-north-pts", lean: "Under", line: 26.5 })]);
    expect(within(read()).getByRole("button", { name: /^Add Over 26.5 to slip/ })).toBeTruthy();
    const under = within(read()).getByRole("button", { name: "Under in slip: Casey North points, remove" });
    expect(under.textContent).toBe("✓ Under in slip");
    expect(within(read()).getByRole("button", { name: /^Add Over/ }).textContent).toBe("Add Over 26.5 to slip");
    await user.click(within(read()).getByRole("button", { name: /^Add Over 26.5 to slip/ }));
    expect(saved()).toEqual([expect.objectContaining({ lean: "Over" })]);
    await user.click(within(read()).getByRole("button", { name: /^Under instead/ }));
    await user.click(within(read()).getByRole("button", { name: /^Under in slip/ }));
    expect(saved()).toEqual([]);
  });

  it("keeps a saved pick in its place when the side changes", async () => {
    const user = userEvent.setup();
    renderEvent();
    await user.click(within(read()).getByRole("button", { name: /^Add Over 26.5/ }));
    await user.click(screen.getByRole("button", { name: /^Riley West/ }));
    await user.click(within(read()).getByRole("button", { name: /^Add Over 26.0/ }));
    await user.click(screen.getByRole("button", { name: /^Casey North/ }));
    await user.click(within(read()).getByRole("button", { name: /^Under instead/ }));
    expect(saved().map((item) => [item.player, item.lean])).toEqual([
      ["Casey North", "Under"],
      ["Riley West", "Over"],
    ]);
  });

  it("shows the line that was saved, not the one on the board now", () => {
    window.localStorage.setItem(
      SLIP_STORAGE_KEY,
      JSON.stringify([{ propId: "casey-north-pts-3h", label: "Casey North points", lean: "Over", line: 25.5 }]),
    );
    renderEvent();
    expect(within(read()).getByRole("button", { name: /^Over 25.5 in slip/ })).toBeTruthy();
  });

  it("recognizes a pick that was saved at an earlier snapshot", async () => {
    const user = userEvent.setup();
    window.localStorage.setItem(
      SLIP_STORAGE_KEY,
      JSON.stringify([{ propId: "casey-north-pts-12h", label: "Casey North points", lean: "Over", line: 25.5 }]),
    );
    renderEvent();
    await user.click(within(read()).getByRole("button", { name: /^Over 25.5 in slip/ }));
    expect(saved()).toEqual([]);
  });

  it("treats a pick saved without a side as the side we read", () => {
    window.localStorage.setItem(
      SLIP_STORAGE_KEY,
      JSON.stringify([{ propId: "casey-north-pts-3h", label: "Casey North points" }]),
    );
    renderEvent();
    expect(within(read()).getByRole("button", { name: /^Over 26.5 in slip/ })).toBeTruthy();
  });

  it("keeps a saved pick when its line disappears, and still lets the visitor remove it", async () => {
    const user = userEvent.setup();
    const item = { propId: "casey-north-fg3m-3h", label: "Casey North threes", lean: "Over", line: 2.5 };
    window.localStorage.setItem(SLIP_STORAGE_KEY, JSON.stringify([item]));
    renderEvent({ initialMarket: "fg3m", initialPlayer: "Casey North" });
    await waitFor(() => expect(screen.getAllByRole("link", { name: "Bet Slip 1 saved" })).toHaveLength(2));
    expect(saved()).toEqual([item]);
    const name = "Over 2.5 in slip: Casey North threes, remove";
    expect(within(screen.getByTestId("slip-bar")).getByRole("button", { name })).toBeTruthy();
    await user.click(within(read()).getByRole("button", { name }));
    expect(saved()).toEqual([]);
  });
});

describe("sportsbook prices", () => {
  it("lists each book's line, prices, margin, and no-vig price", () => {
    renderEvent();
    const prices = section("Sportsbook prices");
    const rows = within(prices)
      .getAllByRole("row")
      .map((row) => [...row.children].map((cell) => cell.textContent));
    expect(rows).toEqual([
      ["Book", "Line", "Over", "Under", "Fair over"],
      ["DraftKingsvig 4.7%", "26.5", "-115", "-105", "51%"],
      ["FanDuelvig 4.8%", "27.0", "-108", "-112", "50%"],
      ["BetMGMvig 4.8%", "26.5", "-110", "-110", "50%"],
      ["Caesarsvig 4.5%", "26.0", "+100", "-120", "48%"],
      ["ESPN BETvig 4.6%", "26.5", "-102", "-118", "48%"],
    ]);
    expect(within(prices).getByText(/^No-vig consensus over 26.5/).textContent).toBe("No-vig consensus over 26.5 50%");
  });

  it("leaves out what a one-sided price cannot say", () => {
    const slate = syntheticSlate();
    const prop = sampleProp("casey-north-pts-3h");
    const books = [{ bookmaker: "DraftKings", line: null, over_odds: -115, under_odds: null }];
    const game = slate.games.find((item) => item.game_id === "syn-bos-nyk")!;
    renderEvent({
      prices: {
        kind: "ready",
        value: {
          ...game,
          sample: true,
          date_et: slate.date_et,
          snapshot_point: "3h",
          as_of: slate.as_of,
          freshness: { kind: "fresh" },
          props: [{ ...prop, books }],
        },
      },
    });
    const prices = section("Sportsbook prices");
    const row = within(prices).getAllByRole("row")[1];
    expect([...(row?.children ?? [])].map((cell) => cell.textContent)).toEqual(["DraftKings", "—", "-115", "—", "—"]);
    expect(within(prices).getByText(/^No-vig consensus/).textContent).toBe("No-vig consensus over 26.5 —");
  });

  it.each([
    ["not-posted", "No sportsbook prices posted yet."],
    ["unreachable", "The sportsbook prices didn't load. Reload the page to try again."],
    ["invalid", "The sportsbook prices didn't load. Reload the page to try again."],
  ] as const)("keeps the read when the prices are %s", (kind, message) => {
    renderEvent({ prices: { kind } });
    expect(within(section("Sportsbook prices")).getByText(message)).toBeTruthy();
    expect(headline()).toBe("Over 26.5 points");
  });

  it("has no prices for a prop without a line", () => {
    renderEvent({ initialMarket: "fg3m", initialPlayer: "Casey North" });
    expect(within(section("Sportsbook prices")).getByText("No sportsbook prices posted yet.")).toBeTruthy();
    expect(within(section("Sportsbook prices")).queryByRole("table")).toBeNull();
  });
});

describe("sections on a phone", () => {
  it("shows every section at once on a wide screen, without tabs", () => {
    renderEvent();
    expect(screen.queryByRole("tablist")).toBeNull();
    expect(screen.queryByRole("tabpanel")).toBeNull();
    for (const name of ["3 · Our read", "Game log", "Sportsbook prices"]) {
      expect(section(name)).toBeTruthy();
    }
  });

  it("puts the sections behind tabs", async () => {
    usePhoneScreen();
    const user = userEvent.setup();
    renderEvent();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Our read", "Game log", "Odds"]);
    expect(within(screen.getByRole("tabpanel", { name: "Our read" })).getByText("Casey North · G, NYK")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Odds" }));
    expect(screen.getByRole("tab", { name: "Odds", selected: true })).toBeTruthy();
    const odds = screen.getByRole("tabpanel", { name: "Odds" });
    expect(within(odds).getByText("DraftKings")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Odds" }).getAttribute("aria-controls")).toBe(odds.id);
    expect(screen.getAllByRole("tabpanel")).toHaveLength(1);
  });

  it("moves between tabs with the arrow keys", async () => {
    usePhoneScreen();
    const user = userEvent.setup();
    renderEvent();
    await user.click(screen.getByRole("tab", { name: "Our read" }));
    for (const [key, name] of [
      ["{ArrowRight}", "Game log"],
      ["{ArrowRight}", "Odds"],
      ["{ArrowRight}", "Our read"],
      ["{ArrowLeft}", "Odds"],
      ["{Home}", "Our read"],
      ["{End}", "Odds"],
    ] as const) {
      await user.keyboard(key);
      expect(document.activeElement?.textContent).toBe(name);
      expect(screen.getByRole("tab", { selected: true }).textContent).toBe(name);
    }
    expect(screen.getAllByRole("tab").map((tab) => tab.tabIndex)).toEqual([-1, -1, 0]);
  });

  it("keeps the game log filters while another tab is open", async () => {
    usePhoneScreen();
    const user = userEvent.setup();
    renderEvent();
    await user.click(screen.getByRole("tab", { name: "Game log" }));
    await user.click(screen.getByRole("button", { name: "L5" }));
    await user.click(screen.getByRole("tab", { name: "Odds" }));
    await user.click(screen.getByRole("tab", { name: "Game log" }));
    expect(screen.getByRole("button", { name: "L5", pressed: true })).toBeTruthy();
    expect(within(screen.getByRole("radiogroup")).getAllByRole("radio")).toHaveLength(5);
  });

  it("offers the same slip buttons in the bar at the bottom, with the player named", async () => {
    const user = userEvent.setup();
    renderEvent();
    const bar = screen.getByTestId("slip-bar");
    expect(bar.textContent).toContain("Casey North · points");
    await user.click(within(bar).getByRole("button", { name: /^Add Over 26.5 to slip/ }));
    expect(within(read()).getByRole("button", { name: /^Over 26.5 in slip/ })).toBeTruthy();
  });

  it("has no bar when there is nothing to add", () => {
    renderEvent({ initialMarket: "fg3m", initialPlayer: "Casey North" });
    expect(screen.queryByTestId("slip-bar")).toBeNull();
  });
});

describe("event route", () => {
  function renderRoute(): void {
    vi.stubEnv("NEXT_PUBLIC_SAMPLE_DATA", "1");
    render(
      <SlipProvider>
        <EventRoute />
      </SlipProvider>,
    );
  }

  it("opens the exact player and market in the link", async () => {
    navigationState.search = "gameId=syn-sas-dal&market=stl&player=Taylor+Moss";
    renderRoute();
    expect(await screen.findByRole("heading", { level: 1, name: "Spurs @ Mavericks" })).toBeTruthy();
    expect(chosenPlayers()).toEqual(["Taylor Moss"]);
    expect(headline()).toBe("Over 1.0 steals");
    expect(screen.getByRole("button", { name: "STL", pressed: true })).toBeTruthy();
    expect(within(section("Sportsbook prices")).getByText("DraftKings")).toBeTruthy();
  });

  it("goes back to Picks when the reader came from there", async () => {
    navigationState.search = "gameId=syn-sas-dal&market=stl&player=Taylor+Moss&from=picks";
    renderRoute();
    expect((await screen.findByRole("link", { name: "All picks" })).getAttribute("href")).toBe("/picks/");
    expect(screen.queryByRole("link", { name: "All games" })).toBeNull();
  });

  it.each(["", "&from=nowhere", "&from=https://example.com"])("goes back to Today for any other link (%j)", async (from) => {
    navigationState.search = `gameId=syn-sas-dal${from}`;
    renderRoute();
    expect((await screen.findByRole("link", { name: "All games" })).getAttribute("href")).toBe("/");
  });

  it("opens an old link at the newest snapshot", async () => {
    navigationState.search = "game=syn-den-min&player=Drew+Lane&market=pts&point=12h";
    renderRoute();
    await screen.findByRole("heading", { level: 1 });
    expect(headline()).toBe("Under 27.5 points");
    expect(read().textContent).toContain("Edge -5.5");
  });

  it("loads the game log of each team", async () => {
    navigationState.search = "gameId=syn-bos-nyk&market=pts";
    const user = userEvent.setup();
    renderRoute();
    for (const name of ["Casey North", "Riley West"]) {
      await user.click(await screen.findByRole("button", { name: new RegExp(`^${name}`) }));
      expect(within(section("Game log")).getAllByRole("radio"), name).toHaveLength(10);
    }
  });

  it("says when the data is a sample", async () => {
    renderRoute();
    expect(await screen.findByText(/^Sample data/)).toBeTruthy();
  });

  it("shows a notice for an unknown game and opens the first game when the id is missing", async () => {
    navigationState.search = "gameId=not-a-game";
    renderRoute();
    expect(await screen.findByRole("heading", { name: "This game isn't on the board" })).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/Timberwolves|Cavaliers/);
    cleanup();
    navigationState.search = "";
    renderRoute();
    expect(await screen.findByRole("heading", { level: 1, name: "Cavaliers @ Magic" })).toBeTruthy();
  });
});
