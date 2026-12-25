import { isCalendarDate, type Prop, type SnapshotPoint } from "./schema";

export type Side = "over" | "under";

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

type RankTier = "spread" | "edge-only" | "unposted";

const TIER_ORDER = { spread: 0, "edge-only": 1, unposted: 2 } as const satisfies Record<RankTier, number>;

type RankKey = { tier: RankTier; score: number; edge: number };

function rankKey(row: LineFacts & { std_10?: number | null }): RankKey {
  const edge = absoluteEdge(row);
  if (edge === null) {
    return { tier: "unposted", score: 0, edge: 0 };
  }
  if (!row.std_10) {
    return { tier: "edge-only", score: edge, edge };
  }
  return { tier: "spread", score: edge / row.std_10, edge };
}

/**
 * Rank by edge over the last-ten standard deviation, so markets on different
 * scales share one list. Rows without a usable spread follow by absolute edge,
 * and rows without a line come last.
 */
export function rankByStandardizedEdge<T extends LineFacts & { prop_id: string; std_10?: number | null }>(
  rows: readonly T[],
): T[] {
  return rows
    .map((row) => ({ row, key: rankKey(row) }))
    .sort(
      (left, right) =>
        TIER_ORDER[left.key.tier] - TIER_ORDER[right.key.tier] ||
        right.key.score - left.key.score ||
        right.key.edge - left.key.edge ||
        left.row.prop_id.localeCompare(right.row.prop_id),
    )
    .map(({ row }) => row);
}

export type SideRecord = { hits: number; n: number };

/**
 * Count the last-ten games that landed on `side`. The published `l10_hits`
 * counts overs only. Files from before `l10_pushes` cannot separate unders
 * from pushes on a whole-number line, so that case has no record.
 */
export function lastTenForSide(
  prop: Pick<Prop, "line" | "l10_hits" | "l10_n" | "l10_pushes">,
  side: Side,
): SideRecord | null {
  if (prop.line === null || prop.l10_n === 0) {
    return null;
  }
  if (side === "over") {
    return { hits: prop.l10_hits, n: prop.l10_n };
  }
  if (prop.l10_pushes === undefined && Number.isInteger(prop.line)) {
    return null;
  }
  return { hits: prop.l10_n - prop.l10_hits - (prop.l10_pushes ?? 0), n: prop.l10_n };
}

type SnapshotRow = { game_id: string; snapshot_point: SnapshotPoint };

function latestPoints(props: readonly SnapshotRow[]): Map<string, SnapshotPoint> {
  const latest = new Map<string, SnapshotPoint>();
  for (const prop of props) {
    const current = latest.get(prop.game_id);
    if (current === undefined || FALLBACK_ORDER.indexOf(prop.snapshot_point) < FALLBACK_ORDER.indexOf(current)) {
      latest.set(prop.game_id, prop.snapshot_point);
    }
  }
  return latest;
}

export function latestPoint(props: readonly SnapshotRow[], gameId: string): SnapshotPoint | null {
  return latestPoints(props).get(gameId) ?? null;
}

/**
 * Keep each game's newest snapshot. A prop missing from that snapshot is
 * dropped: an older copy would bring back a player who has since been ruled out.
 */
export function latestByGame<T extends SnapshotRow>(props: readonly T[]): T[] {
  const latest = latestPoints(props);
  return props.filter((prop) => latest.get(prop.game_id) === prop.snapshot_point);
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
  }).formatToParts(new Date(iso));
  return `as of ${part(parts, "month")} ${part(parts, "day")}, ${formatUpdated(iso)}`;
}

export function formatUpdated(iso: string): string {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  }).formatToParts(new Date(iso));
  return `${part(parts, "hour")}:${part(parts, "minute")} ${part(parts, "dayPeriod").toUpperCase()} ET`;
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
