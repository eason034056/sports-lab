"use client";

import type { ReactElement } from "react";

import { OPEN_MARKET_IDS } from "../lib/board-rules";
import { MARKET_SHORT_LABELS, SNAPSHOT_POINTS } from "../lib/domain";
import { loadGate } from "../lib/load-public";
import type { GateReport } from "../lib/schema";
import { useLoad } from "../lib/use-load";

const CHECKED_ON = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "America/New_York" });

export function GateResults(): ReactElement {
  const { view, retry } = useLoad(loadGate);
  if (view.kind === "loading") {
    return <p className="loading">Loading results…</p>;
  }
  if (view.kind !== "ready") {
    return (
      <div className="gate-missing">
        <p>The results aren&apos;t available right now. Until they are, no pick is marked Unvalidated.</p>
        <button type="button" className="pill-cta" onClick={retry}>
          Try again
        </button>
      </div>
    );
  }
  return <GateTable gate={view.value} />;
}

function GateTable({ gate: { cells, as_of: checkedAt } }: { gate: GateReport }): ReactElement {
  const passes = cells.filter(({ passed }) => passed).length;
  return (
    <div className="gate">
      <div className="gate-head">
        <h3>{`${passes} of ${cells.length} passed`}</h3>
        <p>{`Checked ${CHECKED_ON.format(new Date(checkedAt))}`}</p>
      </div>
      <table>
        <thead>
          <tr>
            <th scope="col">Stat</th>
            {SNAPSHOT_POINTS.map((point) => (
              <th key={point} scope="col">
                {point}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {OPEN_MARKET_IDS.map((market) => (
            <tr key={market}>
              <th scope="row">{MARKET_SHORT_LABELS[market]}</th>
              {SNAPSHOT_POINTS.map((point) => {
                const cell = cells.find((item) => item.market === market && item.snapshot_point === point);
                return cell ? <Result key={point} {...cell} /> : null;
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="gate-key">
        <span className="gate-passed">Passed</span>
        <span>Not passed</span>
        Each box shows the hit rate and the number of picks. With this many checks, a few can pass by luck.
      </p>
      <p className="gate-note">PRA is points, rebounds, and assists together. P+R, P+A, and R+A add two of them.</p>
    </div>
  );
}

function Result({ passed, n, hit_rate: hitRate }: GateReport["cells"][number]): ReactElement {
  return (
    <td className={passed ? "gate-passed" : undefined}>
      <b>{hitRate === null ? "—" : `${(hitRate * 100).toFixed(1)}%`}</b> <span>{n.toLocaleString("en-US")}</span>
      <span className="sr-only">{passed ? " picks, passed" : " picks, not passed"}</span>
    </td>
  );
}
