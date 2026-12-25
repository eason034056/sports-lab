import { readFileSync } from "node:fs";
import path from "node:path";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import * as navigation from "next/navigation";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EventRoute } from "../src/components/event-route";
import { PicksPage } from "../src/components/picks-page";
import { TodayPage } from "../src/components/today-page";
import { SlipProvider } from "../src/lib/slip";

const { navigationState } = navigation as unknown as { navigationState: { search: string } };
const fixtureDir = path.join(import.meta.dirname, "fixtures", "synthetic");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  navigationState.search = "gameId=syn-den-min";
});

function published(name: string): Response {
  return new Response(readFileSync(path.join(fixtureDir, name), "utf8"), { status: 200 });
}

function serve(files: Record<string, () => Response>): void {
  vi.stubGlobal("fetch", async (input: string) => {
    const match = Object.keys(files).find((suffix) => input.endsWith(suffix));
    return match === undefined ? new Response("denied", { status: 403 }) : files[match]?.();
  });
}

const PAGES = [
  ["Today", TodayPage],
  ["Picks", PicksPage],
  ["Event", EventRoute],
] as const;

const PROBLEMS = [
  ["is not posted", () => new Response("denied", { status: 403 }), "Tonight's board isn't up yet"],
  ["cannot be reached", () => new Response("down", { status: 503 }), "The board didn't load"],
  ["cannot be read", () => new Response("{}", { status: 200 }), "We can't read tonight's board"],
] as const;

describe.each(PAGES)("%s page without a board", (_name, Page) => {
  it.each(PROBLEMS)("says the board %s and shows no players", async (_problem, response, title) => {
    serve({ "slate.json": response });
    render(
      <SlipProvider>
        <Page />
      </SlipProvider>,
    );
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/Casey North|Drew Lane|Sample/);
  });

  it("loads the board when the visitor tries again", async () => {
    navigationState.search = "gameId=syn-bos-nyk";
    let posted = false;
    serve({ "slate.json": () => (posted ? published("slate.json") : new Response("denied", { status: 403 })) });
    const user = userEvent.setup();
    render(
      <SlipProvider>
        <Page />
      </SlipProvider>,
    );
    const retry = await screen.findByRole("button", { name: "Check again" });
    posted = true;
    await user.click(retry);
    expect((await screen.findAllByText(/NOV 10/)).length).toBeGreaterThan(0);
    expect(screen.queryByRole("heading", { name: "Tonight's board isn't up yet" })).toBeNull();
  });
});

describe("event page for a game that is not on the board", () => {
  it("sends the visitor back to the games", async () => {
    navigationState.search = "gameId=syn-old-game";
    serve({ "slate.json": () => published("slate.json") });
    render(
      <SlipProvider>
        <EventRoute />
      </SlipProvider>,
    );
    expect(await screen.findByRole("heading", { level: 1, name: "This game isn't on the board" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "See tonight's games" }).getAttribute("href")).toBe("/");
    expect(document.body.textContent).not.toContain("syn-old-game");
  });
});

describe("pages with part of their data", () => {
  it("shows picks without a gate sentence when the gate file is not posted", async () => {
    serve({ "slate.json": () => published("slate.json") });
    render(
      <SlipProvider>
        <PicksPage />
      </SlipProvider>,
    );
    expect(await screen.findByRole("heading", { name: "Daily Picks" })).toBeTruthy();
    expect(screen.queryByText(/gate cell/)).toBeNull();
  });

  it("counts closed gate cells when the gate file is posted", async () => {
    serve({ "slate.json": () => published("slate.json"), "gate.json": () => published("gate.json") });
    render(
      <SlipProvider>
        <PicksPage />
      </SlipProvider>,
    );
    expect(await screen.findByText(/gate cell/)).toBeTruthy();
  });

  it("keeps the event open when the game logs are not posted", async () => {
    navigationState.search = "gameId=syn-bos-nyk&point=6h&player=Casey%20North";
    serve({ "slate.json": () => published("slate.json"), "/6h.json": () => published("game-point.json") });
    const user = userEvent.setup();
    render(
      <SlipProvider>
        <EventRoute />
      </SlipProvider>,
    );
    expect(await screen.findByRole("heading", { name: "Casey North" })).toBeTruthy();
    await user.click(screen.getByRole("tab", { name: "Game Log" }));
    expect(screen.getByText("No game log available for this player yet.")).toBeTruthy();
  });

  it("names a snapshot that is not posted without closing the event", async () => {
    navigationState.search = "gameId=syn-bos-nyk&point=1h";
    serve({ "slate.json": () => published("slate.json") });
    render(
      <SlipProvider>
        <EventRoute />
      </SlipProvider>,
    );
    expect(await screen.findByText("No picks posted for this snapshot yet.")).toBeTruthy();
    expect(screen.getByText("Celtics")).toBeTruthy();
  });
});
