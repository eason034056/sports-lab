import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { EventBoard } from "../components/event-board";
import { SlipProvider } from "../lib/slip";
import { syntheticGamePoint, syntheticGamelog, syntheticSlate } from "../lib/synthetic-fixtures";

afterEach(() => {
  cleanup();
});

describe("game log player switch", () => {
  it("drops the previous teammate filter when the player changes", async () => {
    const user = userEvent.setup();
    const slate = syntheticSlate();
    const game = slate.games.find((item) => item.game_id === "syn-bos-nyk");
    if (!game) {
      throw new Error("missing synthetic game");
    }
    render(
      <SlipProvider>
        <EventBoard
          slate={slate}
          game={game}
          point="3h"
          onPoint={() => undefined}
          gamePoint={syntheticGamePoint(game.game_id, "3h")}
          gamelogs={[syntheticGamelog(slate.date_et, "BOS"), syntheticGamelog(slate.date_et, "NYK")]}
          initialMarket="pts"
          initialPlayer="Casey North"
        />
      </SlipProvider>,
    );

    await user.click(screen.getByRole("tab", { name: "Game Log" }));
    await user.click(screen.getByRole("button", { name: "Eden Brooks" }));
    await user.click(screen.getByRole("button", { name: "Played" }));
    expect(screen.getByRole("button", { name: "Eden Brooks", pressed: true })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Played", pressed: true })).toBeTruthy();
    expect(screen.getAllByTestId("log-row").length).toBeGreaterThan(0);
    expect(screen.queryByText("No games match these filters.")).toBeNull();

    const rail = screen.getByRole("complementary", { name: "Players in this game" });
    await user.click(within(rail).getByRole("button", { name: /Riley West/ }));

    expect(screen.queryByRole("button", { name: "Eden Brooks" })).toBeNull();
    expect(screen.getByRole("button", { name: "Any", pressed: true })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Played", pressed: false })).toBeTruthy();
    expect(screen.queryByText("No games match these filters.")).toBeNull();
    expect(screen.getAllByTestId("log-row")).toHaveLength(10);
    expect(screen.getByRole("button", { name: "Parker Ellis" })).toBeTruthy();
  });
});
