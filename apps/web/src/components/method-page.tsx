import type { ReactElement, ReactNode } from "react";

import { formatEdge, rankByStandardizedEdge, roundTenth } from "../lib/derive";
import { bookMargin, impliedProbability, noVigOver } from "../lib/no-vig";
import { formatAmericanOdds } from "../lib/odds";
import { JUDGED_SIGNALS } from "../lib/signals";
import { GateResults } from "./gate-results";

const PRICE = -110;

const STATS = rankByStandardizedEdge([
  { prop_id: "Points", prediction: 27.5, line: 24.5, std_10: 8 },
  { prop_id: "Rebounds", prediction: 9, line: 7.5, std_10: 2.5 },
]);

const SIGNALS = [
  { ...JUDGED_SIGNALS.market, detail: "The fair price for our side, from step 1" },
  { ...JUDGED_SIGNALS.last10, detail: "How often our side would have hit" },
  { ...JUDGED_SIGNALS.season, detail: "The same count over this season" },
];

export function MethodGuide(): ReactElement {
  return (
    <article className="method">
      <header className="method-head">
        <h1>How we read a prop</h1>
        <p>
          We project one number for each player stat, then see which side of the sportsbook line it falls on. These are
          the steps, and how they did on past games.
        </p>
      </header>

      <Step number="01" title="Remove the vig">
        <p>
          Books price both sides so their implied probabilities add up to more than 100%. The extra is their margin.
          Dividing each side by the total gives the fair price, which is one of the signals in step 3.
        </p>
        <VigChart />
        <div className="method-formula">
          <p>
            <span>p = |odds| / (|odds| + 100)</span> <small>{"// odds < 0"}</small>
          </p>
          <p>
            <span>p = 100 / (odds + 100)</span> <small>{"// odds > 0"}</small>
          </p>
          <p>
            <b>fair = p / (p of Over + p of Under)</b>
          </p>
          <p>
            <b>market price = mean of fair, books at our line</b>
          </p>
        </div>
      </Step>

      <Step number="02" title="Compare our projection with the line">
        <p>
          Books post different lines for the same stat, so we use the median. Our projection comes from box scores and
          injury reports. The line is not an input. A projection above the line is an Over, and one below it is an
          Under.
        </p>
        <div className="method-formula">
          <p>
            <b>edge = projection − median line</b>
          </p>
          <p>
            <b>rank = size of edge / normal swing</b>
          </p>
        </div>
        <p>
          A normal swing is how much that stat moved over the player’s last 10 games. Here the smaller edge ranks first,
          because rebounds move less than points:
        </p>
        <ul className="method-rows">
          {STATS.map((stat) => (
            <StatExample key={stat.prop_id} name={stat.prop_id} {...stat} />
          ))}
        </ul>
      </Step>

      <Step number="03" title="Check the other signals">
        <p>
          The Event page puts three signals beside our read and counts how many agree. They help you judge a read. They
          never change it or its rank.
        </p>
        <ul className="method-rows">
          {SIGNALS.map((signal) => (
            <SignalRule key={signal.label} {...signal} />
          ))}
          <li className="method-row">
            <RowText label="Projection" detail="This is our read, so it is not counted" />
            <p className="method-own">Our read</p>
          </li>
        </ul>
      </Step>

      <Step number="04" title="Test it on past games">
        <p>
          We freeze each board at four snapshots: 12, 6, 3, and 1 hour before tip-off. A snapshot uses only what was
          known at that hour, and later news never changes it.
        </p>
        <p>
          The model was trained on earlier seasons and scored on a season it had never seen, against the lines books
          posted at each snapshot. A stat passes at a snapshot when it has at least 500 picks, its hit rate beats 52.4%
          by more than chance, and its projections miss by less than the player’s last-10 average. The 52.4% is the
          break-even rate at a price of -110.
        </p>
        <p>
          Picks from the rest are marked Unvalidated. The Unvalidated label never hides a pick or changes its rank.
        </p>
        <GateResults />
      </Step>
    </article>
  );
}

function Step({ number, title, children }: { number: string; title: string; children: ReactNode }): ReactElement {
  return (
    <section className="method-step">
      <div className="method-title">
        <span>{number}</span>
        <h2>{title}</h2>
      </div>
      {children}
    </section>
  );
}

function percent(share: number | null, digits: number): string {
  return `${((share ?? 0) * 100).toFixed(digits)}%`;
}

function VigChart(): ReactElement {
  const quote = { over_odds: PRICE, under_odds: PRICE };
  const implied = impliedProbability(PRICE);
  const margin = bookMargin(quote) ?? 0;
  const fair = percent(noVigOver(quote), 0);
  return (
    <div className="vig">
      {["Over", "Under"].map((side) => (
        <div key={side} className={`vig-row vig-${side.toLowerCase()}`}>
          <span>{`${side} ${formatAmericanOdds(PRICE)}`}</span>
          <div className="vig-track" aria-hidden="true">
            <div className="vig-fair" style={{ width: fair }} />
            <div className="vig-margin" style={{ width: percent(margin / 2, 2) }} />
          </div>
          <b>{percent(implied, 2)}</b>
        </div>
      ))}
      <p className="vig-note">
        {`Vig: ${percent(1 + margin, 2)} − 100% = ${percent(margin, 2)}. Fair price: ${fair} / ${fair}.`}
      </p>
    </div>
  );
}

function RowText({ label, detail }: { label: string; detail: string }): ReactElement {
  return (
    <div className="method-row-text">
      <p>{label}</p>
      <p>{detail}</p>
    </div>
  );
}

function StatExample({
  name,
  prediction,
  line,
  std_10: swing,
}: {
  name: string;
  prediction: number;
  line: number;
  std_10: number;
}): ReactElement {
  const edge = roundTenth(prediction - line);
  const score = Math.abs(edge) / swing;
  return (
    <li className="method-row">
      <RowText label={name} detail={`Edge ${formatEdge(edge)}, normal swing ${swing.toFixed(1)}`} />
      <div className="method-score">
        <div className="method-meter" aria-hidden="true">
          <div style={{ width: percent(score, 0) }} />
        </div>
        <b>{score.toFixed(2)}</b>
      </div>
    </li>
  );
}

function SignalRule({
  label,
  detail,
  against,
  supports,
}: {
  label: string;
  detail: string;
  against: number;
  supports: number;
}): ReactElement {
  return (
    <li className="method-row">
      <RowText label={label} detail={detail} />
      <div className="method-turns">
        <div className="method-zones" aria-hidden="true">
          <div style={{ width: `${against}%` }} />
          <div style={{ width: `${100 - supports}%` }} />
        </div>
        <p>
          <span>{`Against ≤ ${against}%`}</span>
          <span>{`Supports ≥ ${supports}%`}</span>
        </p>
      </div>
    </li>
  );
}
