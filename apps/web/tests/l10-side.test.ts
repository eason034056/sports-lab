import { describe, expect, it } from "vitest";

import { lastTenForSide } from "../src/lib/derive";

describe("last ten for the side being read", () => {
  it("counts overs for an over", () => {
    expect(lastTenForSide({ line: 25.5, l10_hits: 7, l10_n: 10, l10_pushes: 0 }, "over")).toEqual({ hits: 7, n: 10 });
  });

  it("counts unders for an under and leaves pushes out", () => {
    expect(lastTenForSide({ line: 25, l10_hits: 3, l10_n: 10, l10_pushes: 2 }, "under")).toEqual({ hits: 5, n: 10 });
  });

  it("reads an older file without pushes when the line cannot push", () => {
    expect(lastTenForSide({ line: 27.5, l10_hits: 3, l10_n: 10 }, "under")).toEqual({ hits: 7, n: 10 });
  });

  it("does not guess the unders when a whole-number line may have pushed", () => {
    expect(lastTenForSide({ line: 27, l10_hits: 3, l10_n: 10 }, "under")).toBeNull();
    expect(lastTenForSide({ line: 27, l10_hits: 3, l10_n: 10 }, "over")).toEqual({ hits: 3, n: 10 });
  });

  it("has no record without a line or without games", () => {
    expect(lastTenForSide({ line: null, l10_hits: 0, l10_n: 10, l10_pushes: 0 }, "under")).toBeNull();
    expect(lastTenForSide({ line: 5.5, l10_hits: 0, l10_n: 0, l10_pushes: 0 }, "over")).toBeNull();
  });
});
