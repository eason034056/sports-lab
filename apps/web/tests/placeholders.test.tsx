import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { EventPlaceholder } from "../src/components/event-placeholder";
import { MethodPlaceholder } from "../src/components/method-placeholder";
import { SlipPlaceholder } from "../src/components/slip-placeholder";
import { SlipProvider } from "../src/lib/slip";

afterEach(() => {
  cleanup();
});

describe("placeholder routes", () => {
  it("names the game from the query and points at the later pages", () => {
    render(<EventPlaceholder gameId="syn-den-min" />);
    expect(screen.getByRole("heading", { name: "Game" }).textContent).toBeTruthy();
    expect(screen.getByText(/syn-den-min/)).toBeTruthy();
    expect(screen.getByText(/Game log and sportsbook odds/)).toBeTruthy();

    cleanup();
    render(<MethodPlaceholder />);
    expect(screen.getByText(/40/)).toBeTruthy();
    expect(screen.getByText(/stay open/i)).toBeTruthy();

    cleanup();
    render(
      <SlipProvider>
        <SlipPlaceholder />
      </SlipProvider>,
    );
    expect(screen.getByRole("heading", { name: "Bet Slip" })).toBeTruthy();
    expect(screen.getByText(/not on this page yet/i)).toBeTruthy();
  });
});
