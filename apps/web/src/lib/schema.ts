import { z } from "zod";

export const marketSchema = z.enum([
  "pts",
  "reb",
  "ast",
  "fg3m",
  "stl",
  "blk",
  "pr",
  "pa",
  "ra",
  "pra",
]);

export type MarketId = z.infer<typeof marketSchema>;

export const snapshotPointSchema = z.enum(["12h", "6h", "3h", "1h"]);

export type SnapshotPoint = z.infer<typeof snapshotPointSchema>;

export const positionSchema = z.enum(["G", "F", "C", "G-F", "F-C"]);

export type Position = z.infer<typeof positionSchema>;

const isoTime = z.string().datetime({ offset: true });

export function isCalendarDate(value: string): boolean {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) {
    return false;
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const utc = new Date(Date.UTC(year, month - 1, day));
  return utc.getUTCFullYear() === year && utc.getUTCMonth() === month - 1 && utc.getUTCDate() === day;
}

const dateEt = z.string().refine(isCalendarDate, { message: "invalid calendar date" });

export const freshnessSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("fresh") }).strict(),
  z
    .object({
      kind: z.literal("stale"),
      reason: z.string().min(1),
      requested_point: snapshotPointSchema,
      served_point: snapshotPointSchema,
      served_date_et: dateEt,
    })
    .strict(),
]);

export type Freshness = z.infer<typeof freshnessSchema>;

export const bookQuoteSchema = z
  .object({
    bookmaker: z.string().min(1),
    line: z.number().finite().nullable(),
    over_odds: z.number().finite().int().nullable(),
    under_odds: z.number().finite().int().nullable(),
  })
  .strict();

export type BookQuote = z.infer<typeof bookQuoteSchema>;

const propFields = {
  prop_id: z.string().min(1),
  game_id: z.string().min(1),
  snapshot_point: snapshotPointSchema,
  player: z.string().min(1),
  team: z.string().min(1),
  position: positionSchema,
  market: marketSchema,
  prediction: z.number().finite(),
  line: z.number().finite().nullable(),
  edge: z.number().finite().nullable().optional(),
  gate_open: z.boolean().optional(),
  l10_hits: z.number().finite().int().nonnegative(),
  l10_n: z.number().finite().int().nonnegative(),
  l10_pushes: z.number().finite().int().nonnegative().optional(),
  std_10: z.number().finite().nonnegative().nullable().optional(),
  as_of: isoTime,
};

type L10Counts = { l10_hits: number; l10_n: number; l10_pushes?: number };

function checkL10(value: L10Counts, ctx: z.RefinementCtx): void {
  if (value.l10_hits > value.l10_n) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: "l10_hits exceeds l10_n",
      path: ["l10_hits"],
    });
    return;
  }
  if (value.l10_hits + (value.l10_pushes ?? 0) > value.l10_n) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: "l10_hits and l10_pushes exceed l10_n",
      path: ["l10_pushes"],
    });
  }
}

export const propSchema = z.object(propFields).strict().superRefine(checkL10);

export type Prop = z.infer<typeof propSchema>;

export const gamePropSchema = z
  .object({
    ...propFields,
    books: z.array(bookQuoteSchema),
  })
  .strict()
  .superRefine(checkL10);

export type GameProp = z.infer<typeof gamePropSchema>;

export const gameSchema = z
  .object({
    game_id: z.string().min(1),
    away_abbr: z.string().min(1),
    home_abbr: z.string().min(1),
    away_name: z.string().min(1),
    home_name: z.string().min(1),
    tip_et: z.string().min(1),
  })
  .strict();

export type Game = z.infer<typeof gameSchema>;

export const slateSchema = z
  .object({
    sample: z.boolean().optional().default(false),
    date_et: dateEt,
    as_of: isoTime,
    freshness: freshnessSchema,
    games: z.array(gameSchema).min(1),
    props: z.array(propSchema),
  })
  .strict()
  .superRefine((slate, ctx) => {
    const ids = new Set(slate.games.map((game) => game.game_id));
    slate.props.forEach((prop, index) => {
      if (!ids.has(prop.game_id)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          message: "prop game_id is not on the slate",
          path: ["props", index, "game_id"],
        });
      }
    });
  });

export type Slate = z.infer<typeof slateSchema>;

export const formRowSchema = z
  .object({
    player: z.string().min(1),
    market: marketSchema,
    as_of: isoTime,
    line: z.number().finite().nullable(),
    l10_hits: z.number().finite().int().nonnegative(),
    l10_unders: z.number().finite().int().nonnegative(),
    l10_pushes: z.number().finite().int().nonnegative(),
    l10_n: z.number().finite().int().nonnegative(),
    average: z.number().finite().nullable(),
    delta: z.number().finite().nullable(),
    form: z.string().min(1),
  })
  .strict();

export type FormRow = z.infer<typeof formRowSchema>;

export const gamePointSchema = z
  .object({
    sample: z.boolean().optional().default(false),
    game_id: z.string().min(1),
    date_et: dateEt,
    snapshot_point: snapshotPointSchema,
    as_of: isoTime,
    freshness: freshnessSchema,
    away_abbr: z.string().min(1),
    home_abbr: z.string().min(1),
    away_name: z.string().min(1),
    home_name: z.string().min(1),
    tip_et: z.string().min(1),
    props: z.array(gamePropSchema),
    form: z.array(formRowSchema).optional(),
  })
  .strict();

export type GamePoint = z.infer<typeof gamePointSchema>;

export const gateCellSchema = z
  .object({
    market: marketSchema,
    snapshot_point: snapshotPointSchema,
    passed: z.boolean(),
    n: z.number().finite().int().nonnegative(),
    hit_rate: z.number().finite().nullable(),
  })
  .strict();

export type GateCell = z.infer<typeof gateCellSchema>;

function gateKey(market: MarketId, point: SnapshotPoint): string {
  return `${market}:${point}`;
}

export function allGateKeys(): string[] {
  const keys: string[] = [];
  for (const market of marketSchema.options) {
    for (const point of snapshotPointSchema.options) {
      keys.push(gateKey(market, point));
    }
  }
  return keys;
}

export const gateReportSchema = z
  .object({
    sample: z.boolean().optional().default(false),
    as_of: isoTime,
    cells: z.array(gateCellSchema).length(40),
  })
  .strict()
  .superRefine((report, ctx) => {
    const expected = new Set(allGateKeys());
    const seen = new Set<string>();
    report.cells.forEach((cell, index) => {
      const key = gateKey(cell.market, cell.snapshot_point);
      if (seen.has(key) || !expected.has(key)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          message: `unexpected gate cell ${key}`,
          path: ["cells", index],
        });
      }
      seen.add(key);
    });
    if (seen.size !== expected.size) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: "gate is missing a market and snapshot pair",
        path: ["cells"],
      });
    }
  });

export type GateReport = z.infer<typeof gateReportSchema>;

const statSchema = z
  .object({
    pts: z.number().finite(),
    reb: z.number().finite(),
    ast: z.number().finite(),
    fg3m: z.number().finite(),
    stl: z.number().finite(),
    blk: z.number().finite(),
    pr: z.number().finite(),
    pa: z.number().finite(),
    ra: z.number().finite(),
    pra: z.number().finite(),
  })
  .strict();

export const gamelogSchema = z
  .object({
    sample: z.boolean().optional().default(false),
    through: dateEt,
    team: z.string().regex(/^[A-Z]{2,4}$/),
    players: z.array(
      z
        .object({
          player: z.string().min(1),
          position: positionSchema,
          games: z.array(
            z
              .object({
                date_et: dateEt,
                opponent: z.string().min(1),
                home: z.boolean(),
                minutes: z.number().finite().nonnegative(),
                starter: z.boolean().nullable().optional(),
                stats: statSchema,
              })
              .strict(),
          ),
        })
        .strict(),
    ),
  })
  .strict();

export type Gamelog = z.infer<typeof gamelogSchema>;
