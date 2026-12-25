import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { gamelogSchema } from "../src/lib/schema";
import { renderEvent } from "./render-event";

afterEach(cleanup);

describe("event game log", () => {
  it("filters the game log and selects a game from the chart or the table", async () => {
    const user = userEvent.setup();
    renderEvent();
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
    renderEvent({ gamelogs: [empty] });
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
    renderEvent({ gamelogs: [awayOnly] });
    await user.click(within(screen.getByRole("group", { name: "Venue" })).getByRole("button", { name: "Home" }));
    expect(screen.getByText("No games match these filters.")).toBeTruthy();
    expect(screen.queryByText("No game log available for this player yet.")).toBeNull();
    await user.click(within(screen.getByRole("group", { name: "Venue" })).getByRole("button", { name: "Away" }));
    expect(screen.getByTestId("log-row").textContent).toContain("@ BOS");
  });

  it("draws neutral bars and no line for a prop without one", () => {
    renderEvent({ initialMarket: "fg3m", initialPlayer: "Casey North" });
    expect(screen.queryByTestId("log-line")).toBeNull();
    expect(screen.getAllByTestId("log-bar").every((bar) => bar.className.includes("log-bar-neutral"))).toBe(true);
    expect(screen.getByTestId("log-summary").textContent).toContain("Not yet posted");
  });

  it("drops the previous teammate filter when the player changes", async () => {
    const user = userEvent.setup();
    renderEvent({ initialPlayer: "Casey North" });
    await user.click(screen.getByRole("button", { name: "Eden Brooks" }));
    await user.click(screen.getByRole("button", { name: "Played" }));
    expect(screen.getByRole("button", { name: "Eden Brooks", pressed: true })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Played", pressed: true })).toBeTruthy();
    expect(screen.getAllByTestId("log-row").length).toBeGreaterThan(0);
    expect(screen.queryByText("No games match these filters.")).toBeNull();

    await user.click(screen.getByRole("button", { name: /^Riley West/ }));

    expect(screen.queryByRole("button", { name: "Eden Brooks" })).toBeNull();
    expect(screen.getByRole("button", { name: "Any", pressed: true })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Played", pressed: false })).toBeTruthy();
    expect(screen.queryByText("No games match these filters.")).toBeNull();
    expect(screen.getAllByTestId("log-row")).toHaveLength(10);
    expect(screen.getByRole("button", { name: "Parker Ellis" })).toBeTruthy();
  });
});
