import { describe, expect, it } from "vitest";

import { bookMargin, impliedProbability, marketPrice, noVigOver } from "../src/lib/no-vig";

function quote(line: number | null, over_odds: number | null, under_odds: number | null) {
  return { bookmaker: "Book", line, over_odds, under_odds };
}

describe("implied probability", () => {
  it("converts American odds", () => {
    expect(impliedProbability(-110)).toBeCloseTo(110 / 210, 10);
    expect(impliedProbability(150)).toBeCloseTo(0.4, 10);
    expect(impliedProbability(100)).toBe(0.5);
    expect(impliedProbability(-100)).toBe(0.5);
  });

  it("rejects numbers that are not American odds", () => {
    expect(impliedProbability(0)).toBeNull();
    expect(impliedProbability(99)).toBeNull();
    expect(impliedProbability(-50)).toBeNull();
    expect(impliedProbability(null)).toBeNull();
  });
});

describe("no-vig price", () => {
  it("removes the margin so both sides add to one", () => {
    expect(noVigOver(quote(25.5, -110, -110))).toBeCloseTo(0.5, 10);
    const over = noVigOver(quote(25.5, -130, 105)) ?? 0;
    const under = noVigOver(quote(25.5, 105, -130)) ?? 0;
    expect(over).toBeGreaterThan(0.5);
    expect(over).toBeLessThan(130 / 230);
    expect(over + under).toBeCloseTo(1, 10);
  });

  it("needs both sides", () => {
    expect(noVigOver(quote(25.5, -110, null))).toBeNull();
    expect(noVigOver(quote(25.5, null, -110))).toBeNull();
  });
});

describe("book margin", () => {
  it("is how far both prices add up past one", () => {
    expect(bookMargin(quote(25.5, -110, -110))).toBeCloseTo(220 / 210 - 1, 10);
    expect(bookMargin(quote(25.5, 100, 100))).toBeCloseTo(0, 10);
  });

  it("needs both sides", () => {
    expect(bookMargin(quote(25.5, -110, null))).toBeNull();
    expect(bookMargin(quote(25.5, null, -110))).toBeNull();
  });
});

describe("market price", () => {
  it("averages only the books on the median line that price both sides", () => {
    const price = marketPrice(
      [
        quote(25.5, -110, -110),
        quote(25.5, 150, -150),
        quote(26.5, 300, -400),
        quote(24.5, -400, 300),
        quote(25.5, -900, null),
        quote(null, -900, 600),
      ],
      25.5,
    );
    expect(price?.books).toBe(2);
    expect(price?.over).toBeCloseTo((0.5 + 0.4) / 2, 10);
  });

  it("has no price when the median falls between the posted lines", () => {
    expect(marketPrice([quote(25.5, -110, -110), quote(26.5, -110, -110)], 26)).toBeNull();
    expect(marketPrice([], 26)).toBeNull();
  });
});
