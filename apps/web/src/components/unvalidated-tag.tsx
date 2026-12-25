import type { ReactElement } from "react";

import type { GateReport, MarketId, SnapshotPoint } from "../lib/schema";

/** Marks a pick whose market has not passed the backtest at this snapshot. A missing report marks nothing. */
export function UnvalidatedTag({
  gate,
  market,
  point,
}: {
  gate: GateReport | null;
  market: MarketId;
  point: SnapshotPoint;
}): ReactElement | null {
  const cell = gate?.cells.find((item) => item.market === market && item.snapshot_point === point);
  return cell && !cell.passed ? <span className="tag">Unvalidated</span> : null;
}
