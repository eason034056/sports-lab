import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { TodayBoard } from "../src/components/today-board";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { slateWith } from "./slate";

afterEach(() => {
  cleanup();
});

function topPlayers(): (string | null)[] {
  return screen.queryAllByTestId("top-read").map((card) => within(card).getByRole("heading").textContent);
}

function card(player: string): HTMLElement {
  return screen.getByRole("link", { name: new RegExp(`^#\\d.*${player}`) });
}

function query(link: HTMLElement): Record<string, string> {
  return Object.fromEntries(new URL(link.getAttribute("href") ?? "", "https://board.local").searchParams);
}

describe("top reads", () => {
  it("ranks by the edge compared with the usual spread, not by the raw edge", () => {
    render(
      <TodayBoard
        slate={slateWith(
          { player: "Big Raw", prediction: 30.5, line: 24.5, std_10: 12 },
          { player: "Small Steady", prediction: 6.5, line: 4.5, std_10: 1 },
          { player: "Middle", prediction: 21.5, line: 24.5, std_10: 3 },
          { player: "Fourth", prediction: 25, line: 24.5, std_10: 5 },
        )}
      />,
    );
    expect(topPlayers()).toEqual(["Small Steady", "Middle", "Big Raw"]);
    expect(screen.getAllByText(/^#\d$/).map((rank) => rank.textContent)).toEqual(["#1", "#2", "#3"]);
  });

  it("uses each game's newest snapshot, even when games are at different points", () => {
    render(
      <TodayBoard
        slate={slateWith(
          { player: "Newest", game_id: "syn-cle-orl", snapshot_point: "1h" },
          { player: "Ruled Out", game_id: "syn-cle-orl", snapshot_point: "3h", prediction: 40 },
          { player: "Still At Six", game_id: "syn-sas-dal", snapshot_point: "6h" },
        )}
      />,
    );
    expect(topPlayers()).toEqual(["Newest", "Still At Six"]);
    expect(document.body.textContent).not.toMatch(/Ruled Out|Out Over/);
  });

  it("leaves out reads without a line, without a side, or with fewer than five recent games", () => {
    render(
      <TodayBoard
        slate={slateWith(
          { player: "No Line", line: null },
          { player: "No Side", prediction: 24.5 },
          { player: "Four Games", prediction: 40, l10_hits: 3, l10_n: 4 },
          { player: "Five Games", l10_hits: 3, l10_n: 5 },
        )}
      />,
    );
    expect(topPlayers()).toEqual(["Five Games"]);
  });

  it("gives each player one card, for the strongest read", () => {
    render(
      <TodayBoard
        slate={slateWith(
          { player: "Star", market: "pra", prediction: 33.5, line: 24.5, std_10: 5 },
          { player: "Star", market: "pts", prediction: 34.5, line: 24.5, std_10: 5 },
          { player: "Star", market: "pr", prediction: 32.5, line: 24.5, std_10: 5 },
          { player: "Second", prediction: 27.5 },
          { player: "Star", team: "DEN", prediction: 26.5 },
        )}
      />,
    );
    expect(topPlayers()).toEqual(["Star", "Second", "Star"]);
    expect(screen.getAllByTestId("top-read")[0]?.textContent).toContain("Over 24.5 PTS");
    expect(screen.getAllByTestId("top-read")[2]?.textContent).toContain("+2.0");
  });

  it("shows the side, line, edge, and last ten for that side", () => {
    render(<TodayBoard slate={slateWith({ prediction: 22, line: 27.5, l10_hits: 3, l10_pushes: 1 })} />);
    const lane = card("Drew Lane");
    expect(within(lane).getByText("DEN @ MIN · 8:00 PM")).toBeTruthy();
    expect(within(lane).getByText("Under 27.5 PTS")).toBeTruthy();
    expect(within(lane).getByText("-5.5")).toBeTruthy();
    expect(within(lane).getByText("Edge")).toBeTruthy();
    expect(within(lane).getByText("L10 6/10")).toBeTruthy();
    expect(lane.textContent).not.toContain("%");
  });

  it("hides the last ten when pushes were never recorded", () => {
    render(<TodayBoard slate={slateWith({ prediction: 3, line: 5, l10_pushes: undefined })} />);
    expect(card("Drew Lane").textContent).not.toContain("L10");
  });

  it("opens the exact player and market", () => {
    render(<TodayBoard slate={slateWith({ player: "De'Aaron Fox", market: "fg3m" })} />);
    expect(query(card("De'Aaron Fox"))).toEqual({
      gameId: "syn-den-min",
      market: "fg3m",
      player: "De'Aaron Fox",
    });
  });

  it("says so when no read qualifies", () => {
    render(<TodayBoard slate={slateWith({ line: null })} />);
    expect(topPlayers()).toEqual([]);
    expect(screen.getByText(/No top reads yet/)).toBeTruthy();
  });
});

describe("the link to Picks", () => {
  it("counts only props with a side, from the newest snapshot of each game", () => {
    render(
      <TodayBoard
        slate={slateWith(
          {},
          { player: "Under", prediction: 20 },
          { player: "No Line", line: null },
          { player: "On The Line", prediction: 24.5 },
          { player: "Old", snapshot_point: "6h" },
        )}
      />,
    );
    expect(screen.getByRole("link", { name: "All 2 picks →" }).getAttribute("href")).toBe("/picks/");
  });

  it("separates thousands and drops a zero", () => {
    const many = Array.from({ length: 1432 }, (_, index) => ({ player: `Player ${index}` }));
    const { rerender } = render(<TodayBoard slate={slateWith(...many)} />);
    expect(screen.getByRole("link", { name: "All 1,432 picks →" })).toBeTruthy();
    rerender(<TodayBoard slate={slateWith({ line: null })} />);
    expect(screen.getByRole("link", { name: "All picks →" })).toBeTruthy();
  });
});

describe("game cards", () => {
  it("shows the best read by last name and opens it", () => {
    render(
      <TodayBoard
        slate={slateWith(
          { player: "Drew Lane" },
          { player: "Jaren Jackson Jr.", prediction: 9, line: 6.5, market: "reb", std_10: 2 },
        )}
      />,
    );
    const wolves = screen.getByRole("link", { name: /Nuggets.*Wolves/ });
    expect(within(wolves).getByText("Jackson Over 6.5 REB")).toBeTruthy();
    expect(within(wolves).getByText("+2.5")).toBeTruthy();
    expect(query(wolves)).toEqual({ gameId: "syn-den-min", market: "reb", player: "Jaren Jackson Jr." });
  });

  it("says when a game has no read, and still opens the game", () => {
    render(<TodayBoard slate={syntheticSlate()} />);
    const warriors = screen.getByRole("link", { name: /Warriors.*Suns/ });
    expect(within(warriors).getByText("No read yet")).toBeTruthy();
    expect(query(warriors)).toEqual({ gameId: "syn-gsw-phx" });
  });

  it("shortens the published names that do not fit", () => {
    const slate = syntheticSlate();
    const games = slate.games.map((game) =>
      game.game_id === "syn-den-min"
        ? { ...game, away_name: "Denver Nuggets", home_name: "Minnesota Timberwolves" }
        : game,
    );
    render(<TodayBoard slate={{ ...slate, games }} />);
    expect(screen.getByText("Nuggets")).toBeTruthy();
    expect(screen.getByText("Wolves")).toBeTruthy();
    expect(screen.getByText("Mavs")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/Timberwolves|Mavericks/);
  });
});

describe("Today page", () => {
  it("has a heading, a date, and no snapshot switcher or stale banner", () => {
    const slate = syntheticSlate();
    render(
      <TodayBoard
        slate={{
          ...slate,
          freshness: {
            kind: "stale",
            reason: "The 3h run missed.",
            requested_point: "3h",
            served_point: "6h",
            served_date_et: "2026-11-09",
          },
        }}
      />,
    );
    expect(screen.getByRole("heading", { level: 1, name: "Tonight’s best reads" })).toBeTruthy();
    expect(screen.getByText("TUE · NOV 10 · 6 GAMES · UPDATED 9:42 AM ET")).toBeTruthy();
    expect(screen.getByText(/Times in ET/)).toBeTruthy();
    expect(screen.queryAllByRole("button")).toEqual([]);
    expect(screen.queryByRole("status")).toBeNull();
  });
});
