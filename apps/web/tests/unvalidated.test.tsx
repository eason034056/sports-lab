import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EventRoute } from "../src/components/event-route";
import { PicksPage } from "../src/components/picks-page";
import { TodayPage } from "../src/components/today-page";
import { UnvalidatedTag } from "../src/components/unvalidated-tag";
import type { GateReport } from "../src/lib/schema";
import { SlipProvider } from "../src/lib/slip";
import { syntheticGamePoint, syntheticGate, syntheticSlate } from "../src/lib/synthetic-fixtures";
import { navigationState } from "./nav";

function gateWhere(passed: (cell: GateReport["cells"][number]) => boolean): GateReport {
  const gate = syntheticGate();
  return { ...gate, cells: gate.cells.map((cell) => ({ ...cell, passed: passed(cell) })) };
}

const onlyThreeHourPointsFail = gateWhere((cell) => !(cell.market === "pts" && cell.snapshot_point === "3h"));

function serve(gate: GateReport | null): void {
  const files: Record<string, unknown> = {
    "slate.json": syntheticSlate(),
    "/3h.json": syntheticGamePoint("syn-den-min", "3h"),
    ...(gate ? { "gate.json": gate } : {}),
  };
  vi.stubGlobal("fetch", async (input: string) => {
    const name = Object.keys(files).find((suffix) => input.endsWith(suffix));
    return name === undefined ? new Response("denied", { status: 403 }) : Response.json(files[name]);
  });
}

beforeEach(() => {
  navigationState.search = "gameId=syn-den-min&market=pts&player=Drew+Lane";
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the Unvalidated label", () => {
  it.each([
    ["the market and snapshot failed", onlyThreeHourPointsFail, "pts", "3h", true],
    ["another snapshot failed", onlyThreeHourPointsFail, "pts", "1h", false],
    ["another market failed", onlyThreeHourPointsFail, "reb", "3h", false],
    ["there is no gate file", null, "pts", "3h", false],
  ] as const)("when %s", (_case, gate, market, point, shown) => {
    render(<UnvalidatedTag gate={gate} market={market} point={point} />);
    expect(screen.queryByText("Unvalidated") !== null).toBe(shown);
  });

  it("marks the matching cards on Today, and nothing else", async () => {
    serve(onlyThreeHourPointsFail);
    render(<TodayPage />);
    const cards = await screen.findAllByTestId("top-read");
    expect(cards.map((card) => /Unvalidated/.test(card.textContent ?? ""))).toEqual(
      cards.map((card) => /PTS/.test(card.textContent ?? "")),
    );
    expect(cards.some((card) => /Unvalidated/.test(card.textContent ?? ""))).toBe(true);
    expect(cards.some((card) => !/Unvalidated/.test(card.textContent ?? ""))).toBe(true);
    const game = screen.getByRole("link", { name: /Celtics.*Knicks/ });
    expect(game.textContent).toContain("PTS");
    expect(within(game).getByText("Unvalidated")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Nuggets.*Wolves/ }).textContent).not.toContain("Unvalidated");
  });

  it("marks only the matching picks on Picks", async () => {
    serve(onlyThreeHourPointsFail);
    render(
      <SlipProvider>
        <PicksPage />
      </SlipProvider>,
    );
    const rows = await screen.findAllByTestId("pick-row");
    const marked = rows.filter((row) => /Unvalidated/.test(row.textContent ?? ""));
    expect(marked.length).toBeGreaterThan(1);
    expect(marked.every((row) => / points/.test(row.textContent ?? ""))).toBe(true);
  });

  it("marks the read on the event page", async () => {
    serve(onlyThreeHourPointsFail);
    render(
      <SlipProvider>
        <EventRoute />
      </SlipProvider>,
    );
    expect(within(await screen.findByTestId("event-read")).getByText("Unvalidated")).toBeTruthy();
  });

  it.each([
    ["Today", TodayPage, "top-read"],
    ["Picks", PicksPage, "pick-row"],
    ["Event", EventRoute, "event-read"],
  ] as const)("is absent from %s when the gate file is missing", async (_name, Page, content) => {
    serve(null);
    render(
      <SlipProvider>
        <Page />
      </SlipProvider>,
    );
    expect((await screen.findAllByTestId(content)).length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toContain("Unvalidated");
  });
});
