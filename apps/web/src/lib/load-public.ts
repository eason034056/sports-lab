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
import { syntheticGamePoint, syntheticGamelog, syntheticGate, syntheticSlate } from "./synthetic-fixtures";

export class PublicDataUnavailable extends Error {
  readonly path: string;

  constructor(path: string) {
    super(`public data unavailable: ${path}`);
    this.name = "PublicDataUnavailable";
    this.path = path;
  }
}

export type JsonFetch = (input: string) => Promise<Response>;

export type Loaded<T> = {
  source: "live" | "synthetic";
  value: T;
};

async function defaultFetch(input: string): Promise<Response> {
  return fetch(input, { cache: "no-store" });
}

async function readPublicJson(url: string, fetchImpl: JsonFetch): Promise<unknown> {
  let response: Response;
  try {
    response = await fetchImpl(url);
  } catch (error) {
    if (error instanceof TypeError) {
      throw new PublicDataUnavailable(url);
    }
    throw error;
  }
  if (!response.ok) {
    throw new PublicDataUnavailable(url);
  }
  try {
    const body: unknown = await response.json();
    return body;
  } catch (error) {
    if (error instanceof SyntaxError) {
      throw new PublicDataUnavailable(url);
    }
    throw error;
  }
}

async function loadParsed<T>(
  url: string,
  fetchImpl: JsonFetch,
  parse: (raw: unknown) => T,
  fallback: () => T,
): Promise<Loaded<T>> {
  try {
    const raw = await readPublicJson(url, fetchImpl);
    return { source: "live", value: parse(raw) };
  } catch (error) {
    if (error instanceof PublicDataUnavailable) {
      return { source: "synthetic", value: fallback() };
    }
    throw error;
  }
}

export async function loadLatestSlate(fetchImpl: JsonFetch = defaultFetch): Promise<Loaded<Slate>> {
  return loadParsed(latestSlatePath(), fetchImpl, (raw) => slateSchema.parse(raw), syntheticSlate);
}

export async function loadSlateByDate(
  dateEt: string,
  fetchImpl: JsonFetch = defaultFetch,
): Promise<Loaded<Slate>> {
  return loadParsed(slatePath(dateEt), fetchImpl, (raw) => slateSchema.parse(raw), syntheticSlate);
}

export async function loadGamePoint(
  gameId: string,
  point: SnapshotPoint,
  fetchImpl: JsonFetch = defaultFetch,
): Promise<Loaded<GamePoint>> {
  const parse = (raw: unknown) => gamePointSchema.parse(raw);
  try {
    const raw = await readPublicJson(currentGamePointPath(gameId, point), fetchImpl);
    return { source: "live", value: parse(raw) };
  } catch (error) {
    if (!(error instanceof PublicDataUnavailable)) {
      throw error;
    }
  }
  return loadParsed(
    gamePointPath(gameId, point),
    fetchImpl,
    parse,
    () => syntheticGamePoint(gameId, point),
  );
}

export async function loadGate(fetchImpl: JsonFetch = defaultFetch): Promise<Loaded<GateReport>> {
  return loadParsed(gatePath(), fetchImpl, (raw) => gateReportSchema.parse(raw), syntheticGate);
}

export async function loadGamelog(
  through: string,
  team: string,
  fetchImpl: JsonFetch = defaultFetch,
): Promise<Loaded<Gamelog>> {
  return loadParsed(
    gamelogPath(through, team),
    fetchImpl,
    (raw) => gamelogSchema.parse(raw),
    () => syntheticGamelog(through, team),
  );
}
