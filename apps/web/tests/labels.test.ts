import { describe, expect, it } from "vitest";

import { MARKET_SHORT_LABELS, MORE_MARKETS, PRIMARY_MARKETS } from "../src/lib/domain";
import { readEventQuery } from "../src/lib/event-query";
import { eventHref } from "../src/lib/paths";
import { marketSchema } from "../src/lib/schema";
import { teamNickname } from "../src/lib/team-names";

const CLUBS: Record<string, string> = {
  ATL: "Atlanta Hawks",
  BKN: "Brooklyn Nets",
  BOS: "Boston Celtics",
  CHA: "Charlotte Hornets",
  CHI: "Chicago Bulls",
  CLE: "Cleveland Cavaliers",
  DAL: "Dallas Mavericks",
  DEN: "Denver Nuggets",
  DET: "Detroit Pistons",
  GSW: "Golden State Warriors",
  HOU: "Houston Rockets",
  IND: "Indiana Pacers",
  LAC: "LA Clippers",
  LAL: "Los Angeles Lakers",
  MEM: "Memphis Grizzlies",
  MIA: "Miami Heat",
  MIL: "Milwaukee Bucks",
  MIN: "Minnesota Timberwolves",
  NOP: "New Orleans Pelicans",
  NYK: "New York Knicks",
  OKC: "Oklahoma City Thunder",
  ORL: "Orlando Magic",
  PHI: "Philadelphia 76ers",
  PHX: "Phoenix Suns",
  POR: "Portland Trail Blazers",
  SAC: "Sacramento Kings",
  SAS: "San Antonio Spurs",
  TOR: "Toronto Raptors",
  UTA: "Utah Jazz",
  WAS: "Washington Wizards",
};

describe("team nicknames", () => {
  it("shortens all thirty club names", () => {
    expect(Object.keys(CLUBS)).toHaveLength(30);
    for (const [abbr, full] of Object.entries(CLUBS)) {
      const nickname = teamNickname(abbr, full);
      expect(nickname.length).toBeLessThan(full.length);
      expect(full.endsWith(` ${nickname}`)).toBe(true);
    }
    expect(teamNickname("POR", "Portland Trail Blazers")).toBe("Trail Blazers");
  });

  it("keeps the published name for a team it does not know", () => {
    expect(teamNickname("EST", "Team East")).toBe("Team East");
    expect(teamNickname("constructor", "Team East")).toBe("Team East");
  });
});

describe("market groups", () => {
  it("shows five markets first and puts the other five under More", () => {
    expect(PRIMARY_MARKETS.map((id) => MARKET_SHORT_LABELS[id])).toEqual(["PTS", "REB", "AST", "3PM", "PRA"]);
    expect(MORE_MARKETS.map((id) => MARKET_SHORT_LABELS[id])).toEqual(["STL", "BLK", "P+R", "P+A", "R+A"]);
    expect([...PRIMARY_MARKETS, ...MORE_MARKETS].sort()).toEqual([...marketSchema.options].sort());
  });
});

describe("event links", () => {
  it("opens the exact player and market", () => {
    const href = eventHref("100", { market: "stl", player: "Ann O'Neil & Co" });
    const query = readEventQuery(new URL(href, "https://board.local").searchParams);
    expect(query).toEqual({ gameId: "100", market: "stl", player: "Ann O'Neil & Co", from: "today" });
  });

  it("remembers that the reader came from Picks", () => {
    const href = eventHref("100", { market: "pts", player: "Ann O'Neil" }, "picks");
    expect(readEventQuery(new URL(href, "https://board.local").searchParams).from).toBe("picks");
  });

  it("still links to a whole game", () => {
    expect(eventHref("bos&nyk")).toBe("/event/?gameId=bos%26nyk");
  });
});
