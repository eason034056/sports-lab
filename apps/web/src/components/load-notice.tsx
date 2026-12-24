import type { ReactElement } from "react";

import type { LoadProblem } from "../lib/load-public";

const COPY = {
  "not-posted": "Tonight's board is not posted yet. Check back closer to tip-off.",
  unreachable: "We could not reach the board. Check your connection, then reload the page.",
  invalid: "The published board could not be read.",
} as const satisfies Record<LoadProblem, string>;

export function LoadNotice({ problem }: { problem: LoadProblem }): ReactElement {
  return <p className="loading">{COPY[problem]}</p>;
}
