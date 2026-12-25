import { describe, expect, it } from "vitest";

import { latestByGame, latestPoint, lineState } from "../src/lib/derive";
import type { Prop, SnapshotPoint } from "../src/lib/schema";
import { syntheticGamelog, syntheticSlate } from "../src/lib/synthetic-fixtures";

const slate = syntheticSlate();
const board = latestByGame(slate.props);

function find(rows: readonly Prop[], player: string, market: Prop["market"], point: SnapshotPoint): Prop {
  const row = rows.find((prop) => prop.player === player && prop.market === market && prop.snapshot_point === point);
  if (!row) {
    throw new Error(`missing ${player} ${market} ${point}`);
  }
  return row;
}

function leanAt(player: string, market: Prop["market"], point: SnapshotPoint): string {
  const state = lineState(find(slate.props, player, market, point));
  return state.kind === "posted" ? state.lean : state.kind;
}

describe("sample board covers the cases the pages must handle", () => {
  it("stops games at different snapshots", () => {
    expect(slate.games.map((game) => [game.game_id, latestPoint(slate.props, game.game_id)])).toEqual([
      ["syn-cle-orl", "1h"],
      ["syn-bos-nyk", "3h"],
      ["syn-lal-okc", "3h"],
      ["syn-den-min", "3h"],
      ["syn-sas-dal", "6h"],
      ["syn-gsw-phx", "3h"],
    ]);
  });

  it("drops a player from the newest snapshot of a game", () => {
    expect(find(slate.props, "Morgan Peak", "pts", "3h")).toBeTruthy();
    expect(board.some((prop) => prop.game_id === "syn-cle-orl")).toBe(true);
    expect(board.some((prop) => prop.player === "Morgan Peak")).toBe(false);
  });

  it("has a 24-character player name", () => {
    expect(Math.max(...board.map((prop) => prop.player.length))).toBe(24);
  });

  it("moves a line and flips a lean between snapshots", () => {
    expect(find(slate.props, "Riley West", "reb", "12h").line).toBe(5.5);
    expect(find(slate.props, "Riley West", "reb", "3h").line).toBe(7.5);
    expect(leanAt("Sam Ortiz", "pts", "12h")).toBe("over");
    expect(leanAt("Sam Ortiz", "pts", "6h")).toBe("under");
  });

  it("has a whole-number line with pushes", () => {
    expect(find(board, "Quinn Vale", "reb", "3h")).toMatchObject({ line: 5, l10_hits: 4, l10_pushes: 2, l10_n: 10 });
  });

  it("has an unposted line, a zero spread, and a short last-ten record", () => {
    expect(find(board, "Reese Cole", "pts", "3h").line).toBeNull();
    expect(find(board, "Avery Stone", "blk", "3h").std_10).toBe(0);
    expect(find(board, "Alexander Kingsley-Rowan", "pts", "1h").l10_n).toBe(4);
  });

  it("only posts lines a sportsbook would", () => {
    const lines = slate.props.flatMap((prop) => (prop.line === null ? [] : [prop.line]));
    expect(Math.min(...lines)).toBe(0.5);
  });

  it("gives every other row a spread", () => {
    const without = slate.props.filter((prop) => !prop.std_10).map((prop) => prop.player);
    expect(new Set(without)).toEqual(new Set(["Avery Stone"]));
  });

  it("logs starts, bench games, and games with no lineup", () => {
    const starters = syntheticGamelog("2026-11-10", "NYK").players.flatMap((player) =>
      player.games.map((game) => game.starter),
    );
    expect(new Set(starters)).toEqual(new Set([true, false, null]));
  });
});
