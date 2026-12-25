import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";

import { PicksBoard } from "../src/components/picks-board";
import { SiteFrame } from "../src/components/site-frame";
import { NAV_ITEMS } from "../src/lib/domain";
import { DISCLAIMER, siteMetadata } from "../src/lib/site";
import { SlipProvider } from "../src/lib/slip";
import { syntheticGate, syntheticSlate } from "../src/lib/synthetic-fixtures";
import { siteStyles } from "./styles";

afterEach(() => {
  cleanup();
});

describe("site shell", () => {
  it("ships four tabs and a private-site robots policy", () => {
    expect(NAV_ITEMS.map((item) => item.label)).toEqual(["Today", "Picks", "Bet Slip", "Method"]);
    expect(NAV_ITEMS.map((item) => item.label).join(" ")).not.toMatch(/agent/i);
    expect(siteMetadata.robots).toEqual({ index: false, follow: false });
    render(
      <SlipProvider>
        <SiteFrame>
          <p>Board</p>
        </SiteFrame>
      </SlipProvider>,
    );
    const expected: ReadonlyArray<readonly [string, string]> = [
      ["Today", "/"],
      ["Picks", "/picks/"],
      ["Bet Slip", "/slip/"],
      ["Method", "/method/"],
    ];
    for (const [label, href] of expected) {
      const links = screen.getAllByRole("link", { name: label });
      expect(links).toHaveLength(2);
      for (const link of links) {
        expect(link.getAttribute("href")).toBe(href);
      }
    }
    expect(screen.queryByRole("link", { name: /agent/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /ask the agent/i })).toBeNull();
    expect(screen.getByText(DISCLAIMER)).toBeTruthy();
  });

  it("carries the SPORTS LAB brand and links it home", () => {
    render(
      <SlipProvider>
        <SiteFrame>
          <p>Board</p>
        </SiteFrame>
      </SlipProvider>,
    );
    const header = screen.getByRole("banner");
    const brand = within(header).getByRole("link", { name: "SL SPORTS LAB NBA" });
    expect(brand.getAttribute("href")).toBe("/");
    expect(document.body.textContent).not.toMatch(/No-Vig|\bNV\b/);
    expect(siteMetadata.title).toBe("SPORTS LAB · NBA");
  });

  it("updates the yellow slip badge when a pick is added", async () => {
    const user = userEvent.setup();
    render(
      <SlipProvider>
        <SiteFrame>
          <PicksBoard slate={syntheticSlate()} gate={syntheticGate()} />
        </SiteFrame>
      </SlipProvider>,
    );
    expect(screen.getAllByRole("link", { name: "Bet Slip" })).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "Add Drew Lane points to slip" }));
    expect(screen.getAllByRole("link", { name: "Bet Slip 1 saved" })).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "Remove Drew Lane points from slip" }));
    expect(screen.getAllByRole("link", { name: "Bet Slip" })).toHaveLength(2);
  });
});

describe("static shell source", () => {
  it("exports a static site and keeps the design tokens", () => {
    const root = path.join(import.meta.dirname, "..");
    const config = readFileSync(path.join(root, "next.config.ts"), "utf8");
    const css = siteStyles();
    const layout = readFileSync(path.join(root, "src", "app", "layout.tsx"), "utf8");
    expect(config).toContain('output: "export"');
    expect(config).toContain("unoptimized: true");
    expect(layout).toContain("siteMetadata");
    expect(layout).toContain("SiteFrame");
    for (const color of [
      "#3E0F8D",
      "#2F0A6E",
      "#9564DD",
      "#ECE6F7",
      "#E4DA72",
      "#2A0A60",
      "#EEEEEE",
      "#FFFFFF",
      "#1D1530",
      "#625B70",
      "#DEDAE5",
      "#B4436C",
      "#B9B3C4",
    ]) {
      expect(css.toUpperCase()).toContain(color.toUpperCase());
    }
    expect(css).toContain("--header-height: 68px");
    expect(css).toContain("max-width: 1200px");
    expect(css).toContain("Instrument Sans");
    expect(css).toContain("JetBrains Mono");
  });
});
