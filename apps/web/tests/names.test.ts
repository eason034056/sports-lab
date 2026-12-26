import { describe, expect, it } from "vitest";

import { foldName, lastName } from "../src/lib/player-names";
import { teamShortName } from "../src/lib/team-names";

describe("lastName", () => {
  it.each([
    ["Drew Lane", "Lane"],
    ["Shai Gilgeous-Alexander", "Gilgeous-Alexander"],
    ["Jaren Jackson Jr.", "Jackson"],
    ["Gary Payton II", "Payton"],
    ["Trey Murphy III", "Murphy"],
    ["Robert Williams IV", "Williams"],
    ["Nene", "Nene"],
  ])("turns %s into %s", (full, last) => {
    expect(lastName(full)).toBe(last);
  });
});

describe("foldName", () => {
  it.each([
    ["Luka Dončić", "luka doncic"],
    ["Dennis Schröder", "dennis schroder"],
    ["De’Aaron Fox", "deaaron fox"],
    ["De'Aaron Fox", "deaaron fox"],
    ["P.J. Washington", "pj washington"],
    ["Karl-Anthony Towns", "karl anthony towns"],
    ["  drew   lane ", "drew lane"],
  ])("lets %s be typed as %s", (name, typed) => {
    expect(foldName(name)).toBe(typed);
    expect(foldName(typed)).toBe(typed);
  });
});

describe("teamShortName", () => {
  it("shortens only the names that do not fit a game card", () => {
    expect(teamShortName("MIN", "Minnesota Timberwolves")).toBe("Wolves");
    expect(teamShortName("POR", "Portland Trail Blazers")).toBe("Blazers");
    expect(teamShortName("DAL", "Dallas Mavericks")).toBe("Mavs");
    expect(teamShortName("CLE", "Cleveland Cavaliers")).toBe("Cavs");
    expect(teamShortName("GSW", "Golden State Warriors")).toBe("Warriors");
  });

  it("keeps the published name of a team it does not know", () => {
    expect(teamShortName("SEA", "Seattle SuperSonics")).toBe("Seattle SuperSonics");
  });
});
