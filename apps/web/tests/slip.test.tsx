import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SlipBoard, SlipPage } from "../src/components/slip-page";
import { SHARE_FOOTER, SHARE_TITLE } from "../src/lib/share-card";
import { siteMetadata } from "../src/lib/site";
import { SLIP_STORAGE_KEY, SlipProvider, type SlipItem } from "../src/lib/slip";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { siteStyles } from "./styles";

const casey: SlipItem = {
  propId: "casey-north-pts",
  label: "Casey North points",
  player: "Casey North",
  market: "points",
  point: "3h",
  line: 26.5,
  lean: "Over",
  prediction: 31,
  edge: 4.5,
  team: "NYK",
  gameId: "syn-bos-nyk",
  matchup: "BOS @ NYK",
  dateEt: "2026-11-10",
};

/** Saved at 12h. By 3h the line is 7.5 and the read is Under. */
const riley: SlipItem = {
  ...casey,
  propId: "riley-west-reb",
  label: "Riley West rebounds",
  player: "Riley West",
  market: "rebounds",
  point: "12h",
  line: 5.5,
  prediction: 7,
  edge: 1.5,
  team: "BOS",
};

const lastWeek: SlipItem = {
  ...casey,
  propId: "old-game-pts",
  label: "Drew Lane points",
  player: "Drew Lane",
  lean: "Under",
  line: 27.5,
  prediction: 22,
  edge: -5.5,
  team: "MIN",
  gameId: "old-game",
  matchup: "MIN @ LAL",
  dateEt: "2026-11-03",
};

const labelOnly: SlipItem = { propId: "old-1", label: "Jordan Hale threes" };

type BoardView = ComponentProps<typeof SlipBoard>["board"];

const TONIGHT: BoardView = { kind: "ready", value: syntheticSlate() };

function seed(...items: SlipItem[]): void {
  window.localStorage.setItem(SLIP_STORAGE_KEY, JSON.stringify(items));
}

function savedIds(): string[] {
  const items = JSON.parse(window.localStorage.getItem(SLIP_STORAGE_KEY) ?? "[]") as SlipItem[];
  return items.map(({ propId }) => propId);
}

function renderSlip(board: BoardView = TONIGHT): void {
  render(
    <SlipProvider>
      <SlipBoard board={board} />
    </SlipProvider>,
  );
}

function picks(): HTMLElement[] {
  return screen.getAllByTestId("slip-pick");
}

function tags(pick: HTMLElement | undefined): (string | null)[] {
  return [...(pick?.querySelectorAll(".tag") ?? [])].map(({ textContent }) => textContent);
}

function summary(): string | null {
  return screen.getByRole("region", { name: "Slip summary" }).textContent;
}

function shareCard(): HTMLElement {
  return screen.getByRole("region", { name: "Share card preview" });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("an empty slip", () => {
  it("says where to find picks", () => {
    renderSlip();
    expect(screen.getByRole("heading", { level: 1, name: "Bet Slip" })).toBeTruthy();
    expect(screen.getByText("Your saved picks for tonight.")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 2, name: "Nothing saved yet" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Browse Daily Picks" }).getAttribute("href")).toBe("/picks/");
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("region")).toBeNull();
  });
});

describe("a saved pick", () => {
  it("shows the side, the line, and the edge it was saved with", () => {
    seed(casey);
    renderSlip();
    const [pick] = picks();
    expect(pick?.textContent).toBe("NYKCasey NorthOver 26.5 pointsBOS @ NYK · 7:30 PM · Details+4.5 Edge×");
    expect(tags(pick)).toEqual([]);
  });

  it("opens the same player and market", () => {
    seed(casey);
    renderSlip();
    expect(screen.getByRole("link", { name: "Details: Casey North Over 26.5 points" }).getAttribute("href")).toBe(
      "/event/?gameId=syn-bos-nyk&market=pts&player=Casey+North",
    );
  });

  it("keeps its own line and edge, and says what changed since", () => {
    seed(riley);
    renderSlip();
    const [pick] = picks();
    expect(pick?.textContent).toContain("Over 5.5 rebounds");
    expect(pick?.textContent).toContain("+1.5");
    expect(tags(pick)).toEqual(["Line now 7.5", "Read flipped to Under"]);
  });

  it("says when its line was taken down", () => {
    seed({ ...casey, propId: "casey-north-fg3m", market: "threes", line: 2.5, edge: 1 });
    renderSlip();
    expect(tags(picks()[0])).toEqual(["Line removed"]);
  });

  it("says when the read is gone", () => {
    const slate = syntheticSlate();
    const props = slate.props.map((prop) => ({ ...prop, prediction: prop.line ?? prop.prediction }));
    seed(casey);
    renderSlip({ kind: "ready", value: { ...slate, props } });
    expect(tags(picks()[0])).toEqual(["No read now"]);
  });

  it("shows no edge when the visitor went against our read", () => {
    seed({ ...casey, lean: "Under" });
    renderSlip();
    const [pick] = picks();
    expect(pick?.textContent).toContain("Under 26.5 points");
    expect(pick?.textContent).toContain("— Edge");
    expect(pick?.textContent).not.toContain("4.5 Edge");
    expect(tags(pick)).toEqual(["Against our read"]);
    expect(shareCard().textContent).toContain("Under 26.5 points");
    expect(shareCard().textContent).not.toMatch(/Edge|4\.5/);
  });

  it("stops calling a pick against our read once the read comes around", () => {
    seed({ ...riley, lean: "Under" });
    renderSlip();
    expect(tags(picks()[0])).toEqual(["Line now 7.5", "Read flipped to Under"]);
  });

  it("shows the day instead of a tip time when its game is not on the board", () => {
    seed(lastWeek);
    renderSlip();
    const [pick] = picks();
    expect(pick?.textContent).toContain("MIN @ LAL · Tue, Nov 3");
    expect(tags(pick)).toEqual(["Not on tonight's board"]);
    expect(screen.queryByRole("link", { name: /^Details/ })).toBeNull();
  });

  it("keeps the link when only the player left tonight's board", () => {
    seed({ ...casey, propId: "morgan-peak-reb", player: "Morgan Peak", market: "rebounds", gameId: "syn-cle-orl" });
    renderSlip();
    expect(tags(picks()[0])).toEqual(["Not on tonight's board"]);
    expect(screen.getByRole("link", { name: /^Details/ })).toBeTruthy();
  });

  it("still shows a pick from the first version, which saved only a label", () => {
    seed(labelOnly);
    renderSlip();
    const [pick] = picks();
    expect(pick?.textContent).toBe("Jordan Hale threesNot on tonight's board— Edge×");
    expect(pick?.querySelector(".team-badge")).toBeNull();
    expect(within(shareCard()).getByText("Jordan Hale threes")).toBeTruthy();
  });
});

describe("a pick from a version that saved less", () => {
  const { matchup: _matchup, dateEt: _dateEt, ...older } = { ...casey, market: "pts" };

  it("still names the market and opens it", () => {
    seed(older);
    renderSlip();
    expect(picks()[0]?.textContent).toContain("Over 26.5 points7:30 PM · Details");
    expect(screen.getByRole("link", { name: /^Details/ }).getAttribute("href")).toContain("market=pts");
  });

  it("shows the link alone when nothing else is known about the game", () => {
    seed(older);
    renderSlip({ kind: "unreachable" });
    expect(picks()[0]?.textContent).toContain("Over 26.5 pointsDetails");
  });
});

describe("a slip without tonight's board", () => {
  it.each(["loading", "not-posted", "unreachable", "invalid"] as const)("claims no changes when it is %s", (kind) => {
    seed(riley, casey);
    renderSlip({ kind });
    expect(picks()).toHaveLength(2);
    expect(tags(picks()[0])).toEqual([]);
    expect(picks()[0]?.textContent).toContain("Over 5.5 rebounds");
    expect(screen.getAllByRole("link", { name: /^Details/ })).toHaveLength(2);
    expect(summary()).toContain("— lines moved");
  });

  it("waits for the board before it shows a day instead of a tip time", () => {
    seed(casey);
    renderSlip({ kind: "loading" });
    expect(picks()[0]?.textContent).toContain("BOS @ NYK · Details");
    cleanup();
    renderSlip({ kind: "unreachable" });
    expect(picks()[0]?.textContent).toContain("BOS @ NYK · Tue, Nov 10 · Details");
  });

  it("still knows when the visitor went against our read", () => {
    seed({ ...casey, lean: "Under" });
    renderSlip({ kind: "unreachable" });
    expect(tags(picks()[0])).toEqual(["Against our read"]);
  });
});

describe("the summary", () => {
  it("counts the picks, the sides, and the lines that moved", () => {
    seed(casey, riley, lastWeek);
    renderSlip();
    expect(summary()).toBe("3 picks2 / 1 over / under1 line moved");
  });

  it("does not count a line that was taken down as moved", () => {
    seed({ ...casey, propId: "casey-north-fg3m", market: "threes", line: 2.5, edge: 1 });
    renderSlip();
    expect(summary()).toContain("0 lines moved");
  });

  it("speaks of one pick in the singular", () => {
    seed(casey);
    renderSlip();
    expect(summary()).toBe("1 pick1 / 0 over / under0 lines moved");
  });
});

describe("editing the slip", () => {
  it("removes one pick, or all of them", async () => {
    const user = userEvent.setup();
    seed(casey, riley, lastWeek);
    renderSlip();
    await user.click(screen.getByRole("button", { name: "Remove Riley West Over 5.5 rebounds" }));
    expect(savedIds()).toEqual(["casey-north-pts", "old-game-pts"]);
    expect(picks()).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "Clear all" }));
    expect(savedIds()).toEqual([]);
    expect(screen.getByRole("heading", { name: "Nothing saved yet" })).toBeTruthy();
  });

  it("moves a keyboard visitor to the next pick, then to the empty message", async () => {
    const user = userEvent.setup();
    seed(casey, riley, lastWeek);
    renderSlip();
    screen.getByRole("button", { name: /^Remove Riley West/ }).focus();
    await user.keyboard("{Enter}");
    expect(document.activeElement?.getAttribute("aria-label")).toMatch(/^Remove Drew Lane/);
    await user.keyboard("{Enter}");
    expect(document.activeElement?.getAttribute("aria-label")).toMatch(/^Remove Casey North/);
    await user.keyboard("{Enter}");
    expect(document.activeElement?.textContent).toBe("Nothing saved yet");
  });

  it("moves a keyboard visitor to the empty message after Clear all", async () => {
    const user = userEvent.setup();
    seed(casey, riley);
    renderSlip();
    screen.getByRole("button", { name: "Clear all" }).focus();
    await user.keyboard("{Enter}");
    expect(document.activeElement?.textContent).toBe("Nothing saved yet");
  });
});

describe("the share card", () => {
  it("shows the locked picks and the night", () => {
    seed(casey, riley);
    renderSlip();
    expect(shareCard().textContent).toBe(
      `${SHARE_TITLE}NOV 10Casey NorthOver 26.5 points+4.5EdgeRiley WestOver 5.5 rebounds+1.5Edge${SHARE_FOOTER}`,
    );
  });

  it("names both ends when the picks are from different nights", () => {
    seed(casey, lastWeek);
    renderSlip();
    expect(shareCard().textContent).toContain("NOV 3 – NOV 10");
  });

  it("dates an older pick by the board it is on, and leaves the date out when it cannot tell", () => {
    const { dateEt: _dateEt, ...undated } = casey;
    seed(undated);
    renderSlip();
    expect(shareCard().textContent).toContain("NOV 10");
    cleanup();
    renderSlip({ kind: "unreachable" });
    expect(shareCard().textContent).not.toMatch(/NOV|DEC/);
  });

  it("offers only what the browser can do", () => {
    seed(casey);
    renderSlip();
    expect(screen.getByRole("button", { name: "Download PNG" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Copy image" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Share" })).toBeNull();
  });
});

describe("the slip page", () => {
  it("does not call the slip empty before it has read it", () => {
    const html = renderToString(
      <SlipProvider>
        <SlipBoard board={{ kind: "loading" }} />
      </SlipProvider>,
    );
    expect(html).toContain("Loading saved picks…");
    expect(html).not.toContain("Nothing saved yet");
    seed(casey);
    renderSlip();
    expect(screen.queryByText("Loading saved picks…")).toBeNull();
  });

  it("compares the slip with tonight's board once it loads", async () => {
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify(syntheticSlate()), { status: 200 }));
    seed(riley);
    render(
      <SlipProvider>
        <SlipPage />
      </SlipProvider>,
    );
    expect(picks()).toHaveLength(1);
    await waitFor(() => expect(tags(picks()[0])).toEqual(["Line now 7.5", "Read flipped to Under"]));
  });

  it("asks crawlers not to index and keeps the mobile tab bar clear of the page", () => {
    expect(siteMetadata.robots).toEqual({ index: false, follow: false });
    expect(siteStyles()).toContain("env(safe-area-inset-bottom, 0px)");
  });
});
