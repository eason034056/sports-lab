import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { PicksBoard } from "../src/components/picks-board";
import { MARKET_LABELS } from "../src/lib/domain";
import { SlipProvider } from "../src/lib/slip";
import { syntheticGate, syntheticSlate } from "../src/lib/synthetic-fixtures";

afterEach(() => {
  cleanup();
});

function renderBoard(): void {
  render(
    <SlipProvider>
      <PicksBoard slate={syntheticSlate()} gate={syntheticGate()} />
    </SlipProvider>,
  );
}

function rowText(): string[] {
  return screen.getAllByTestId("pick-row").map((node) => node.textContent ?? "");
}

describe("Picks board", () => {
  it("ranks every market by absolute edge and keeps closed gates visible", async () => {
    const user = userEvent.setup();
    renderBoard();
    expect(screen.getByRole("heading", { name: "Daily Picks" })).toBeTruthy();
    expect(screen.getByText(/Every market stays on this board/)).toBeTruthy();
    expect(rowText()[0]).toContain("Drew Lane");
    expect(rowText()[0]).toContain("-5.5");
    expect(rowText()[0]).toContain("Under");
    expect(rowText()[0]).toContain("L10 3/10");
    expect(screen.getByRole("button", { name: "3h", pressed: true })).toBeTruthy();

    const markets = screen.getByRole("group", { name: "Market" });
    for (const label of Object.values(MARKET_LABELS)) {
      expect(within(markets).getByRole("button", { name: label })).toBeTruthy();
    }
    expect(document.body.textContent ?? "").not.toMatch(/%|p_over|opponent defense|Def #/i);

    await user.click(within(markets).getByRole("button", { name: "points" }));
    expect(rowText()[0]).toContain("Drew Lane");
    expect(rowText().some((text) => text.includes("points"))).toBe(true);
  });

  it("filters by BDL position, lean, market, and search", async () => {
    const user = userEvent.setup();
    renderBoard();
    const positions = screen.getByRole("group", { name: "Position" });
    await user.click(within(positions).getByRole("button", { name: "F-C" }));
    expect(rowText().every((text) => text.includes("Avery Stone"))).toBe(true);
    expect(screen.queryByText("Drew Lane")).toBeNull();

    await user.click(within(positions).getByRole("button", { name: "All" }));
    await user.click(within(screen.getByRole("group", { name: "Lean" })).getByRole("button", { name: "Under" }));
    expect(rowText()[0]).toContain("Drew Lane");
    expect(rowText().every((text) => text.includes("Under"))).toBe(true);

    await user.click(within(screen.getByRole("group", { name: "Lean" })).getByRole("button", { name: "All" }));
    await user.click(within(screen.getByRole("group", { name: "Market" })).getByRole("button", { name: "threes" }));
    expect(screen.getAllByText("Not yet posted").length).toBeGreaterThan(0);

    await user.click(within(screen.getByRole("group", { name: "Market" })).getByRole("button", { name: "All" }));
    await user.type(screen.getByRole("searchbox", { name: "Search players" }), "shore");
    expect(rowText().every((text) => text.toLowerCase().includes("jamie shore"))).toBe(true);

    await user.clear(screen.getByRole("searchbox", { name: "Search players" }));
    await user.type(screen.getByRole("searchbox", { name: "Search players" }), "zzzz");
    expect(screen.getByText("No picks match these filters.")).toBeTruthy();
  });

  it("changes rank when the snapshot point changes", async () => {
    const user = userEvent.setup();
    renderBoard();
    await user.click(screen.getByRole("button", { name: "12h" }));
    expect(rowText()[0]).toContain("Casey North");
    expect(rowText()[0]).toContain("+5.5");
    await user.click(screen.getByRole("button", { name: "6h" }));
    expect(rowText()[0]).toContain("Avery Stone");
  });
});
