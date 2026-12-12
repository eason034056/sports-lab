import type { ReactElement } from "react";

export function EventPlaceholder({ gameId }: { gameId: string | null }): ReactElement {
  return (
    <section className="placeholder">
      <h1>Game</h1>
      <p>{gameId ? `Game ${gameId} is not on this page yet.` : "Pick a game from Today."}</p>
      <p>Game log and sportsbook odds arrive on a later update.</p>
      <a className="text-link" href="/">
        Back to Today
      </a>
    </section>
  );
}
