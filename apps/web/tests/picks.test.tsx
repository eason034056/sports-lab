import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { PicksBoard } from "../src/components/picks-board";
import { TodayBoard } from "../src/components/today-board";
import type { GateReport, Slate } from "../src/lib/schema";
import { SLIP_STORAGE_KEY, SlipProvider } from "../src/lib/slip";
import { syntheticGate, syntheticSlate } from "../src/lib/synthetic-fixtures";
import { slateWith } from "./slate";

afterEach(() => {
  cleanup();
});

function renderBoard(slate: Slate = syntheticSlate(), gate: GateReport | null = syntheticGate()): void {
  render(
    <SlipProvider>
      <PicksBoard slate={slate} gate={gate} />
    </SlipProvider>,
  );
}

function rows(): HTMLElement[] {
  return screen.queryAllByTestId("pick-row");
}

function players(): (string | null)[] {
  return rows().map((row) => within(row).getByRole("link").textContent);
}

function group(name: string) {
  return within(screen.getByRole("group", { name }));
}

function shownIn(name: string): (string | null)[] {
  return group(name)
    .getAllByRole("button")
    .map((button) => button.textContent);
}

function manyPicks(count: number): Slate {
  return slateWith(
    ...Array.from({ length: count }, (_, index) => ({
      player: `Player ${index + 1}`,
      prediction: 24.6 + (count - index) / 10,
      position: index % 2 === 0 ? ("G" as const) : ("F" as const),
    })),
  );
}

describe("what counts as a pick", () => {
  it("lists only props where we lean over or under", () => {
    renderBoard(slateWith({ player: "None", line: null }, { player: "Up" }, { player: "Even", prediction: 24.5 }, { player: "Down", prediction: 20 }));
    expect(players()).toEqual(["Down", "Up"]);
    expect(screen.getByRole("status").textContent).toBe("2 picks");
  });

  it("explains an empty list before sportsbooks post lines", () => {
    renderBoard(slateWith({ line: null }));
    expect(rows()).toEqual([]);
    expect(screen.getByText("No picks yet. They appear once sportsbooks post lines.")).toBeTruthy();
  });

  it("explains an empty list when every posted line matches the projection", () => {
    renderBoard(slateWith({ player: "Even", prediction: 24.5, line: 24.5 }, { player: "Also Even", prediction: 10, line: 10 }));
    expect(rows()).toEqual([]);
    expect(screen.getByText("No picks right now. Every posted line matches our projection, so there is no side to take.")).toBeTruthy();
    expect(screen.queryByText("No picks yet. They appear once sportsbooks post lines.")).toBeNull();
  });

  it("explains an empty list when posted lines are pushes and some lines are still missing", () => {
    renderBoard(
      slateWith(
        { player: "Even", prediction: 24.5, line: 24.5 },
        { player: "Waiting", line: null },
      ),
    );
    expect(rows()).toEqual([]);
    expect(
      screen.getByText("No picks right now. Posted lines all match our projection, and some lines are not posted yet."),
    ).toBeTruthy();
    expect(screen.queryByText("No picks right now. Every posted line matches our projection, so there is no side to take.")).toBeNull();
    expect(screen.queryByText("No picks yet. They appear once sportsbooks post lines.")).toBeNull();
  });
});

describe("ranking", () => {
  it("ranks by the edge compared with the usual spread", () => {
    renderBoard(
      slateWith(
        { player: "Big Raw", prediction: 30.5, line: 24.5, std_10: 12 },
        { player: "Small Steady", prediction: 6.5, line: 4.5, std_10: 1 },
        { player: "Middle", prediction: 21.5, line: 24.5, std_10: 3 },
      ),
    );
    expect(players()).toEqual(["Small Steady", "Middle", "Big Raw"]);
    expect(rows().map((row) => within(row).getByText(/^\d+$/).textContent)).toEqual(["01", "02", "03"]);
  });

  it("uses each game's newest snapshot and has no snapshot switcher", () => {
    renderBoard(
      slateWith(
        { player: "Newest", game_id: "syn-cle-orl", snapshot_point: "1h" },
        { player: "Ruled Out", game_id: "syn-cle-orl", snapshot_point: "3h", prediction: 40 },
        { player: "Still At Six", game_id: "syn-sas-dal", snapshot_point: "6h" },
      ),
    );
    expect(players()).toEqual(["Newest", "Still At Six"]);
    expect(screen.queryByRole("button", { name: /^\d+h$/ })).toBeNull();
  });

  it("keeps every pick from one player", () => {
    renderBoard(slateWith({ player: "Star" }, { player: "Star", market: "pra" }, { player: "Star", market: "pr" }));
    expect(players()).toEqual(["Star", "Star", "Star"]);
  });
});

describe("a pick", () => {
  it("shows the game, the side and line, the last ten for that side, the projection, and the edge", () => {
    renderBoard(slateWith({ prediction: 22, line: 27.5, l10_hits: 3, l10_pushes: 1 }));
    const [row] = rows();
    if (!row) {
      throw new Error("expected a pick");
    }
    expect(within(row).getByText("MIN")).toBeTruthy();
    expect(within(row).getByText("DEN @ MIN · 8:00 PM")).toBeTruthy();
    expect(within(row).getByText("Under 27.5 points")).toBeTruthy();
    expect(within(row).getByText("L10 6/10")).toBeTruthy();
    expect(within(row).getByText("Proj 22.0")).toBeTruthy();
    expect(within(row).getByText("Edge")).toBeTruthy();
    expect(within(row).getByText("-5.5")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/%|p_over|opponent defense|Def #/i);
  });

  it("opens the exact player and market, and names both", () => {
    renderBoard(slateWith({ player: "De'Aaron Fox", market: "stl", prediction: 2.2, line: 1.5 }));
    const link = screen.getByRole("link", { name: "De'Aaron Fox, Over 1.5 steals" });
    const params = new URL(link.getAttribute("href") ?? "", "https://board.local").searchParams;
    expect(Object.fromEntries(params)).toEqual({
      gameId: "syn-den-min",
      market: "stl",
      player: "De'Aaron Fox",
      from: "picks",
    });
  });
});

describe("the slip button", () => {
  it("saves the side and line, then removes them", async () => {
    const user = userEvent.setup();
    renderBoard(slateWith({ prediction: 22, line: 27.5 }));
    const add = screen.getByRole("button", { name: "Add Drew Lane points to slip" });
    expect(add.textContent).toBe("+ Slip");
    await user.click(add);
    const saved: unknown = JSON.parse(window.localStorage.getItem(SLIP_STORAGE_KEY) ?? "");
    expect(saved).toMatchObject([{ player: "Drew Lane", lean: "Under", line: 27.5, edge: -5.5, matchup: "DEN @ MIN", dateEt: "2026-11-10" }]);
    const remove = screen.getByRole("button", { name: "In slip: remove Drew Lane points" });
    expect(remove.textContent).toBe("✓ In slip");
    await user.click(remove);
    expect(window.localStorage.getItem(SLIP_STORAGE_KEY)).toBe("[]");
  });

  it("stays in the slip when the next snapshot posts", () => {
    window.localStorage.setItem(
      SLIP_STORAGE_KEY,
      JSON.stringify([{ propId: "g-1-pts-3h", label: "Drew Lane points", lean: "Over", line: 23.5 }]),
    );
    renderBoard(slateWith({ prop_id: "g-1-pts-1h", snapshot_point: "1h" }));
    expect(screen.getByRole("button", { name: "In slip: remove Drew Lane points" }).textContent).toBe("✓ In slip");
  });

  it("names the saved side when it is not the side of the read", async () => {
    const user = userEvent.setup();
    window.localStorage.setItem(
      SLIP_STORAGE_KEY,
      JSON.stringify([{ propId: "prop-0", label: "Drew Lane points", lean: "Under", line: 24.5 }]),
    );
    renderBoard(slateWith({}));
    const remove = screen.getByRole("button", { name: "Under in slip: remove Drew Lane points" });
    expect(remove.textContent).toBe("✓ Under");
    await user.click(remove);
    expect(window.localStorage.getItem(SLIP_STORAGE_KEY)).toBe("[]");
  });
});

describe("the top fifty", () => {
  it("shows fifty picks until the visitor asks for all of them", async () => {
    const user = userEvent.setup();
    renderBoard(manyPicks(120));
    expect(rows()).toHaveLength(50);
    expect(players().at(-1)).toBe("Player 50");
    await user.click(screen.getByRole("button", { name: "Show all 120 picks" }));
    expect(rows()).toHaveLength(120);
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
    expect(document.activeElement?.textContent).toBe("Player 51");
  });

  it("needs no button for exactly fifty", () => {
    renderBoard(manyPicks(50));
    expect(rows()).toHaveLength(50);
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
  });

  it("filters every pick, then shows the top fifty that match", async () => {
    const user = userEvent.setup();
    renderBoard(manyPicks(120));
    await user.type(screen.getByRole("searchbox", { name: "Search players" }), "player 120");
    expect(players()).toEqual(["Player 120"]);
    await user.clear(screen.getByRole("searchbox"));
    await user.click(screen.getByRole("button", { name: "Show all 120 picks" }));
    await user.selectOptions(screen.getByRole("combobox", { name: "Position" }), "G");
    expect(rows()).toHaveLength(50);
    expect(screen.getByRole("button", { name: "Show all 60 picks" })).toBeTruthy();
  });

  it("separates thousands", () => {
    renderBoard(manyPicks(1432));
    expect(screen.getByRole("button", { name: "Show all 1,432 picks" })).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("1,432 picks");
  });
});

describe("filters", () => {
  it("counts the same picks as the link on Today", () => {
    render(<TodayBoard slate={syntheticSlate()} />);
    const link = screen.getByRole("link", { name: /^All .* picks/ }).textContent;
    cleanup();
    renderBoard();
    expect(`All ${screen.getByRole("status").textContent} →`).toBe(link);
  });

  it("narrows by side", async () => {
    const user = userEvent.setup();
    renderBoard(slateWith({ player: "Up" }, { player: "Down", prediction: 20 }));
    expect(shownIn("Side")).toEqual(["All", "Over", "Under"]);
    await user.click(group("Side").getByRole("button", { name: "Under" }));
    expect(players()).toEqual(["Down"]);
    expect(screen.getByRole("status").textContent).toBe("1 pick");
    await user.click(group("Side").getByRole("button", { name: "Over" }));
    expect(players()).toEqual(["Up"]);
    expect(group("Side").getByRole("button", { pressed: true }).textContent).toBe("Over");
    await user.click(group("Side").getByRole("button", { name: "All" }));
    expect(rows()).toHaveLength(2);
  });

  it("splits every pick into over and under, with none left out", async () => {
    const user = userEvent.setup();
    renderBoard();
    const counts: number[] = [];
    for (const side of ["All", "Over", "Under"]) {
      await user.click(group("Side").getByRole("button", { name: side }));
      counts.push(parseInt(screen.getByRole("status").textContent ?? "", 10));
    }
    const [all = 0, over = 0, under = 0] = counts;
    expect(Math.min(over, under)).toBeGreaterThan(0);
    expect(over + under).toBe(all);
  });

  it("shows five markets and keeps the rest under More", async () => {
    const user = userEvent.setup();
    renderBoard(slateWith({ player: "Points" }, { player: "Steals", market: "stl" }));
    expect(shownIn("Market")).toEqual(["ALL", "PTS", "REB", "AST", "3PM", "PRA", "More"]);
    const more = group("Market").getByRole("button", { name: "More" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    await user.click(more);
    expect(shownIn("Market")).toEqual(["ALL", "PTS", "REB", "AST", "3PM", "PRA", "STL", "BLK", "P+R", "P+A", "R+A", "Less"]);
    expect(more.getAttribute("aria-expanded")).toBe("true");
    await user.click(group("Market").getByRole("button", { name: "STL" }));
    expect(players()).toEqual(["Steals"]);
    await user.click(group("Market").getByRole("button", { name: "Less" }));
    expect(shownIn("Market")).toEqual(["ALL", "PTS", "REB", "AST", "3PM", "PRA", "STL", "More"]);
    await user.click(group("Market").getByRole("button", { name: "PTS" }));
    expect(players()).toEqual(["Points"]);
    expect(shownIn("Market")).toEqual(["ALL", "PTS", "REB", "AST", "3PM", "PRA", "More"]);
  });

  it("narrows by position", async () => {
    const user = userEvent.setup();
    renderBoard(slateWith({ player: "Guard" }, { player: "Big", position: "F-C" }, { player: "Center", position: "C" }));
    const position = screen.getByRole("combobox", { name: "Position" });
    expect(within(position).getAllByRole("option").map((option) => option.textContent)).toEqual([
      "All positions",
      "G",
      "F",
      "C",
      "G-F",
      "F-C",
    ]);
    await user.selectOptions(position, "F-C");
    expect(players()).toEqual(["Big"]);
    await user.selectOptions(position, "All positions");
    expect(rows()).toHaveLength(3);
  });

  it("finds a player by any part of the name, or by team", async () => {
    const user = userEvent.setup();
    renderBoard(slateWith({ player: "Nikola Jokić", team: "DEN" }, { player: "De'Aaron Fox", team: "SAS" }));
    const search = screen.getByRole("searchbox", { name: "Search players" });
    for (const [typed, found] of [
      ["jokic", ["Nikola Jokić"]],
      [" De’Aaron ", ["De'Aaron Fox"]],
      ["sas", ["De'Aaron Fox"]],
      ["zzzz", []],
    ] as const) {
      await user.clear(search);
      await user.type(search, typed);
      expect(players(), typed).toEqual(found);
    }
    expect(screen.getByText("No picks match these filters.")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("0 picks");
  });

  it("points a search with no match to the game on Today", async () => {
    const user = userEvent.setup();
    renderBoard(
      slateWith(
        { player: "Listed" },
        { player: "No Line", line: null },
        { player: "No Side", prediction: 24.5, line: 24.5 },
      ),
    );
    const search = screen.getByRole("searchbox", { name: "Search players" });
    await user.type(search, "No Line");
    expect(players()).toEqual([]);
    expect(screen.getByText("No picks match these filters.")).toBeTruthy();
    expect(screen.getByText(/without a line or without a side/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Today" }).getAttribute("href")).toBe("/");
    await user.clear(search);
    await user.type(search, "No Side");
    expect(players()).toEqual([]);
    expect(screen.getByRole("link", { name: "Today" }).getAttribute("href")).toBe("/");
  });

  it("does not send a side or market miss to Today", async () => {
    const user = userEvent.setup();
    renderBoard(slateWith({ player: "Up" }));
    await user.click(group("Side").getByRole("button", { name: "Under" }));
    expect(players()).toEqual([]);
    expect(screen.getByText("No picks match these filters.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Today" })).toBeNull();
    await user.click(group("Side").getByRole("button", { name: "All" }));
    await user.click(group("Market").getByRole("button", { name: "REB" }));
    expect(players()).toEqual([]);
    expect(screen.getByText("No picks match these filters.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Today" })).toBeNull();
  });

  it("does not send a market or position miss to Today", async () => {
    const user = userEvent.setup();
    renderBoard(slateWith({ player: "Up", market: "pts", position: "G" }));
    await user.click(group("Market").getByRole("button", { name: "REB" }));
    expect(players()).toEqual([]);
    expect(screen.getByText("No picks match these filters.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Today" })).toBeNull();
    await user.click(group("Market").getByRole("button", { name: "ALL" }));
    await user.selectOptions(screen.getByRole("combobox", { name: "Position" }), "C");
    expect(players()).toEqual([]);
    expect(screen.getByText("No picks match these filters.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Today" })).toBeNull();
  });

  it("keeps the Today hint off when a listed player is hidden by another filter", async () => {
    const user = userEvent.setup();
    renderBoard(slateWith({ player: "Drew Lane", prediction: 20, line: 27.5, market: "pts" }));
    const search = screen.getByRole("searchbox", { name: "Search players" });
    await user.type(search, "Drew Lane");
    expect(players()).toEqual(["Drew Lane"]);
    await user.click(group("Side").getByRole("button", { name: "Over" }));
    expect(players()).toEqual([]);
    expect(screen.getByText("No picks match these filters.")).toBeTruthy();
    expect(screen.queryByText(/without a line or without a side/)).toBeNull();
    expect(screen.queryByRole("link", { name: "Today" })).toBeNull();
    await user.click(group("Side").getByRole("button", { name: "All" }));
    await user.click(group("Market").getByRole("button", { name: "REB" }));
    expect(players()).toEqual([]);
    expect(screen.getByText("No picks match these filters.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Today" })).toBeNull();
  });

  it("still points to Today when a search misses and another filter is on", async () => {
    const user = userEvent.setup();
    renderBoard(
      slateWith(
        { player: "Listed" },
        { player: "No Line", line: null },
        { player: "No Side", prediction: 24.5, line: 24.5 },
      ),
    );
    const search = screen.getByRole("searchbox", { name: "Search players" });
    await user.type(search, "No Line");
    await user.click(group("Side").getByRole("button", { name: "Over" }));
    expect(players()).toEqual([]);
    expect(screen.getByText("No picks match these filters.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Today" }).getAttribute("href")).toBe("/");
    await user.clear(search);
    await user.type(search, "No Side");
    await user.click(group("Market").getByRole("button", { name: "REB" }));
    expect(players()).toEqual([]);
    expect(screen.getByRole("link", { name: "Today" }).getAttribute("href")).toBe("/");
  });

  it("applies every filter together", async () => {
    const user = userEvent.setup();
    renderBoard(
      slateWith(
        { player: "Match", market: "reb", position: "C" },
        { player: "Match Market", market: "ast", position: "C" },
        { player: "Match Position", market: "reb", position: "G" },
        { player: "Match Side", market: "reb", position: "C", prediction: 20 },
        { player: "Other", market: "reb", position: "C" },
      ),
    );
    await user.click(group("Side").getByRole("button", { name: "Over" }));
    await user.click(group("Market").getByRole("button", { name: "REB" }));
    await user.selectOptions(screen.getByRole("combobox", { name: "Position" }), "C");
    await user.type(screen.getByRole("searchbox"), "match");
    expect(players()).toEqual(["Match"]);
  });
});

describe("the backtest gate", () => {
  const gate = syntheticGate();
  const failed = { ...gate, cells: gate.cells.map((cell) => ({ ...cell, passed: false })) };
  const passed = { ...gate, cells: gate.cells.map((cell) => ({ ...cell, passed: true })) };

  it("never hides or reorders a pick, and never closes a market", async () => {
    const user = userEvent.setup();
    const seen = [];
    for (const report of [failed, passed, null]) {
      renderBoard(syntheticSlate(), report);
      await user.click(screen.getByRole("button", { name: /Show all/ }));
      await user.click(group("Market").getByRole("button", { name: "More" }));
      seen.push({
        picks: rows().map((row) => within(row).getByRole("link").getAttribute("href")),
        markets: shownIn("Market"),
      });
      cleanup();
    }
    expect(seen[0]?.picks.length).toBeGreaterThan(50);
    expect(seen[0]).toEqual(seen[2]);
    expect(seen[1]).toEqual(seen[2]);
  });

  it("explains the label only when some picks carry it", () => {
    renderBoard(syntheticSlate(), failed);
    expect(screen.getByText(/has not passed our backtest/)).toBeTruthy();
    cleanup();
    for (const report of [passed, null]) {
      renderBoard(syntheticSlate(), report);
      expect(document.body.textContent).not.toMatch(/Unvalidated/);
      cleanup();
    }
  });
});
