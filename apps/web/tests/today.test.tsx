import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TodayBoard } from "../src/components/today-board";
import { TodayPage } from "../src/components/today-page";
import { rankByAbsoluteEdge } from "../src/lib/derive";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";

afterEach(() => {
  cleanup();
});

function topNames(): string[] {
  return screen.getAllByTestId("top-read").map((node) => node.textContent ?? "");
}

describe("Today board", () => {
  it("ranks the top reads by absolute edge and switches snapshot points", async () => {
    const user = userEvent.setup();
    const slate = syntheticSlate();
    const at3h = rankByAbsoluteEdge(slate.props.filter((prop) => prop.snapshot_point === "3h"));
    expect(at3h[0]?.player).toBe("Drew Lane");
    expect(at3h[0]?.line).toBe(27.5);

    render(<TodayBoard slate={slate} />);
    expect(screen.getByRole("heading", { name: "Tonight's best reads" })).toBeTruthy();
    expect(screen.getByText("as of Nov 10, 9:42 AM ET")).toBeTruthy();
    expect(screen.getByText("TUE · NOV 10 · 6 GAMES")).toBeTruthy();
    expect(screen.getByRole("button", { name: "3h", pressed: true })).toBeTruthy();
    expect(topNames()[0]).toContain("Drew Lane");
    expect(topNames()[0]).toContain("-5.5");
    expect(topNames()[0]).toContain("Under");
    expect(topNames()[0]).not.toMatch(/%|p_over|defense/i);

    await user.click(screen.getByRole("button", { name: "12h" }));
    expect(topNames()[0]).toContain("Casey North");
    expect(topNames()[0]).toContain("+5.5");

    await user.click(screen.getByRole("button", { name: "1h" }));
    const banner = screen.getByRole("status");
    expect(banner.textContent).toMatch(/1h run missed/);
    expect(banner.textContent).toMatch(/3h/);
    expect(topNames()[0]).toContain("Drew Lane");
  });

  it("shows a stale-fallback banner from the slate freshness", async () => {
    const user = userEvent.setup();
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
    const banner = screen.getByRole("status");
    expect(screen.getByRole("button", { name: "6h", pressed: true })).toBeTruthy();
    expect(banner.textContent).toMatch(/Stale fallback/);
    expect(banner.textContent).toMatch(/2026-11-09/);
    expect(banner.textContent).toMatch(/Showing 6h/);
    expect(topNames()[0]).toContain("Avery Stone");

    await user.click(screen.getByRole("button", { name: "3h" }));
    expect(topNames()[0]).toContain("Drew Lane");
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("shows not yet posted when a game has no line", () => {
    render(<TodayBoard slate={syntheticSlate()} />);
    const warriors = screen.getByRole("link", { name: /Warriors at Suns/ });
    expect(warriors.textContent).toContain("Not yet posted");
    expect(warriors.getAttribute("href")).toContain("gameId=syn-gsw-phx");
    const wolves = screen.getByRole("link", { name: /Nuggets at Timberwolves/ });
    expect(wolves.getAttribute("href")).toContain("gameId=syn-den-min");
  });

  it("loads the synthetic slate when the public file is missing", async () => {
    viFetch404();
    render(<TodayPage />);
    expect(await screen.findByRole("heading", { name: "Tonight's best reads" })).toBeTruthy();
    expect(screen.getByText(/Sample board/)).toBeTruthy();
  });
});

function viFetch404(): void {
  vi.stubGlobal(
    "fetch",
    async () => new Response("missing", { status: 404 }),
  );
}
