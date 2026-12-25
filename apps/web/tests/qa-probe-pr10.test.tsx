import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { PicksBoard } from "../src/components/picks-board";
import { TodayBoard } from "../src/components/today-board";
import {
  formatEdge,
  formatSlateKicker,
  lineState,
  rankByAbsoluteEdge,
  roundTenth,
} from "../src/lib/derive";
import { gamelogSchema, slateSchema } from "../src/lib/schema";
import { SlipProvider } from "../src/lib/slip";
import { syntheticGamelog, syntheticGate, syntheticSlate } from "../src/lib/synthetic-fixtures";

afterEach(() => {
  cleanup();
});

describe("PR 10 defect probes", () => {
  it("rounds a 0.05 under to -0.1 instead of calling it a push", () => {
    expect(roundTenth(0.05)).toBe(0.1);
    expect(roundTenth(-0.05)).toBe(-0.1);
    expect(roundTenth(0.25)).toBe(0.3);
    expect(roundTenth(-0.25)).toBe(-0.3);
    expect(lineState({ prediction: 1.45, line: 1.5 })).toMatchObject({
      kind: "posted",
      edge: -0.1,
      lean: "under",
    });
    expect(lineState({ prediction: 1.5, line: 1.45 })).toMatchObject({
      kind: "posted",
      edge: 0.1,
      lean: "over",
    });
    expect(formatEdge(-0.25)).toBe("-0.3");
    expect(formatEdge(0.25)).toBe("+0.3");
  });

  it("ranks a quarter-point under with its quarter-point over", () => {
    const rows = [
      { prop_id: "a", prediction: 6.5, line: 6.75 },
      { prop_id: "b", prediction: 7, line: 6.75 },
    ];
    expect(rankByAbsoluteEdge(rows).map((row) => row.prop_id)).toEqual(["a", "b"]);
  });

  it("rejects date_et values that are not real calendar dates", () => {
    const leapDay = { ...syntheticSlate(), date_et: "2024-02-29" };
    expect(slateSchema.safeParse(leapDay).success).toBe(true);
    const impossible = ["2026-13-01", "2026-00-10", "2026-11-31", "2026-02-31", "2025-02-29", "2026-04-31"];
    const accepted = impossible.filter((date) => slateSchema.safeParse({ ...syntheticSlate(), date_et: date }).success);
    expect(accepted).toEqual([]);
  });

  it("does not throw when formatting an impossible month", () => {
    expect(slateSchema.safeParse({ ...syntheticSlate(), date_et: "2026-13-01" }).success).toBe(false);
    expect(() => formatSlateKicker("2026-13-01", 6)).not.toThrow();
  });

  it("does not roll an impossible slate date into the next month", () => {
    render(<TodayBoard slate={{ ...syntheticSlate(), date_et: "2026-11-31" }} />);
    const kicker = document.querySelector(".kicker")?.textContent ?? "";
    expect(kicker).not.toMatch(/DEC/);
  });

  it("rejects infinite gamelog minutes", () => {
    const log = syntheticGamelog("2026-11-09", "NYK");
    const player = log.players[0];
    const game = player?.games[0];
    if (!player || !game) {
      throw new Error("expected a synthetic gamelog row");
    }
    const parsed = gamelogSchema.safeParse({
      ...log,
      players: [{ ...player, games: [{ ...game, minutes: Number.POSITIVE_INFINITY }] }],
    });
    expect(parsed.success).toBe(false);
  });

  it("ranks the newest snapshot even when freshness names an older one, and never claims otherwise", () => {
    render(
      <TodayBoard
        slate={{
          ...syntheticSlate(),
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
    const top = screen.getAllByTestId("top-read").map((card) => card.textContent);
    expect(top.some((card) => card?.includes("Drew Lane"))).toBe(true);
    expect(document.body.textContent).not.toMatch(/showing 6h/i);
  });

  it("does not blame filters when the selected snapshot has no props", () => {
    const slate = syntheticSlate();
    const onlyOneHour = {
      ...slate,
      props: slate.props
        .filter((prop) => prop.snapshot_point === "3h")
        .map((prop) => ({ ...prop, snapshot_point: "1h" as const })),
    };
    render(
      <SlipProvider>
        <PicksBoard slate={onlyOneHour} gate={syntheticGate()} />
      </SlipProvider>,
    );
    expect(screen.queryByText("No picks match these filters.")).toBeNull();
    expect(screen.getByText("No picks posted for this snapshot yet.")).toBeTruthy();
  });

  it("round-trips a schema-valid game id that contains an ampersand", () => {
    const slate = syntheticSlate();
    const gameId = "bos&nyk";
    const next = {
      ...slate,
      games: slate.games.map((game) => (game.game_id === "syn-bos-nyk" ? { ...game, game_id: gameId } : game)),
      props: slate.props.map((prop) => (prop.game_id === "syn-bos-nyk" ? { ...prop, game_id: gameId } : prop)),
    };
    expect(slateSchema.safeParse(next).success).toBe(true);
    render(<TodayBoard slate={next} />);
    const href = screen.getByRole("link", { name: /Celtics.*Knicks/ }).getAttribute("href");
    expect(new URL(href ?? "", "https://board.local").searchParams.get("gameId")).toBe(gameId);
  });
});
