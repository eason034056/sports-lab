# SPO-194: Prediction JSON publisher

## What landed

`packages/publish` reads `prediction_snapshots` rows with `status = 'active'` for the current tip and writes static JSON. Superseded tips stay in the table and are not published. The primary key remains `(game_id, player_id, market, snapshot_point, tip_utc)`.

Each prediction is one number. `line` and `edge` stay null together when the row has no median. `gate_open` is published as stored and does not hide a row. All 40 market and snapshot-point combinations stay visible when those rows exist. There is no `p_over`.

Public files:

- `/data/v1/public/latest/slate.json` (60 second cache policy)
- `/data/v1/public/slates/{date_et}.json`
- `/data/v1/public/latest/games/{game_id}/{point}.json` (60 second cache; current game file)
- `/data/v1/public/games/{game_id}/{point}.json` (immutable; written once)
- `/data/v1/public/games/{game_id}/{point}/{version}.json` (immutable copy for that publish)

`/data/v1/pro/` is created and left empty.

Each game snapshot includes a `form` block. Form uses the same `as_of` and the same median line as the prediction. A missing median leaves the form line null.

Book quotes use the same visibility rule as the snapshot writer: `available_at <= now` and `available_at < tip_utc`, for that snapshot point only. A live stamp a few minutes after the scheduled instant is kept. A quote for a different snapshot point is ignored. When the published line is null, `books` is empty.

CloudFront caches `/data/v1/public/games/*` for one year. A later line fill does not rewrite an existing `games/{game_id}/{point}.json`. The filled line is published at `latest/games/{game_id}/{point}.json`, which uses the 60 second cache. The Event page loads that current path first and falls back to the immutable path when the current file is absent.

Slate `as_of` is the newest scheduled snapshot instant among the active rows included in that day's slate. Today and Picks print that slate timestamp and do not change it when the snapshot switcher moves. The Event page prints the game file's own `as_of`.

The publisher follows the game-log write order: versioned files first, then public copies, then `latest/slate.json` and `manifest.json`. A version that is already live is refused. The daily data check runs first. A failed check does not overwrite latest.

`apps/web` accepts the extra `edge`, `gate_open`, and optional `form` fields so a published game file still parses. `l10_n` may be zero when a player has no played game yet.

## Checks

- `uv run pytest` — 853 passed, 1 xfailed
- `uv run ruff check .` — passed
- `uv run ruff format --check .` — passed
- `uv run python scripts/check_no_data.py .` — passed
- `pnpm --filter web test` — 14 files, 83 tests passed

A local QA probe published pts line 25.5 with a DraftKings quote stamped five minutes after the 6h instant. After a later fg3m fill from null to 3.5, `games/100/6h.json` stayed unchanged and `latest/games/100/6h.json` showed 3.5.
