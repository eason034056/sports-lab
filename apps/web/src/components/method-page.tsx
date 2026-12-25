import type { ReactElement, ReactNode } from "react";

import { OPEN_MARKET_IDS } from "../lib/board-rules";
import { MARKET_LABELS, SNAPSHOT_POINTS } from "../lib/domain";

const MARKETS = OPEN_MARKET_IDS.map((id) => MARKET_LABELS[id]);

export function MethodGuide(): ReactElement {
  return (
    <article className="method">
      <header className="method-intro">
        <h1>How we read a prop</h1>
        <p>
          A prop is one player stat for a full game. We place a single predicted number next to the median
          sportsbook line, then rank the gap between those two stats.
        </p>
      </header>
      <ol className="method-steps">
        <Step index="01" title="Ten full-game markets">
          <p>Every board reads the same ten full-game over and under markets. A closed check never hides one.</p>
          <ul className="method-markets">
            {MARKETS.map((market) => (
              <li key={market}>{market}</li>
            ))}
          </ul>
        </Step>
        <Step index="02" title="Four tip-relative snapshots">
          <p>
            Each snapshot freezes the lines and the lineup and injury notes at a set hour before tip-off. The 12h,
            6h, 3h, and 1h snapshots use only information that was already known at that hour. Later news does not
            move an earlier snapshot.
          </p>
          <ul className="method-markets method-snapshots">
            {SNAPSHOT_POINTS.map((point) => (
              <li key={point}>{point}</li>
            ))}
          </ul>
        </Step>
        <Step index="03" title="Median line and edge">
          <p>
            Lines for the same prop are combined across sportsbooks into one median line. The model then returns one
            predicted stat for that player and market. Both numbers are plain stats.
          </p>
          <p className="method-formula">edge = prediction - median_line</p>
          <p>
            Over means the edge is above zero. Under means the edge is below zero. Picks are ranked by the size of the
            edge divided by how much the player’s last ten games vary, so a 2-point edge on a steady stat ranks above
            the same edge on a streaky one.
          </p>
        </Step>
        <Step index="04" title="Walk-forward validation">
          <p>
            Walk-forward validation stays in calendar order. For each slate date, training uses only games played
            before that date. The model is then scored out of sample against the historical lines for that slate. A
            later game never teaches the model about an earlier night, which keeps look-ahead leakage out of the
            score.
          </p>
          <p>
            A market passes at a snapshot after at least 500 scored picks, when its hit rate beats the break-even rate
            by more than chance and its predictions miss by less than the player’s last-ten average. Picks from the
            rest are marked Unvalidated. The Unvalidated label never hides a pick or changes its rank.
          </p>
        </Step>
      </ol>
      <section className="method-disclaimer">
        <h2>Disclaimer</h2>
        <p>
          For informational and research purposes only. This is not betting advice. Odds and lineup data may be
          delayed or incomplete. Verify official sources.
        </p>
      </section>
    </article>
  );
}

function Step({ index, title, children }: { index: string; title: string; children: ReactNode }): ReactElement {
  return (
    <li className="method-step">
      <p className="method-index">{index}</p>
      <h2>{title}</h2>
      {children}
    </li>
  );
}
