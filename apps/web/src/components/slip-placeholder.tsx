"use client";

import type { ReactElement } from "react";

import { useSlip } from "../lib/slip";

export function SlipPlaceholder(): ReactElement {
  const slip = useSlip();
  const noun = slip.count === 1 ? "pick" : "picks";
  return (
    <section className="placeholder">
      <h1>Bet Slip</h1>
      <p>The saved bet slip is not on this page yet.</p>
      <p>
        This visit has {slip.count} {noun} in the yellow badge.
      </p>
    </section>
  );
}
