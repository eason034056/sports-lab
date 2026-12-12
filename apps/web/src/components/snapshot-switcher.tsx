"use client";

import type { ReactElement } from "react";

import { SNAPSHOT_POINTS } from "../lib/domain";
import type { SnapshotPoint } from "../lib/schema";

export function SnapshotSwitcher({
  value,
  onChange,
}: {
  value: SnapshotPoint;
  onChange: (point: SnapshotPoint) => void;
}): ReactElement {
  return (
    <div className="switcher" role="group" aria-label="Snapshot point">
      {SNAPSHOT_POINTS.map((point) => (
        <button
          key={point}
          type="button"
          aria-pressed={value === point}
          onClick={() => {
            onChange(point);
          }}
        >
          {point}
        </button>
      ))}
    </div>
  );
}
