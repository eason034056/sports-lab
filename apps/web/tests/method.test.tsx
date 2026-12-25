import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { MethodGuide } from "../src/components/method-page";
import { siteMetadata } from "../src/lib/site";

afterEach(() => {
  cleanup();
});

describe("method page", () => {
  it("explains markets, snapshots, the edge formula, walk-forward checks, and the disclaimer", () => {
    render(<MethodGuide />);
    expect(screen.getByRole("heading", { name: "How we read a prop" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Ten full-game markets" })).toBeTruthy();
    for (const market of ["points", "rebounds", "assists", "threes", "steals", "blocks", "PRA", "P+R", "P+A", "R+A"]) {
      expect(screen.getByText(market)).toBeTruthy();
    }
    expect(screen.getByRole("heading", { name: "Four tip-relative snapshots" })).toBeTruthy();
    for (const point of ["12h", "6h", "3h", "1h"]) {
      expect(screen.getByText(point)).toBeTruthy();
    }
    expect(screen.getByText(/only information that was already known/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Median line and edge" })).toBeTruthy();
    expect(screen.getByText("edge = prediction - median_line")).toBeTruthy();
    expect(screen.getByText(/median line/)).toBeTruthy();
    expect(screen.getByText(/divided by how much the player’s last ten games vary/)).toBeTruthy();
    expect(screen.getByText(/plain stats/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Walk-forward validation" })).toBeTruthy();
    expect(screen.getByText(/only games played before that date/)).toBeTruthy();
    expect(screen.getByText(/out of sample/)).toBeTruthy();
    expect(screen.getByText(/look-ahead leakage/)).toBeTruthy();
    expect(screen.getByText(/The Unvalidated label never hides a pick or changes its rank/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Disclaimer" })).toBeTruthy();
    expect(screen.getByText(/informational and research purposes only/)).toBeTruthy();
    expect(screen.getByText(/not betting advice/)).toBeTruthy();
    expect(screen.getByText(/delayed or incomplete/)).toBeTruthy();
    expect(screen.getByText(/Verify official sources/)).toBeTruthy();

    const text = document.body.textContent ?? "";
    expect(text.toLowerCase()).not.toContain("p_over");
    expect(text).not.toMatch(/\bAgent\b/);
    expect(text.toLowerCase()).not.toContain("review with agent");
  });

  it("publishes noindex, nofollow for every route", () => {
    expect(siteMetadata.robots).toEqual({ index: false, follow: false });
  });
});