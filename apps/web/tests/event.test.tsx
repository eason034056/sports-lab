import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EventBoard } from "../src/components/event-board";
import { EventRoute } from "../src/components/event-route";
import { SiteFrame } from "../src/components/site-frame";
import { MARKET_LABELS } from "../src/lib/domain";
import { findSlateGame, readEventQuery, renderedSnapshotPoint, staleSnapshotCopy } from "../src/lib/event-query";
import { gamelogSchema, type GamePoint } from "../src/lib/schema";
import { SLIP_STORAGE_KEY, SlipProvider } from "../src/lib/slip";
import { syntheticGamePoint, syntheticGamelog, syntheticSlate } from "../src/lib/synthetic-fixtures";
import { navigationState } from "./nav";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

beforeEach(() => {
  navigationState.search = "gameId=syn-den-min";
  navigationState.pathname = "/event";
});

function renderBoard(overrides: Partial<ComponentProps<typeof EventBoard>> = {}): void {
  const slate = overrides.slate ?? syntheticSlate();
  const game = overrides.game ?? slate.games.find((item) => item.game_id === "syn-bos-nyk");
  if (!game) {
    throw new Error("missing synthetic game");
  }
  const point = overrides.point ?? "3h";
  const gamePoint = overrides.gamePoint === undefined ? syntheticGamePoint(game.game_id, point) : overrides.gamePoint;
  const gamelogs = overrides.gamelogs ?? [
    syntheticGamelog(slate.date_et, game.away_abbr),
    syntheticGamelog(slate.date_et, game.home_abbr),
  ];
  render(
    <SlipProvider>
      <SiteFrame>
        <EventBoard
          slate={slate}
          game={game}
          point={point}
          onPoint={overrides.onPoint ?? (() => undefined)}
          gamePoint={gamePoint}
          gamelogs={gamelogs}
          initialMarket={overrides.initialMarket ?? "pts"}
          initialPlayer={overrides.initialPlayer ?? null}
        />
      </SiteFrame>
    </SlipProvider>,
  );
}

function expectBoardIsClean(): void {
  const text = document.body.textContent ?? "";
  expect(text.toLowerCase()).not.toContain("p_over");
  expect(text.toLowerCase()).not.toContain("opponent defense");
  expect(text.toLowerCase()).not.toContain("opponent rank");
  expect(text).not.toContain("Def #");
  expect(text.toLowerCase()).not.toContain("ask the agent");
  expect(screen.queryByRole("tab", { name: /agent/i })).toBeNull();
  expect(screen.queryByRole("button", { name: /ask the agent/i })).toBeNull();
}

function turnOnSampleData(): void {
  vi.stubEnv("NEXT_PUBLIC_SAMPLE_DATA", "1");
}

function renderRoute(): void {
  render(
    <SlipProvider>
      <EventRoute />
    </SlipProvider>,
  );
}

describe("event query", () => {
  it("reads game, player, market, and snapshot params", () => {
    expect(readEventQuery(new URLSearchParams("gameId=syn-den-min&player=Drew%20Lane&market=reb&point=12h"))).toEqual({
      gameId: "syn-den-min",
      player: "Drew Lane",
      market: "reb",
      point: "12h",
    });
    expect(readEventQuery(new URLSearchParams("game=syn-den-min&market=reb&player=Drew%20Lane&point=3h"))).toEqual({
      gameId: "syn-den-min",
      player: "Drew Lane",
      market: "reb",
      point: "3h",
    });
    expect(readEventQuery(new URLSearchParams("market=nope&point=2h&gameId=%20"))).toEqual({
      gameId: null,
      player: null,
      market: null,
      point: null,
    });
  });

  it("falls back to the first slate game and reports an unknown id", () => {
    const slate = syntheticSlate();
    expect(findSlateGame(slate, null)).toMatchObject({ kind: "found", game: { game_id: "syn-cle-orl" } });
    expect(findSlateGame(slate, "syn-den-min")).toMatchObject({ kind: "found", game: { home_name: "Timberwolves" } });
    expect(findSlateGame(slate, "not-a-game")).toEqual({ kind: "missing", gameId: "not-a-game" });
  });

  it("shows a stale banner only for the snapshot on screen", () => {
    const fresh = syntheticGamePoint("syn-den-min", "3h");
    expect(staleSnapshotCopy("3h", fresh)).toBeNull();
    expect(renderedSnapshotPoint("3h", fresh)).toBe("3h");
    const missed = syntheticGamePoint("syn-den-min", "1h");
    expect(missed.freshness.kind).toBe("stale");
    expect(staleSnapshotCopy("1h", missed)).toMatch(/Showing 3h/);
    expect(staleSnapshotCopy("3h", missed)).toBeNull();
    expect(renderedSnapshotPoint("1h", missed)).toBe("3h");
  });
});

describe("event board", () => {
  it("shows the matchup, the read, and all ten markets", async () => {
    const user = userEvent.setup();
    const onPoint = vi.fn();
    renderBoard({ onPoint });
    expect(screen.getByRole("link", { name: "← All games" }).getAttribute("href")).toBe("/");
    expect(screen.getByText("Celtics")).toBeTruthy();
    expect(screen.getByText("Knicks")).toBeTruthy();
    expect(screen.getByText("TUE · NOV 10")).toBeTruthy();
    expect(screen.getByText("7:30 PM ET")).toBeTruthy();
    expect(screen.getByRole("button", { name: "3h", pressed: true })).toBeTruthy();
    expect(screen.getByText(/Sample data/)).toBeTruthy();
    expect(screen.getByText("as of Nov 10, 9:42 AM ET")).toBeTruthy();

    const markets = screen.getByRole("group", { name: "Market" });
    for (const label of Object.values(MARKET_LABELS)) {
      expect(within(markets).getByRole("button", { name: label })).toBeTruthy();
    }

    const read = screen.getByTestId("event-read").textContent ?? "";
    expect(read).toContain("Casey North");
    expect(read).toContain("NYK · G · points · 3h");
    expect(read).toContain("31.0");
    expect(read).toContain("26.5");
    expect(read).toContain("+4.5");
    expect(read).toContain("Over");
    expect(read).toContain("7/10 · 70%");
    expectBoardIsClean();

    const rail = screen.getByRole("complementary", { name: "Players in this game" });
    const cards = within(rail).getAllByRole("button");
    expect(cards[0]?.textContent).toContain("Casey North");
    expect(cards[0]?.textContent).toContain("NYK");
    expect(cards[0]?.textContent).toContain("+4.5");
    expect(cards[1]?.textContent).toContain("Riley West");

    await user.click(within(markets).getByRole("button", { name: "assists" }));
    expect(screen.getByTestId("event-read").textContent).toContain("assists");
    await user.click(within(rail).getByRole("button", { name: /Riley West/ }));
    expect(screen.getByRole("heading", { name: "Riley West" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "12h" }));
    expect(onPoint).toHaveBeenCalledWith("12h");

    await user.click(screen.getByRole("tab", { name: "Game Log" }));
    expect(screen.getByTestId("event-log")).toBeTruthy();
    expectBoardIsClean();
    await user.click(screen.getByRole("tab", { name: "Odds" }));
    expect(screen.getByText("DraftKings")).toBeTruthy();
    expectBoardIsClean();
    await user.click(screen.getByRole("tab", { name: "Our Read" }));
    expect(screen.getByRole("tab", { name: "Our Read", selected: true })).toBeTruthy();
  });

  it("toggles the bet slip in local storage and the badge", async () => {
    const user = userEvent.setup();
    renderBoard();
    expect(screen.queryByLabelText(/in slip$/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Add Casey North to bet slip" }));
    expect(screen.getAllByLabelText("1 in slip")).toHaveLength(2);
    await waitFor(() => {
      expect(window.localStorage.getItem(SLIP_STORAGE_KEY)).toContain("casey-north-pts-3h");
    });
    await user.click(screen.getByRole("button", { name: "Remove Casey North from bet slip" }));
    expect(screen.queryByLabelText(/in slip$/)).toBeNull();
    await waitFor(() => {
      expect(JSON.parse(window.localStorage.getItem(SLIP_STORAGE_KEY) ?? "[]")).toEqual([]);
    });
  });

  it("disables an unposted line, clears it from the slip, and keeps the chart neutral", async () => {
    const user = userEvent.setup();
    const point = syntheticGamePoint("syn-bos-nyk", "3h");
    const prop = point.props.find((item) => item.player === "Casey North" && item.market === "fg3m");
    if (!prop) {
      throw new Error("missing unposted prop");
    }
    window.localStorage.setItem(SLIP_STORAGE_KEY, JSON.stringify([{ propId: prop.prop_id, label: "Casey North threes" }]));
    renderBoard({ initialMarket: "fg3m", initialPlayer: "Casey North" });
    const blocked = screen.getByRole("button", { name: "Casey North line is not posted" }) as HTMLButtonElement;
    expect(blocked.disabled).toBe(true);
    expect(screen.getByTestId("event-read").textContent).toContain("Not yet posted");
    await waitFor(() => {
      expect(JSON.parse(window.localStorage.getItem(SLIP_STORAGE_KEY) ?? "null")).toEqual([]);
    });

    await user.click(screen.getByRole("tab", { name: "Game Log" }));
    expect(screen.queryByTestId("log-line")).toBeNull();
    expect(screen.getAllByTestId("log-bar").every((bar) => bar.className.includes("log-bar-neutral"))).toBe(true);
    expect(screen.getByTestId("log-summary").textContent).toContain("Not yet posted");

    await user.click(screen.getByRole("tab", { name: "Odds" }));
    expect(screen.getByText("No sportsbook odds posted for this line yet.")).toBeTruthy();
    expect(screen.queryByText("DraftKings")).toBeNull();
    expectBoardIsClean();
  });

  it("filters the game log and selects a game from the chart or the table", async () => {
    const user = userEvent.setup();
    renderBoard();
    await user.click(screen.getByRole("tab", { name: "Game Log" }));
    expect(screen.getAllByTestId("log-row")).toHaveLength(10);
    expect(screen.getByTestId("log-summary").textContent).toContain("vs line");
    expect(screen.getByTestId("log-line")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Last 5" }));
    expect(screen.getAllByTestId("log-row")).toHaveLength(5);
    await user.click(screen.getByRole("button", { name: "Last 20" }));
    expect(screen.getAllByTestId("log-row")).toHaveLength(20);
    await user.click(screen.getByRole("button", { name: "Season" }));
    const seasonCount = screen.getAllByTestId("log-row").length;
    expect(seasonCount).toBeGreaterThanOrEqual(22);
    expect(seasonCount).toBeLessThanOrEqual(25);

    await user.click(screen.getByRole("button", { name: "H2H" }));
    let rows = screen.getAllByTestId("log-row");
    expect(rows.length).toBeGreaterThanOrEqual(2);
    expect(rows.every((row) => (row.textContent ?? "").includes("BOS"))).toBe(true);
    const venue = screen.getByRole("group", { name: "Venue" });
    await user.click(within(venue).getByRole("button", { name: "Home" }));
    rows = screen.getAllByTestId("log-row");
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.every((row) => (row.textContent ?? "").includes("vs BOS"))).toBe(true);
    await user.click(within(venue).getByRole("button", { name: "Away" }));
    rows = screen.getAllByTestId("log-row");
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.every((row) => (row.textContent ?? "").includes("@ BOS"))).toBe(true);

    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.getAllByTestId("log-row")).toHaveLength(10);
    expect(screen.getByRole("button", { name: "Last 10", pressed: true })).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Season" }));
    await user.click(screen.getByRole("button", { name: "Eden Brooks" }));
    await user.click(screen.getByRole("button", { name: "Did not play" }));
    const outCount = screen.getAllByTestId("log-row").length;
    await user.click(screen.getByRole("button", { name: "Played" }));
    const playedCount = screen.getAllByTestId("log-row").length;
    expect(outCount).toBeGreaterThan(0);
    expect(playedCount).toBeGreaterThan(0);
    expect(playedCount).not.toBe(outCount);
    expect(playedCount + outCount).toBe(seasonCount);

    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    await user.click(screen.getAllByTestId("log-bar")[0]!);
    const detail = screen.getByTestId("log-detail").textContent ?? "";
    expect(detail).toMatch(/vs |@ /);
    expect(detail).toContain("Min ");
    expect(detail).toContain("DNP teammates");
    const firstRow = screen.getAllByTestId("log-row")[0];
    const matchup = firstRow?.textContent?.match(/vs [A-Z]+|@ [A-Z]+/)?.[0] ?? "";
    await user.click(firstRow!);
    expect(screen.getByTestId("log-detail").textContent).toContain(matchup);
  });

  it("separates a missing log from a filter that matches nothing", async () => {
    const user = userEvent.setup();
    const empty = gamelogSchema.parse({
      sample: true,
      through: "2026-11-10",
      team: "NYK",
      players: [{ player: "Casey North", position: "G", games: [] }],
    });
    renderBoard({ gamelogs: [empty] });
    await user.click(screen.getByRole("tab", { name: "Game Log" }));
    expect(screen.getByText("No game log available for this player yet.")).toBeTruthy();
    expect(screen.queryByText("No games match these filters.")).toBeNull();

    cleanup();
    const awayOnly = gamelogSchema.parse({
      sample: true,
      through: "2026-11-10",
      team: "NYK",
      players: [
        {
          player: "Casey North",
          position: "G",
          games: [
            {
              date_et: "2026-11-08",
              opponent: "BOS",
              home: false,
              minutes: 32,
              stats: { pts: 20, reb: 4, ast: 6, fg3m: 2, stl: 1, blk: 0, pr: 24, pa: 26, ra: 10, pra: 30 },
            },
          ],
        },
      ],
    });
    renderBoard({ gamelogs: [awayOnly] });
    await user.click(screen.getByRole("tab", { name: "Game Log" }));
    await user.click(within(screen.getByRole("group", { name: "Venue" })).getByRole("button", { name: "Home" }));
    expect(screen.getByText("No games match these filters.")).toBeTruthy();
    expect(screen.queryByText("No game log available for this player yet.")).toBeNull();
    await user.click(within(screen.getByRole("group", { name: "Venue" })).getByRole("button", { name: "Away" }));
    expect(screen.getByTestId("log-row").textContent).toContain("@ BOS");
  });

  it("lists sportsbook prices without a probability column", async () => {
    const user = userEvent.setup();
    renderBoard();
    await user.click(screen.getByRole("tab", { name: "Odds" }));
    expect(screen.getByText("Median line 26.5")).toBeTruthy();
    for (const book of ["DraftKings", "FanDuel", "BetMGM", "Caesars", "ESPN BET"]) {
      expect(screen.getByText(book)).toBeTruthy();
    }
    expect(screen.getByText("+100")).toBeTruthy();
    expect(screen.getAllByText("-110").length).toBeGreaterThan(0);
    expect(screen.queryByRole("columnheader", { name: /prob|fair|implied/i })).toBeNull();
    expectBoardIsClean();
  });

  it("drops the stale banner when the rendered snapshot changes", () => {
    const slate = syntheticSlate();
    const game = slate.games.find((item) => item.game_id === "syn-bos-nyk");
    if (!game) {
      throw new Error("missing game");
    }
    const base = syntheticGamePoint(game.game_id, "6h");
    const stale: GamePoint = {
      ...base,
      snapshot_point: "6h",
      freshness: {
        kind: "stale",
        reason: "The 6h run missed.",
        requested_point: "6h",
        served_point: "12h",
        served_date_et: "2026-11-09",
      },
      props: base.props.map((prop) =>
        prop.player === "Casey North" && prop.market === "pts" ? { ...prop, prediction: 99, line: 26.5 } : prop,
      ),
    };
    const logs = [syntheticGamelog(slate.date_et, "BOS"), syntheticGamelog(slate.date_et, "NYK")];
    const { rerender } = render(
      <SlipProvider>
        <EventBoard
          slate={slate}
          game={game}
          point="6h"
          onPoint={() => undefined}
          gamePoint={stale}
          gamelogs={logs}
          initialMarket="pts"
          initialPlayer={null}
        />
      </SlipProvider>,
    );
    expect(screen.getByRole("status").textContent).toMatch(/Showing 12h/);
    expect(screen.getByRole("button", { name: "6h", pressed: true })).toBeTruthy();
    expect(screen.getByTestId("event-read").textContent).toContain("99.0");
    expect(screen.getByTestId("event-read").textContent).toContain("12h");

    rerender(
      <SlipProvider>
        <EventBoard
          slate={slate}
          game={game}
          point="3h"
          onPoint={() => undefined}
          gamePoint={syntheticGamePoint(game.game_id, "3h")}
          gamelogs={logs}
          initialMarket="pts"
          initialPlayer="Casey North"
        />
      </SlipProvider>,
    );
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByText("99.0")).toBeNull();
    expect(screen.getByTestId("event-read").textContent).toContain("31.0");
    expect(document.body.textContent ?? "").not.toContain("Showing 12h");
  });

  it("does not render a snapshot whose point does not match the selector", () => {
    renderBoard({ point: "6h", gamePoint: syntheticGamePoint("syn-bos-nyk", "3h") });
    expect(screen.getByText(/Loading snapshot/)).toBeTruthy();
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByTestId("event-read")).toBeNull();
    expect(screen.queryByText("31.0")).toBeNull();
  });
});

describe("event route", () => {
  it("loads the sample event when the sample flag is on", async () => {
    turnOnSampleData();
    renderRoute();
    expect(await screen.findByRole("heading", { name: "Drew Lane" })).toBeTruthy();
    expect(screen.getByText(/Sample data/)).toBeTruthy();
    expect(screen.getByText("as of Nov 10, 9:42 AM ET")).toBeTruthy();
    expect(screen.getByText("Nuggets")).toBeTruthy();
    expect(screen.getByText("Timberwolves")).toBeTruthy();
    expect(screen.getByTestId("event-read").textContent).toContain("-5.5");
    expectBoardIsClean();
  });

  it("uses the player, market, and snapshot query params", async () => {
    turnOnSampleData();
    navigationState.search = "gameId=syn-den-min&player=Drew%20Lane&market=reb&point=12h";
    renderRoute();
    expect(await screen.findByRole("heading", { name: "Drew Lane" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "12h", pressed: true })).toBeTruthy();
    expect(screen.getByTestId("event-read").textContent).toContain("MIN · G · rebounds · 12h");
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("explains a missed run only while that fallback is on screen", async () => {
    const user = userEvent.setup();
    turnOnSampleData();
    navigationState.search = "gameId=syn-den-min&point=1h";
    renderRoute();
    expect(await screen.findByRole("status")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toMatch(/Showing 3h/);
    expect(screen.getByRole("button", { name: "1h", pressed: true })).toBeTruthy();
    expect(screen.getByTestId("event-read").textContent).toContain("MIN · G · points · 3h");
    expect(screen.getByTestId("event-read").textContent).toContain("-5.5");

    await user.click(screen.getByRole("button", { name: "6h" }));
    await waitFor(() => {
      expect(screen.queryByRole("status")).toBeNull();
      expect(screen.getByRole("button", { name: "6h", pressed: true })).toBeTruthy();
      expect(screen.getByTestId("event-read").textContent ?? "").not.toContain("-5.5");
    });
  });

  it("shows a notice for an unknown game and opens the first game when the id is missing", async () => {
    turnOnSampleData();
    navigationState.search = "gameId=not-a-game";
    renderRoute();
    expect(await screen.findByRole("heading", { name: "Game not on the slate" })).toBeTruthy();
    expect(screen.getByText(/No game matches not-a-game/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "← All games" }).getAttribute("href")).toBe("/");
    expect(screen.queryByText("Timberwolves")).toBeNull();
    expect(screen.queryByText("Cavaliers")).toBeNull();

    cleanup();
    navigationState.search = "";
    renderRoute();
    expect(await screen.findByText("Cavaliers")).toBeTruthy();
    expect(screen.getByText("Magic")).toBeTruthy();
  });
});
