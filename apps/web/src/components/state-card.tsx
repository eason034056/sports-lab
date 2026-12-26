import type { ReactElement, ReactNode } from "react";

/** A whole-page message: what happened, what to expect, and one thing to do. */
export function StateCard({ title, body, action }: { title: string; body: string; action: ReactNode }): ReactElement {
  return (
    <section className="state-card">
      <h1>{title}</h1>
      <p>{body}</p>
      {action}
    </section>
  );
}
