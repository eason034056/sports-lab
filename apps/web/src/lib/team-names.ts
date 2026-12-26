const NICKNAMES: ReadonlyMap<string, string> = new Map([
  ["ATL", "Hawks"],
  ["BKN", "Nets"],
  ["BOS", "Celtics"],
  ["CHA", "Hornets"],
  ["CHI", "Bulls"],
  ["CLE", "Cavaliers"],
  ["DAL", "Mavericks"],
  ["DEN", "Nuggets"],
  ["DET", "Pistons"],
  ["GSW", "Warriors"],
  ["HOU", "Rockets"],
  ["IND", "Pacers"],
  ["LAC", "Clippers"],
  ["LAL", "Lakers"],
  ["MEM", "Grizzlies"],
  ["MIA", "Heat"],
  ["MIL", "Bucks"],
  ["MIN", "Timberwolves"],
  ["NOP", "Pelicans"],
  ["NYK", "Knicks"],
  ["OKC", "Thunder"],
  ["ORL", "Magic"],
  ["PHI", "76ers"],
  ["PHX", "Suns"],
  ["POR", "Trail Blazers"],
  ["SAC", "Kings"],
  ["SAS", "Spurs"],
  ["TOR", "Raptors"],
  ["UTA", "Jazz"],
  ["WAS", "Wizards"],
]);

export function teamNickname(abbr: string, publishedName: string): string {
  return NICKNAMES.get(abbr) ?? publishedName;
}

/** Nicknames too wide for one side of a game card, in the form fans already use. */
const SHORT_NAMES: ReadonlyMap<string, string> = new Map([
  ["CLE", "Cavs"],
  ["DAL", "Mavs"],
  ["MIN", "Wolves"],
  ["POR", "Blazers"],
]);

export function teamShortName(abbr: string, publishedName: string): string {
  return SHORT_NAMES.get(abbr) ?? teamNickname(abbr, publishedName);
}
