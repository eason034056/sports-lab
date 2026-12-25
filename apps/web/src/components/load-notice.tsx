import type { ReactElement } from "react";

import type { LoadProblem } from "../lib/load-public";
import { StateCard } from "./state-card";

const COPY = {
  "not-posted": {
    title: "Tonight's board isn't up yet",
    body: "The first reads post about 12 hours before tip-off. Updates follow at 6 hours, 3 hours, and 1 hour.",
    retry: "Check again",
  },
  unreachable: {
    title: "The board didn't load",
    body: "Check your connection, then try again.",
    retry: "Try again",
  },
  invalid: {
    title: "We can't read tonight's board",
    body: "The file we posted has a problem. We need to fix it on our side, so try again later.",
    retry: "Try again",
  },
} as const satisfies Record<LoadProblem, { title: string; body: string; retry: string }>;

export function LoadNotice({ problem, onRetry }: { problem: LoadProblem; onRetry: () => void }): ReactElement {
  const copy = COPY[problem];
  return (
    <StateCard
      title={copy.title}
      body={copy.body}
      action={
        <button type="button" className="pill-cta" onClick={onRetry}>
          {copy.retry}
        </button>
      }
    />
  );
}
