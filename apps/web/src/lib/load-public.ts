import {
  currentGamePointPath,
  gamePointPath,
  gamelogPath,
  gatePath,
  latestSlatePath,
  slatePath,
} from "./paths";
import {
  gamePointSchema,
  gamelogSchema,
  gateReportSchema,
  slateSchema,
  type GamePoint,
  type Gamelog,
  type GateReport,
  type Slate,
  type SnapshotPoint,
} from "./schema";

export type LoadProblem = "not-posted" | "unreachable" | "invalid";

export type Loaded<T> = { kind: "ready"; value: T } | { kind: LoadProblem };

export type JsonFetch = (input: string) => Promise<Response>;

type Schema<T> = { safeParse: (raw: unknown) => { success: true; data: T } | { success: false } };

/** S3 answers 403, not 404, for a missing key, because the site has no permission to list the bucket. */
const MISSING_FILE_STATUSES: readonly number[] = [403, 404];

async function defaultFetch(input: string): Promise<Response> {
  return fetch(input, { cache: "no-store" });
}

async function loadPublished<T>(url: string, schema: Schema<T>, fetchImpl: JsonFetch): Promise<Loaded<T>> {
  let raw: unknown;
  try {
    const response = await fetchImpl(url);
    if (!response.ok) {
      return { kind: MISSING_FILE_STATUSES.includes(response.status) ? "not-posted" : "unreachable" };
    }
    raw = await response.json();
  } catch (error) {
    if (error instanceof SyntaxError) {
      return { kind: "invalid" };
    }
    if (error instanceof TypeError) {
      return { kind: "unreachable" };
    }
    throw error;
  }
  const parsed = schema.safeParse(raw);
  return parsed.success ? { kind: "ready", value: parsed.data } : { kind: "invalid" };
}

async function loadSample<T>(
  pick: (fixtures: typeof import("./synthetic-fixtures")) => T,
): Promise<Loaded<T> | null> {
  if (process.env.NEXT_PUBLIC_SAMPLE_DATA === "1") {
    return { kind: "ready", value: pick(await import("./synthetic-fixtures")) };
  }
  return null;
}

export async function loadLatestSlate(fetchImpl: JsonFetch = defaultFetch): Promise<Loaded<Slate>> {
  const sample = await loadSample((fixtures) => fixtures.syntheticSlate());
  if (sample) {
    return sample;
  }
  return loadPublished(latestSlatePath(), slateSchema, fetchImpl);
}

export async function loadSlateByDate(
  dateEt: string,
  fetchImpl: JsonFetch = defaultFetch,
): Promise<Loaded<Slate>> {
  const sample = await loadSample((fixtures) => fixtures.syntheticSlate());
  if (sample) {
    return sample;
  }
  return loadPublished(slatePath(dateEt), slateSchema, fetchImpl);
}

export async function loadGamePoint(
  gameId: string,
  point: SnapshotPoint,
  fetchImpl: JsonFetch = defaultFetch,
): Promise<Loaded<GamePoint>> {
  const sample = await loadSample((fixtures) => fixtures.syntheticGamePoint(gameId, point));
  if (sample) {
    return sample;
  }
  const current = await loadPublished(currentGamePointPath(gameId, point), gamePointSchema, fetchImpl);
  if (current.kind !== "not-posted") {
    return current;
  }
  return loadPublished(gamePointPath(gameId, point), gamePointSchema, fetchImpl);
}

export async function loadGate(fetchImpl: JsonFetch = defaultFetch): Promise<Loaded<GateReport>> {
  const sample = await loadSample((fixtures) => fixtures.syntheticGate());
  if (sample) {
    return sample;
  }
  return loadPublished(gatePath(), gateReportSchema, fetchImpl);
}

export type Board = { slate: Slate; gate: GateReport | null };

/** The board needs the slate. It still opens when the gate report is missing. */
export async function loadBoard(): Promise<Loaded<Board>> {
  const [slate, gate] = await Promise.all([loadLatestSlate(), loadGate()]);
  if (slate.kind !== "ready") {
    return slate;
  }
  return { kind: "ready", value: { slate: slate.value, gate: gate.kind === "ready" ? gate.value : null } };
}

export async function loadGamelog(
  through: string,
  team: string,
  fetchImpl: JsonFetch = defaultFetch,
): Promise<Loaded<Gamelog>> {
  const sample = await loadSample((fixtures) => fixtures.syntheticGamelog(through, team));
  if (sample) {
    return sample;
  }
  return loadPublished(gamelogPath(through, team), gamelogSchema, fetchImpl);
}
