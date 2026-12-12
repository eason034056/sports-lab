import { Suspense, type ReactElement } from "react";

import { EventRoute } from "../../components/event-route";

export default function EventPage(): ReactElement {
  return (
    <Suspense fallback={<p className="loading">Loading event…</p>}>
      <EventRoute />
    </Suspense>
  );
}
