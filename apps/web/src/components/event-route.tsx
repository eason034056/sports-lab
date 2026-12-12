"use client";

import { useSearchParams } from "next/navigation";
import type { ReactElement } from "react";

import { EventPlaceholder } from "./event-placeholder";

export function EventRoute(): ReactElement {
  const params = useSearchParams();
  return <EventPlaceholder gameId={params.get("gameId")} />;
}
