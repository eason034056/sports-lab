# SPO-182: Frontend shell, Today, and Picks

## What landed

`apps/web` is a Next.js App Router site that exports static files (`output: "export"`, `images.unoptimized: true`, `trailingSlash: true`). Page metadata sets `robots` to `noindex, nofollow`, and `/robots.txt` disallows every path. Every page shares a header, a footer disclaimer, and four tabs: Today (`/`), Picks (`/picks/`), Bet Slip (`/slip/`), and Method (`/method/`). There is no Agent tab and no "Ask the agent" control.

Colors and type match the v2 board: brand `#3E0F8D`, hover `#2F0A6E`, soft `#9564DD`, tint `#ECE6F7`, yellow `#E4DA72` with ink `#2A0A60`, canvas `#EEEEEE`, surface `#FFFFFF`, text `#1D1530`, muted `#625B70`, line `#DEDAE5`, against `#B4436C`, neutral `#B9B3C4`. Instrument Sans (400–700) and JetBrains Mono (500–700) ship through `@fontsource`, so the static build does not fetch fonts at build time. The desktop header is 68px tall and the page column is at most 1200px. Narrow screens use a bottom tab bar. The Bet Slip tab shows a yellow count after a pick is added. That count lives in memory only. Saving it is left for SPO-184.

Today shows the slate kicker, a snapshot switcher (`12h`, `6h`, `3h`, `1h`), an "as of" timestamp in Eastern Time, a sample banner, a stale-fallback banner when the requested run is missing, the top three reads, and game cards that link to `/event/?gameId=`. Picks is a searchable board for all ten markets (`pts`, `reb`, `ast`, `fg3m`, `stl`, `blk`, `pra`, `pr`, `pa`, `ra`), with labels points, rebounds, assists, threes, steals, blocks, PRA, P+R, P+A, and R+A. Filters cover BDL positions (`G`, `F`, `C`, `G-F`, `F-C`), Over/Under, and market. Both boards rank by `Math.abs(edge)`. Edge is `prediction - line`, rounded to one tenth. A null line is "Not yet posted" and is not given an edge or a lean. Gate cells are counted in a note. A closed cell never hides a market. Opponent defense rank and `p_over` are not in the types, copy, or tests' rendered text.

Loaders request `/data/v1/public/latest/slate.json`, `slates/{date}.json`, `games/{game_id}/{point}.json` (including a per-book `books` array), `gate.json` (40 market by snapshot cells), and `gamelog/{through}/{TEAM}.json`. A 404, a network failure, or a non-JSON body falls back to synthetic fixtures in `apps/web/src/lib/synthetic-fixtures.ts`. JSON that fails Zod is not replaced. No directory named `data` is in git. Small JSON samples used by the unit tests live in `apps/web/tests/fixtures/synthetic/`.

`.gitignore` ignores every directory named `lib/` so Python build folders stay out. `apps/web/src/lib/` is the app source, so that one path is un-ignored.

Event, Bet Slip, and Method are placeholder routes with the same nav. Event reads `gameId` from the query string so the export does not need a dynamic server route.

## Tests first

Vitest files were added before the modules they import. The first run failed because `board-rules`, `paths`, `domain`, `today-board`, `picks-board`, and `event-placeholder` could not be resolved, and the source scan had no `src` tree yet. After the implementation, `pnpm -r test` reported 8 files and 35 tests passed.

Mutation check: `rankByAbsoluteEdge` was temporarily changed from `rightEdge - leftEdge` to `leftEdge - rightEdge`. `tests/derive.test.ts` then failed with expected `["b","d","a","c"]` and received `["a","b","d","c"]`. The comparison was restored. `tests/derive.test.ts` passed again (8 tests).

## Checks

- `pnpm install --frozen-lockfile` — lockfile up to date, done in 758ms.
- `pnpm -r lint` — `tsc --noEmit` passed for `web`.
- `pnpm -r test` — 8 files, 35 tests passed (Vitest 3.2.7).
- `pnpm --filter web build` — Next.js 15.5.29 static export. Routes `/`, `/event`, `/method`, `/picks`, `/slip`, `/robots.txt`, `/icon.png`, `/_not-found`.
- `python3 scripts/check_no_data.py .` — `Data guard check passed` on the staged tree.
- `uv` is not installed in this environment, so `uv run ruff` and `uv run pytest` were not repeated. No Python package file was edited.

## Browser

The exported `apps/web/out` tree was served locally and opened in headless Chromium at 1280x800 and 390x844. Today and Picks rendered. The header measured 68px. Switching to `1h` showed the missed-run banner and kept the earlier snapshot. The Under filter left one row. Adding a pick turned the slip control yellow and set the badge to 1. Mobile showed the bottom tabs. Team names on game cards no longer overlap the tip time. There were no page exceptions. Chrome still logs a 404 for each missing `/data/v1/public/*.json` file. The loader treats that 404 as the signal to show the sample board. Those JSON files are not in the repo, because a `data/` directory is blocked.

Screenshots:

- `docs/task-summaries/assets/SPO-182/today-desktop.png`
- `docs/task-summaries/assets/SPO-182/today-desktop-games.png`
- `docs/task-summaries/assets/SPO-182/today-desktop-stale.png`
- `docs/task-summaries/assets/SPO-182/picks-desktop.png`
- `docs/task-summaries/assets/SPO-182/picks-desktop-badge.png`
- `docs/task-summaries/assets/SPO-182/today-mobile.png`
- `docs/task-summaries/assets/SPO-182/picks-mobile.png`
- `docs/task-summaries/assets/SPO-182/picks-mobile-search.png`
- `docs/task-summaries/assets/SPO-182/picks-mobile-badge.png`

## Step notes

- Strict TDD: tests were red first, then green. The ranking mutation above failed and was restored.
- Small modules: schemas, paths, ranking, loaders, fixtures, and each page component are separate files. No unused export was left for a later ticket beyond the public loaders SPO-183 needs (`books`, gate, gamelog).
- TypeScript: `strict` is on. Zod is the runtime boundary. Line, snapshot, and freshness states are unions. Exported helpers have return types.
- Blast radius: the Node install, lint, test, and static export passed. The Python tree was not edited. `uv` was not on the machine, so the Python test runner was not executed here.
- Browser proof: both pages, both viewports, the switcher, the filters, and the badge were exercised. Screenshots are listed above.

## Review fixes

Five follow-up fixes landed on the same branch:

- Tenths round half away from zero, so `+0.05` and `-0.05` both move to a tenth and `-0` becomes `0`.
- A stale slate opens on `served_point`. The banner names that point only while those cards are on screen. Switching to a posted point drops the mismatched "Showing …" line.
- Picks says "No picks posted for this snapshot yet." when the selected snapshot has no props. "No picks match these filters." stays for a real filter miss.
- `date_et`, `served_date_et`, gamelog `through`, and game dates must be real calendar days, including leap day `2024-02-29`. `formatSlateKicker` prints an invalid date as text and does not roll it into the next month. Numeric fields reject `Infinity`.
- Event links encode `gameId`, so an id that contains `&` survives `URLSearchParams`.
