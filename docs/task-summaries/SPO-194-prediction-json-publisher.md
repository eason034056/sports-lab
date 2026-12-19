# SPO-194: Prediction JSON publisher

## What landed

`packages/publish` reads `prediction_snapshots` rows with `status = 'active'` for the current tip and writes static JSON. Superseded tips stay in the table and are not published. The primary key remains `(game_id, player_id, market, snapshot_point, tip_utc)`.

Each prediction is one number. `line` and `edge` stay null together when the row has no median. `gate_open` is published as stored and does not hide a row. All 40 market and snapshot-point combinations stay visible when those rows exist. There is no `p_over`.

Public files:

- `/data/v1/public/latest/slate.json` (60 second cache policy)
- `/data/v1/public/slates/{date_et}.json`
- `/data/v1/public/games/{game_id}/{point}.json` (long cache policy)

`/data/v1/pro/` is created and left empty.

Each game snapshot includes a `form` block. Form uses the same `as_of` and the same median line as the prediction. A missing median leaves the form line null.

The publisher follows the game-log write order: versioned files first, then public copies, then `latest/slate.json` and `manifest.json`. A version that is already live is refused. The daily data check runs first. A failed check does not overwrite latest.

`apps/web` accepts the extra `edge`, `gate_open`, and optional `form` fields so a published game file still parses. `l10_n` may be zero when a player has no played game yet.

## Checks

- `uv run pytest` — 850 passed, 1 xfailed
- `uv run ruff check .` — passed
- `uv run ruff format --check .` — passed
- `uv run python scripts/check_no_data.py .` — passed
- `pnpm --filter web test` — 14 files, 83 tests passed

Local publish wrote the public paths under a temporary directory. After a preseason row made the daily check fail, `latest/slate.json` stayed unchanged and `demo-v2` was not created.
