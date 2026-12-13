import { isCalendarDate, type SnapshotPoint } from "./schema";

export type LineFacts = { prediction: number; line: number | null };

export type LineState =
  | { kind: "unposted" }
  | { kind: "posted"; line: number; edge: number; lean: "over" | "under" | "push" };

export type PointResolution<T> =
  | { kind: "exact"; point: SnapshotPoint; props: T[] }
  | { kind: "fallback"; requested: SnapshotPoint; served: SnapshotPoint; props: T[] }
  | { kind: "empty"; requested: SnapshotPoint; props: [] };

const FALLBACK_ORDER = ["1h", "3h", "6h", "12h"] as const satisfies readonly SnapshotPoint[];

export function roundTenth(value: number): number {
  const rounded = (Math.sign(value) * Math.floor(Math.abs(value) * 10 + 0.5 + 1e-12)) / 10;
  return rounded === 0 ? 0 : rounded;
}

export function lineState(input: LineFacts): LineState {
  if (input.line === null) {
    return { kind: "unposted" };
  }
  const edge = roundTenth(input.prediction - input.line);
  const lean = edge > 0 ? "over" : edge < 0 ? "under" : "push";
  return { kind: "posted", line: input.line, edge, lean };
}

export function absoluteEdge(input: LineFacts): number | null {
  const state = lineState(input);
  if (state.kind === "unposted") {
    return null;
  }
  return Math.abs(state.edge);
}

export function rankByAbsoluteEdge<T extends LineFacts & { prop_id: string }>(rows: readonly T[]): T[] {
  return [...rows].sort((left, right) => {
    const leftEdge = absoluteEdge(left);
    const rightEdge = absoluteEdge(right);
    if (leftEdge === null && rightEdge === null) {
      return left.prop_id.localeCompare(right.prop_id);
    }
    if (leftEdge === null) {
      return 1;
    }
    if (rightEdge === null) {
      return -1;
    }
    if (leftEdge !== rightEdge) {
      return rightEdge - leftEdge;
    }
    return left.prop_id.localeCompare(right.prop_id);
  });
}

export function resolveSnapshot<T extends { snapshot_point: SnapshotPoint }>(
  props: readonly T[],
  requested: SnapshotPoint,
): PointResolution<T> {
  const direct = props.filter((prop) => prop.snapshot_point === requested);
  if (direct.length > 0) {
    return { kind: "exact", point: requested, props: direct };
  }
  const start = FALLBACK_ORDER.indexOf(requested);
  for (let index = start + 1; index < FALLBACK_ORDER.length; index += 1) {
    const served = FALLBACK_ORDER[index];
    if (served === undefined) {
      continue;
    }
    const earlier = props.filter((prop) => prop.snapshot_point === served);
    if (earlier.length > 0) {
      return { kind: "fallback", requested, served, props: earlier };
    }
  }
  return { kind: "empty", requested, props: [] };
}

export function formatEdge(edge: number): string {
  const rounded = roundTenth(edge);
  const digits = Math.abs(rounded).toFixed(1);
  if (rounded > 0) {
    return `+${digits}`;
  }
  if (rounded < 0) {
    return `-${digits}`;
  }
  return "0.0";
}

export function formatLean(lean: "over" | "under" | "push"): string {
  if (lean === "over") {
    return "Over";
  }
  if (lean === "under") {
    return "Under";
  }
  return "Push";
}

function part(parts: Intl.DateTimeFormatPart[], type: Intl.DateTimeFormatPartTypes): string {
  return parts.find((item) => item.type === type)?.value ?? "";
}

export function formatAsOf(iso: string): string {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  }).formatToParts(new Date(iso));
  const dayPeriod = part(parts, "dayPeriod").toUpperCase();
  return `as of ${part(parts, "month")} ${part(parts, "day")}, ${part(parts, "hour")}:${part(parts, "minute")} ${dayPeriod} ET`;
}

export function formatSlateKicker(dateEt: string, gameCount: number): string {
  const games = gameCount === 1 ? "1 GAME" : `${gameCount} GAMES`;
  if (!isCalendarDate(dateEt)) {
    return `DATE · ${dateEt} · ${games}`;
  }
  const date = new Date(`${dateEt}T12:00:00-05:00`);
  const weekday = new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    timeZone: "America/New_York",
  })
    .format(date)
    .toUpperCase();
  const month = new Intl.DateTimeFormat("en-US", {
    month: "short",
    timeZone: "America/New_York",
  })
    .format(date)
    .toUpperCase();
  const day = new Intl.DateTimeFormat("en-US", {
    day: "numeric",
    timeZone: "America/New_York",
  }).format(date);
  return `${weekday} · ${month} ${day} · ${games}`;
}

export function formatEventDate(dateEt: string): string {
  if (!isCalendarDate(dateEt)) {
    return dateEt;
  }
  const date = new Date(`${dateEt}T12:00:00-05:00`);
  const weekday = new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    timeZone: "America/New_York",
  })
    .format(date)
    .toUpperCase();
  const month = new Intl.DateTimeFormat("en-US", {
    month: "short",
    timeZone: "America/New_York",
  })
    .format(date)
    .toUpperCase();
  const day = new Intl.DateTimeFormat("en-US", {
    day: "numeric",
    timeZone: "America/New_York",
  }).format(date);
  return `${weekday} · ${month} ${day}`;
}
