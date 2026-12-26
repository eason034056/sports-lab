import { SNAPSHOT_POINTS } from "./domain";
import { latestPoint } from "./derive";
import type { Game, Slate, SnapshotPoint } from "./schema";

/**
 * `delayed`: a game that has not started is missing a snapshot it should have.
 * `past`: the night is over and no newer board exists, which is normal on days without games.
 */
export type BoardStatus = "current" | "delayed" | "past";

const HOURS_BEFORE_TIP = { "12h": 12, "6h": 6, "3h": 3, "1h": 1 } as const satisfies Record<SnapshotPoint, number>;

/** The dispatcher runs every 5 minutes, and a snapshot takes a few more to publish. */
const GRACE_MINUTES = 30;

/** Late games finish after midnight, so a night ends at 4 AM Eastern. */
const NIGHT_ENDS_MINUTE = 28 * 60;

const TIP_TIME = /^(\d{1,2}):(\d{2}) (AM|PM)$/;

export function boardStatus(slate: Slate, now: Date, games: readonly Game[] = slate.games): BoardStatus {
  const minute = minutesIntoSlate(slate.date_et, now);
  if (minute >= NIGHT_ENDS_MINUTE) {
    return "past";
  }
  if (slate.freshness.kind === "stale" || games.some((game) => isBehind(slate, game, minute))) {
    return "delayed";
  }
  return "current";
}

function isBehind(slate: Slate, game: Game, minute: number): boolean {
  const tip = tipMinute(game.tip_et);
  if (tip === null || minute >= tip) {
    return false;
  }
  const due = SNAPSHOT_POINTS.filter((point) => minute >= tip - HOURS_BEFORE_TIP[point] * 60 + GRACE_MINUTES).at(-1);
  if (due === undefined) {
    return false;
  }
  const posted = latestPoint(slate.props, game.game_id);
  return posted === null || HOURS_BEFORE_TIP[posted] > HOURS_BEFORE_TIP[due];
}

function tipMinute(tipEt: string): number | null {
  const match = TIP_TIME.exec(tipEt);
  if (!match) {
    return null;
  }
  const [, hour, minute, half] = match;
  return ((Number(hour) % 12) + (half === "PM" ? 12 : 0)) * 60 + Number(minute);
}

/** Minutes since midnight Eastern on the slate's date. */
function minutesIntoSlate(dateEt: string, now: Date): number {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    hourCycle: "h23",
    year: "numeric",
    month: "numeric",
    day: "numeric",
    hour: "numeric",
    minute: "numeric",
  }).formatToParts(now);
  const read = (type: Intl.DateTimeFormatPartTypes): number =>
    Number(parts.find((part) => part.type === type)?.value);
  const today = Date.UTC(read("year"), read("month") - 1, read("day"), read("hour"), read("minute"));
  return (today - Date.parse(`${dateEt}T00:00:00Z`)) / 60_000;
}
