import type { ReactElement } from "react";

import { formatEdge, formatLean } from "../lib/derive";
import { MARKET_LABELS } from "../lib/domain";
import type { LoggedGame } from "../lib/game-log";
import { toRead, type Read } from "../lib/reads";
import type { BookQuote, Game, GateReport, Prop } from "../lib/schema";
import { formatAgreement, readSignals, type Signal, type Verdict } from "../lib/signals";
import { SlipActions } from "./slip-actions";
import { UnvalidatedTag } from "./unvalidated-tag";

const VERDICTS = {
  supports: "Supports",
  against: "Against",
  neutral: "Neutral",
  unknown: "No data",
  "our-read": "Our read",
} as const satisfies Record<Verdict, string>;

export function EventRead({
  prop,
  game,
  dateEt,
  gate,
  books,
  season,
  titleId,
}: {
  prop: Prop;
  game: Game;
  dateEt: string;
  gate: GateReport | null;
  books: readonly BookQuote[];
  season: readonly LoggedGame[];
  titleId: string;
}): ReactElement {
  const read = toRead(prop);
  const signals = read ? readSignals({ side: read.side, prop: { ...prop, line: read.line }, books, season }) : [];
  return (
    <>
      <div className="read-main">
        <h2 id={titleId} className="step-title">
          3 · Our read
        </h2>
        <p className="read-who">{`${prop.player} · ${prop.position}, ${prop.team}`}</p>
        <UnvalidatedTag gate={gate} market={prop.market} point={prop.snapshot_point} />
        <h3>
          <Headline prop={prop} read={read} />
        </h3>
        <p className="read-summary">{read ? agreement(signals) : waitingText(prop)}</p>
        {read ? <Edge read={read} /> : null}
        <div className="read-actions">
          <SlipActions prop={prop} game={game} dateEt={dateEt} />
        </div>
      </div>
      {signals.length > 0 ? (
        <ul className="signals">
          {signals.map((signal) => (
            <SignalRow key={signal.id} signal={signal} />
          ))}
        </ul>
      ) : null}
    </>
  );
}

function Headline({ prop, read }: { prop: Prop; read: Read | null }): ReactElement {
  if (prop.line === null) {
    return <>No line yet</>;
  }
  return (
    <>
      {read ? formatLean(read.side) : "No side at"} {prop.line.toFixed(1)} <span>{MARKET_LABELS[prop.market]}</span>
    </>
  );
}

function agreement(signals: readonly Signal[]): string {
  const text = formatAgreement(signals);
  return text ? `${text}.` : "No other signals to compare yet.";
}

function waitingText(prop: Prop): string {
  const projection = `We project ${prop.prediction.toFixed(1)} ${MARKET_LABELS[prop.market]}`;
  return prop.line === null
    ? `${projection}. A read appears once sportsbooks post a line.`
    : `${projection}, the same as the line.`;
}

/**
 * The projection's distance from the line. The scale measures it in normal
 * game-to-game swings, the way the boards rank it. It is not a probability.
 */
function Edge({ read: { prop, side, line, edge } }: { read: Read }): ReactElement {
  const swing = prop.std_10;
  return (
    <div className="edge">
      <p className="edge-numbers">
        <span>Projection {prop.prediction.toFixed(1)}</span> <b>Edge {formatEdge(edge)}</b>
      </p>
      {swing ? (
        <div data-testid="edge-scale">
          <div className="edge-track" aria-hidden="true">
            <div
              className="edge-fill"
              data-testid="edge-fill"
              style={{
                [side === "over" ? "left" : "right"]: "50%",
                width: `${Math.min(Math.abs(edge) / swing, 1) * 50}%`,
              }}
            />
          </div>
          <p className="edge-marks" aria-hidden="true">
            <span>Under</span>
            <span>Line {line.toFixed(1)}</span>
            <span>Over</span>
          </p>
          <p className="edge-note">Each end is {swing.toFixed(1)} from the line, a normal swing from game to game.</p>
        </div>
      ) : null}
    </div>
  );
}

function SignalRow({ signal }: { signal: Signal }): ReactElement {
  return (
    <li className={`signal signal-${signal.verdict}`}>
      <span className="signal-dot" />
      <div className="signal-what">
        <p className="signal-label">{signal.label}</p>
        <p className="signal-detail">{signal.detail}</p>
      </div>
      <span className="signal-meter">
        {signal.share === null ? null : <span style={{ width: `${signal.share}%` }} />}
      </span>
      <span className="signal-value">{signal.value}</span>
      <span className="signal-verdict">{VERDICTS[signal.verdict]}</span>
    </li>
  );
}
