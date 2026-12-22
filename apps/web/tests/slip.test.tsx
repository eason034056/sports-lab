import { readFileSync } from "node:fs";
import path from "node:path";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SlipBoard } from "../src/components/slip-page";
import { paintShareCard, SHARE_FILE_NAME, SHARE_FOOTER, SHARE_TITLE } from "../src/lib/share-card";
import { SLIP_STORAGE_KEY, SlipProvider, type SlipItem } from "../src/lib/slip";
import { siteMetadata } from "../src/lib/site";

const drew: SlipItem = {
  propId: "drew-pts-3h",
  label: "Drew Lane points",
  player: "Drew Lane",
  market: "points",
  point: "3h",
  line: 27.5,
  lean: "Over",
  prediction: 31.2,
  edge: 3.7,
  team: "MIN",
  gameId: "syn-den-min",
  matchup: "DEN @ MIN",
};

const jamie: SlipItem = {
  propId: "jamie-reb-6h",
  label: "Jamie Shore rebounds",
  player: "Jamie Shore",
  market: "rebounds",
  point: "6h",
  line: 4.5,
  lean: "Under",
  prediction: 3.8,
  edge: -0.7,
  team: "PHX",
  gameId: "syn-gsw-phx",
  matchup: "GSW @ PHX",
};

const blake: SlipItem = {
  propId: "blake-ast-12h",
  label: "Blake Rowan assists",
  player: "Blake Rowan",
  market: "assists",
  point: "12h",
  line: 10.5,
  lean: "Over",
  prediction: 11.4,
  edge: 0.9,
  team: "DEN",
  gameId: "syn-den-min",
  matchup: "DEN @ MIN",
};

function seed(items: readonly SlipItem[]): void {
  window.localStorage.setItem(SLIP_STORAGE_KEY, JSON.stringify(items));
}

function renderSlip(): void {
  render(
    <SlipProvider>
      <SlipBoard />
    </SlipProvider>,
  );
}

function expectSlipIsClean(): void {
  const text = document.body.textContent ?? "";
  expect(text.toLowerCase()).not.toContain("p_over");
  expect(text.toLowerCase()).not.toContain("probability");
  expect(text).not.toMatch(/\bAgent\b/);
  expect(text.toLowerCase()).not.toContain("review with agent");
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("bet slip page", () => {
  it("shows an empty state that links to daily picks", () => {
    renderSlip();
    expect(screen.getByRole("heading", { name: "Bet Slip" })).toBeTruthy();
    expect(screen.getByText("Your saved picks for tonight.")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Nothing saved yet" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Browse Daily Picks" }).getAttribute("href")).toBe("/picks/");
    expect(screen.queryByRole("button", { name: "Clear all" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Download PNG" })).toBeNull();
    expectSlipIsClean();
  });

  it("renders saved fields, edits the list, and keeps the edit in local storage", async () => {
    const user = userEvent.setup();
    seed([drew, jamie, blake]);
    renderSlip();

    expect(screen.getByText("MIN")).toBeTruthy();
    expect(screen.getAllByText("Drew Lane").length).toBeGreaterThan(0);
    expect(screen.getByText("Over · Median line 27.5 · points · 3h")).toBeTruthy();
    expect(screen.getByText("31.2")).toBeTruthy();
    expect(screen.getByText("+3.7")).toBeTruthy();
    expect(screen.getByText("Under · Median line 4.5 · rebounds · 6h")).toBeTruthy();
    expect(screen.getByText("-0.7")).toBeTruthy();
    expect(screen.getByText("Over · Median line 10.5 · assists · 12h")).toBeTruthy();
    expect(screen.getByText("11.4")).toBeTruthy();
    expect(screen.getAllByText("Prediction").length).toBe(3);
    expect(screen.getAllByText("Edge").length).toBe(3);

    const summary = screen.getByLabelText("Slip summary").textContent ?? "";
    expect(summary).toContain("3");
    expect(summary).toContain("1.8");
    expect(summary).toContain("2 / 1");

    const href = screen.getAllByRole("link", { name: "Drew Lane" })[0]?.getAttribute("href") ?? "";
    const params = new URL(href, "https://board.local").searchParams;
    expect(params.get("game")).toBe("syn-den-min");
    expect(params.get("market")).toBe("pts");
    expect(params.get("player")).toBe("Drew Lane");
    expect(params.get("point")).toBe("3h");

    expect(screen.getByText(SHARE_TITLE)).toBeTruthy();
    expect(screen.getByText(/Over 27\.5 points · 3h/)).toBeTruthy();
    expect(screen.getByText(SHARE_FOOTER)).toBeTruthy();
    expectSlipIsClean();

    await user.click(screen.getByRole("button", { name: "Remove Jamie Shore" }));
    expect(screen.queryByText("Jamie Shore")).toBeNull();
    await waitFor(() => {
      const stored = JSON.parse(window.localStorage.getItem(SLIP_STORAGE_KEY) ?? "[]") as SlipItem[];
      expect(stored.map((item) => item.propId)).toEqual(["drew-pts-3h", "blake-ast-12h"]);
    });
    expect(screen.getByLabelText("Slip summary").textContent ?? "").toContain("2 / 0");

    cleanup();
    renderSlip();
    expect(screen.queryByText("Jamie Shore")).toBeNull();
    expect(screen.getAllByText("Blake Rowan").length).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: "Clear all" }));
    expect(screen.getByRole("heading", { name: "Nothing saved yet" })).toBeTruthy();
    await waitFor(() => {
      expect(JSON.parse(window.localStorage.getItem(SLIP_STORAGE_KEY) ?? "null")).toEqual([]);
    });
  });

  it("still shows an older saved label and reads game_id plus snapshot aliases", () => {
    window.localStorage.setItem(
      SLIP_STORAGE_KEY,
      JSON.stringify([
        { propId: "old-1", label: "Casey North points" },
        {
          propId: "alias-1",
          label: "Riley West points",
          player: "Riley West",
          market: "pts",
          snapshot: "1h",
          game_id: "syn-bos-nyk",
          line: 26.5,
          lean: "over",
          prediction: 28,
          edge: 1.5,
          team: "BOS",
        },
      ]),
    );
    renderSlip();
    expect(screen.getAllByText("Casey North points").length).toBeGreaterThan(0);
    expect(screen.getByText("Over · Median line 26.5 · points · 1h")).toBeTruthy();
    const href = screen.getByRole("link", { name: "Riley West" }).getAttribute("href") ?? "";
    const params = new URL(href, "https://board.local").searchParams;
    expect(params.get("game")).toBe("syn-bos-nyk");
    expect(params.get("market")).toBe("pts");
    expect(params.get("point")).toBe("1h");
    expect(screen.getByText("+1.5")).toBeTruthy();
    expect(screen.getByText("28.0")).toBeTruthy();
  });

  it("downloads a png share card and reports a canvas failure", async () => {
    const user = userEvent.setup();
    seed([drew]);
    renderSlip();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);

    await user.click(screen.getByRole("button", { name: "Download PNG" }));
    expect(screen.getByRole("status").textContent).toBe("The share card could not be saved in this browser.");

    const texts: string[] = [];
    const downloads: string[] = [];
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () =>
        ({
          fillStyle: "",
          font: "",
          textAlign: "left",
          textBaseline: "top",
          scale() {
            return undefined;
          },
          fillRect() {
            return undefined;
          },
          fillText(text: string) {
            texts.push(text);
          },
        }) as unknown as CanvasRenderingContext2D,
    );
    vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockReturnValue("data:image/png;base64,abc");
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      downloads.push(this.download);
    });

    await user.click(screen.getByRole("button", { name: "Download PNG" }));
    expect(screen.getByRole("status").textContent).toBe("Share card downloaded.");
    expect(downloads).toEqual([SHARE_FILE_NAME]);
    expect(texts).toContain(SHARE_TITLE);
    expect(texts).toContain(SHARE_FOOTER);
    expect(texts.some((line) => line.includes("Drew Lane"))).toBe(true);
    expect(texts.some((line) => line.includes("+3.7"))).toBe(true);
    expect(texts.some((line) => line.includes("Over 27.5 points · 3h"))).toBe(true);
  });

  it("paints the share card title, date, pick, and footer", () => {
    const texts: string[] = [];
    const context = {
      fillStyle: "",
      font: "",
      textAlign: "left" as CanvasTextAlign,
      textBaseline: "top" as CanvasTextBaseline,
      fillRect() {
        return undefined;
      },
      fillText(text: string) {
        texts.push(text);
      },
    } as unknown as CanvasRenderingContext2D;
    paintShareCard(context, {
      dateLabel: "Sun, Dec 13",
      picks: [{ player: "Drew Lane", detail: "Over 27.5 points · 3h", stat: "+3.7 · 31.2" }],
    });
    expect(texts).toEqual([
      SHARE_TITLE,
      "Sun, Dec 13",
      "Drew Lane",
      "Over 27.5 points · 3h",
      "+3.7 · 31.2",
      SHARE_FOOTER,
    ]);
  });

  it("asks crawlers not to index and keeps the mobile tab bar clear of the page", () => {
    expect(siteMetadata.robots).toEqual({ index: false, follow: false });
    const css = readFileSync(path.join(import.meta.dirname, "../src/app/globals.css"), "utf8");
    expect(css).toContain("env(safe-area-inset-bottom, 0px)");
  });
});
