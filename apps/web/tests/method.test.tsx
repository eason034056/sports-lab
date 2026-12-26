import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MethodGuide } from "../src/components/method-page";
import type { GateReport } from "../src/lib/schema";
import { siteMetadata } from "../src/lib/site";
import { syntheticGate } from "../src/lib/synthetic-fixtures";

/** Points pass at 12h and 6h only, and 3h has no picks yet. */
function pointsGate(): GateReport {
  const gate = syntheticGate();
  return {
    ...gate,
    sample: false,
    as_of: "2026-12-22T02:30:00.000Z",
    cells: gate.cells.map((cell) => {
      const passed = cell.market === "pts" && ["12h", "6h"].includes(cell.snapshot_point);
      const empty = cell.market === "pts" && cell.snapshot_point === "3h";
      return { ...cell, passed, n: empty ? 0 : 1240, hit_rate: empty ? null : passed ? 0.5512 : 0.5136 };
    }),
  };
}

function answer(respond: () => Response | Promise<Response>): void {
  vi.stubGlobal("fetch", async () => respond());
}

function step(name: string): HTMLElement {
  const section = screen.getByRole("heading", { level: 2, name }).closest("section");
  if (!section) {
    throw new Error(`no section for ${name}`);
  }
  return section;
}

function barWidths(section: HTMLElement): string[] {
  return Array.from(section.querySelectorAll<HTMLElement>("[style]"), (bar) => bar.style.width);
}

beforeEach(() => {
  answer(() => Response.json(pointsGate()));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the Method page", () => {
  it("explains the read in four steps", async () => {
    render(<MethodGuide />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("How we read a prop");
    expect(screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent)).toEqual([
      "Remove the vig",
      "Compare our projection with the line",
      "Check the other signals",
      "Test it on past games",
    ]);
    await screen.findByRole("table");
  });

  it("works out the vig in a price of -110 on both sides", () => {
    render(<MethodGuide />);
    const text = step("Remove the vig").textContent;
    expect(text).toContain("Over -11052.38%");
    expect(text).toContain("Under -11052.38%");
    expect(text).toContain("Vig: 104.76% − 100% = 4.76%. Fair price: 50% / 50%.");
    expect(text).toContain("fair = p / (p of Over + p of Under)");
  });

  it("draws every bar at the size of its number", () => {
    render(<MethodGuide />);
    expect(barWidths(step("Remove the vig"))).toEqual(["50%", "2.38%", "50%", "2.38%"]);
    expect(barWidths(step("Compare our projection with the line"))).toEqual(["60%", "38%"]);
    expect(barWidths(step("Check the other signals"))).toEqual(["48%", "48%", "40%", "40%", "45%", "45%"]);
  });

  it("shows a small edge on a steady stat ranking above a bigger edge", () => {
    render(<MethodGuide />);
    const compare = step("Compare our projection with the line");
    expect(compare.textContent).toContain("rank = size of edge / normal swing");
    const examples = within(compare).getAllByRole("listitem");
    expect(examples.map((item) => item.textContent)).toEqual([
      "ReboundsEdge +1.5, normal swing 2.50.60",
      "PointsEdge +3.0, normal swing 8.00.38",
    ]);
  });

  it("says that the line is not an input to the projection", () => {
    render(<MethodGuide />);
    expect(step("Compare our projection with the line").textContent).toContain("The line is not an input.");
  });

  it("lists where each signal turns, and leaves our own projection out of the count", () => {
    render(<MethodGuide />);
    const rows = within(step("Check the other signals")).getAllByRole("listitem");
    expect(rows.map((row) => row.textContent)).toEqual([
      "Market priceThe fair price for our side, from step 1Against ≤ 48%Supports ≥ 52%",
      "Last 10 gamesHow often our side would have hitAgainst ≤ 40%Supports ≥ 60%",
      "Season hit rateThe same count over this seasonAgainst ≤ 45%Supports ≥ 55%",
      "ProjectionThis is our read, so it is not countedOur read",
    ]);
  });

  it("describes the test by season, which is how the model was scored", () => {
    render(<MethodGuide />);
    const text = step("Test it on past games").textContent;
    expect(text).toContain("trained on earlier seasons");
    expect(text).toContain("a season it had never seen");
    expect(text).not.toContain("before that date");
  });

  it("leaves the disclaimer to the footer", () => {
    render(<MethodGuide />);
    expect(document.body.textContent).not.toMatch(/betting advice/i);
  });

  it("publishes noindex, nofollow for every route", () => {
    expect(siteMetadata.robots).toEqual({ index: false, follow: false });
  });
});

describe("the backtest results", () => {
  it("counts the passes and dates them in Eastern time", async () => {
    render(<MethodGuide />);
    expect(screen.getByText("Loading results…")).toBeTruthy();
    expect(await screen.findByRole("heading", { level: 3, name: "2 of 40 passed" })).toBeTruthy();
    expect(screen.getByText("Checked Dec 21, 2026")).toBeTruthy();
    expect(screen.getByText(/With this many checks, a few can pass by luck\./)).toBeTruthy();
  });

  it("shows every stat at every snapshot, with its hit rate, picks, and result", async () => {
    render(<MethodGuide />);
    const table = await screen.findByRole("table");
    expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
      "Stat",
      "12h",
      "6h",
      "3h",
      "1h",
    ]);
    expect(within(table).getAllByRole("rowheader").map((cell) => cell.textContent)).toEqual([
      "PTS",
      "REB",
      "AST",
      "3PM",
      "STL",
      "BLK",
      "PRA",
      "P+R",
      "P+A",
      "R+A",
    ]);
    const cellsOf = (stat: string) =>
      within(within(table).getByRole("row", { name: new RegExp(`^${stat}`) })).getAllByRole("cell");
    expect(cellsOf("PTS").map((cell) => cell.className)).toEqual(["gate-passed", "gate-passed", "", ""]);
    expect(cellsOf("REB").map((cell) => cell.textContent)).toEqual(Array(4).fill("51.4% 1,240 picks, not passed"));
    expect(cellsOf("PTS").map((cell) => cell.textContent)).toEqual([
      "55.1% 1,240 picks, passed",
      "55.1% 1,240 picks, passed",
      "— 0 picks, not passed",
      "51.4% 1,240 picks, not passed",
    ]);
  });

  it.each([
    ["is not posted", () => new Response("denied", { status: 403 })],
    ["cannot be reached", () => Promise.reject(new TypeError("offline"))],
    ["cannot be read", () => new Response("<html>")],
  ])("says so when the report %s, and loads it on another try", async (_case, respond) => {
    const user = userEvent.setup();
    answer(respond);
    render(<MethodGuide />);
    expect(await screen.findByText("The results aren't available right now. Until they are, no pick is marked Unvalidated.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    answer(() => Response.json(pointsGate()));
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("table")).toBeTruthy();
  });
});
