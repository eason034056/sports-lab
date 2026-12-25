import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EventBoard } from "../src/components/event-board";
import { PicksBoard } from "../src/components/picks-board";
import { TodayBoard } from "../src/components/today-board";
import { SlipProvider } from "../src/lib/slip";
import { syntheticGamePoint, syntheticSlate } from "../src/lib/synthetic-fixtures";

function Event({ gameId }: { gameId: string }) {
  const slate = syntheticSlate();
  const game = slate.games.find((item) => item.game_id === gameId);
  if (!game) {
    throw new Error(`no sample game ${gameId}`);
  }
  return (
    <SlipProvider>
      <EventBoard
        slate={slate}
        game={game}
        point="3h"
        onPoint={() => undefined}
        gamePoint={syntheticGamePoint(gameId, "3h")}
        gamelogs={[]}
        initialMarket="pts"
        initialPlayer={null}
      />
    </SlipProvider>
  );
}

function openAt(time: string): void {
  vi.setSystemTime(new Date(time));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const ON_TIME = "2026-11-10T16:45:00-05:00";
const SPURS_BEHIND = "2026-11-10T18:15:00-05:00";
const NEXT_WEEK = "2026-11-17T12:00:00-05:00";

describe("board stamp", () => {
  it("dates each board and says when it was updated", () => {
    openAt(ON_TIME);
    render(<TodayBoard slate={syntheticSlate()} />);
    expect(screen.getByText("TUE · NOV 10 · 6 GAMES · UPDATED 9:42 AM ET")).toBeTruthy();
    cleanup();
    render(
      <SlipProvider>
        <PicksBoard slate={syntheticSlate()} gate={null} />
      </SlipProvider>,
    );
    expect(screen.getByText("TUE · NOV 10 · UPDATED 9:42 AM ET")).toBeTruthy();
    expect(screen.queryByText(/Delayed|Past slate/)).toBeNull();
  });

  it("marks a board with an overdue snapshot as delayed", () => {
    openAt(SPURS_BEHIND);
    render(<TodayBoard slate={syntheticSlate()} />);
    expect(screen.getByText("Delayed")).toBeTruthy();
  });

  it("marks only the event that is behind", () => {
    openAt(SPURS_BEHIND);
    render(<Event gameId="syn-sas-dal" />);
    expect(screen.getByText("Delayed")).toBeTruthy();
    cleanup();
    render(<Event gameId="syn-cle-orl" />);
    expect(screen.queryByText("Delayed")).toBeNull();
  });

  it("calls an old board a past slate, not a delayed one", () => {
    openAt(NEXT_WEEK);
    render(<TodayBoard slate={syntheticSlate()} />);
    expect(screen.getByText("Past slate")).toBeTruthy();
    expect(screen.queryByText("Delayed")).toBeNull();
  });
});
