import { render } from "@testing-library/react";
import type { ComponentProps } from "react";
import { vi } from "vitest";

import { EventBoard } from "../src/components/event-board";
import { SiteFrame } from "../src/components/site-frame";
import { latestPoint } from "../src/lib/derive";
import { SlipProvider } from "../src/lib/slip";
import { syntheticGamePoint, syntheticGamelog, syntheticSlate } from "../src/lib/synthetic-fixtures";

type BoardProps = ComponentProps<typeof EventBoard>;

/** One game from the sample board, as the event page shows it once every file has loaded. */
export function renderEvent({
  gameId = "syn-bos-nyk",
  slate = syntheticSlate(),
  ...overrides
}: { gameId?: string } & Partial<Omit<BoardProps, "game">> = {}): void {
  const game = slate.games.find((item) => item.game_id === gameId);
  if (!game) {
    throw new Error(`no sample game ${gameId}`);
  }
  const point = latestPoint(slate.props, gameId);
  render(
    <SlipProvider>
      <SiteFrame>
        <EventBoard
          slate={slate}
          gate={null}
          game={game}
          prices={point ? { kind: "ready", value: syntheticGamePoint(gameId, point, slate) } : { kind: "not-posted" }}
          gamelogs={[
            syntheticGamelog(slate.date_et, game.away_abbr),
            syntheticGamelog(slate.date_et, game.home_abbr),
          ]}
          initialMarket="pts"
          initialPlayer={null}
          from="today"
          {...overrides}
        />
      </SiteFrame>
    </SlipProvider>,
  );
}

/** Answer every media query as an 800px or narrower screen would. */
export function usePhoneScreen(): void {
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}
