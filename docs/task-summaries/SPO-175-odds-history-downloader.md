# SPO-175: Odds API Historical Props Downloader

## What was built

`packages/odds_history` downloads historical NBA player-prop snapshots from The Odds API. Nothing in this package calls the network during tests. Raw JSON is written outside git (`/workspace/odds-history-raw` by default, and `odds-history-raw/` is ignored).

| Piece | Role |
| --- | --- |
| CLI (`python -m odds_history download`) | Parses seasons, dates, `--dry-run`, `--max-credits`, `--max-account-used`, and `--min-remaining`. A real run requires `--max-credits` and `ODDS_API_KEY`. The key is sent as a header and stripped from logs. |
| HTTPX client | GET against `https://api.the-odds-api.com`. Spaces calls, retries 429/5xx/timeouts with backoff, and does not retry 401/403. Every failed response, including a retry, is handed to the credit guard. |
| Season config | Sport `basketball_nba`, ten player-prop markets, region `us`, snapshots at T-12h, T-6h, T-3h, and T-1h. One odds call is estimated at 10 credits per market per region (400 per game). |
| Credit guard | Counts spend from the account counter. `--max-credits` caps this run, `--max-account-used` caps `x-requests-used`, and `--min-remaining` stops before the balance would fall through the floor. |
| Events fetcher | Walks each season in steps through the historical events endpoint (1 credit per call) and caches closed windows. |
| Downloader | Skips snapshots that are already valid on disk, before props history (`2023-05-03T05:30:00Z`), or still in the future. A guard stop exits non-zero and the next run resumes. |
| Atomic JSON storage | Writes a temp file in the same directory, fsyncs, then renames. A crash keeps the previous file. |

The package is a uv workspace member (`packages/*`) and a root dev dependency (`odds-history`), so `uv sync` installs it with `httpx`.

## Season boundary fix

`2025-26` and `2026-27` are separate closed windows:

- `2025-26` runs `2025-10-21` to `2026-06-30`
- `2026-27` runs `2026-10-01` to `2027-06-30`

`--start-date` and `--end-date` only narrow that window (`max` with the season start, `min` with the season end). They cannot pull a game into the other season. Cached event lists are filtered by `commence_time`, so a window that leaked October games into a `2025-26` cache is not reused.

## Credit guard drift fix

The guard used to sum `x-requests-last`. That sum missed 6,270 credits of billed retried attempts (429, 5xx, and timeouts): the API charged the attempt, the client retried, and only the successful response was booked.

Spend is now the movement of `x-requests-used` since the run was anchored. The run reads that counter from the free `/v4/sports` call before any paid call. Headers from failed and retried responses are booked too. If a response has no counter, the guard falls back to `x-requests-last`, then to the call estimate. `--max-account-used` refuses a call that would push the account counter past the cap, including spend from before this run.

The live 2026-27 pull checked after this fix had zero drift: guard 108,051 equals the account delta 108,051.

## TDD and checks

The history is red, then green, then a second red, then green:

1. `test: odds_history downloader behaviour with synthetic API fixtures` — behaviour tests only.
2. `feat: odds_history historical player-props downloader with credit guard` — implementation.
3. `test: odds_history season boundary and credit-guard drift regressions` — new tests that fail on the previous windows and on a guard that sums `x-requests-last`.
4. `feat: odds_history separate 2026-27 season and anchor credit guard on the account counter` — the fixes.

The first landing collected 87 `odds_history` tests and 270 tests in the repo. After the QA round-1 fixes below, `packages/odds_history` collects 137 tests (the original 87 plus 50 probes in `test_qa_probe_pr3.py`, with 0 expected failures). The full repo collects 320 (`uv run pytest`: 320 passed).

Eight season-boundary checks in `test_seasons.py` all pass:

1. `2025-26` keeps the June games and drops October.
2. `2026-27` keeps the October game only.
3. One run does not share games across the two seasons.
4. `--end-date` cannot stretch `2025-26` into November.
5. `--start-date` cannot pull June games into `2026-27`.
6. An events payload that leaks other seasons is filtered by `commence_time`.
7. Cached events from the other season are not counted.
8. A date override cannot move the boundary game.

Credit-guard tests cover the drift: spend is the account-counter delta, billed error responses count, and `--max-account-used` stops the run with its own message.

## Blast radius

- New code is `packages/odds_history` plus this summary.
- Root `pyproject.toml` gains the `odds-history` dev dependency and a workspace source. `uv.lock` gains that package and `httpx`.
- `.gitignore` gains `*.sqlite3`, `*.tsv`, `*.tgz`, `*.tar.gz`, and `/workspace/` on top of the ignores already on `dev`.
- `packages/core`, `apps/web`, `scripts/`, and the workflows are unchanged. The existing core and script tests still pass.
- No raw odds JSON, `.env`, or API key is in the tree. Tests use `httpx.MockTransport` and a synthetic key.

## CI verification

Local commands match the `python` and `data-guard` jobs, using uv 0.5.19 (the version CI installs):

- `uv sync --frozen`
- `uv run ruff check .`
- `uv run ruff format --check .`
- `uv run pytest` — 365 passed after merging `dev`, including all 149 `odds_history` tests (62 of them are the QA probes, 0 expected failures) and the infra tests
- `python3 scripts/check_no_data.py .` — passed

`qa-gate` stays red until the PR body has a checked `QA approved at <sha>` line for this head. That is the existing gate, not a failure of this package.

## QA round 1

The review probes are in `packages/odds_history/tests/test_qa_probe_pr3.py` and pass with no expected-failure marks.

- Odds API stand-ins live in `packages/odds_history/tests/fixtures/synthetic/*.json` (all well under 20 KB). `conftest.py` loads those files.
- The client re-checks the credit guard before each retry. A drop in `x-requests-used`, or a negative header, cannot shrink spend. `--max-account-used` refuses the next call when `x-requests-used` is missing or not an integer. The first `x-requests-used` without `x-requests-last` books the call estimate. A headerless 429/5xx and a connect or read timeout book that estimate too. A later `x-requests-used` replaces the fallback so the same credits are not added twice.
- `--dry-run --fetch-events` requires `--max-credits` and checks that cap before any `/events` call. A partial events cache still requests the missing days. A reversed `--start-date` / `--end-date` is a usage error. A fetched list of zero games is priced as zero snapshots.
- An event id must match `^[A-Za-z0-9_-]+$` before it is used in a path or a URL. `--events-step-days` of 0 or less is rejected before any window is built.
- Event rows without `sport_key` are dropped. A malformed row is skipped. A naive `commence_time` is read as UTC. `apiKey` and `api_key` query params are stripped; the key stays in the `x-api-key` header.

Re-checked on the QA round-1 commit: `uv run ruff check .` and `uv run ruff format --check .` are clean, `uv run pytest` is 320 passed with 0 expected failures, and `python3 scripts/check_no_data.py .` passed.

## QA round 2

The second-round probes are in `packages/odds_history/tests/test_qa_probe_pr3_r2.py` (12 cases, 0 expected failures).

- A drop in `x-requests-used` banks the credits already observed and then counts the new counter, so a later rise cannot erase the pre-reset total.
- An `x-requests-used` value that is not a non-negative integer (`100.5`, `1,000`, `nope`, empty) still books `x-requests-last` or the call estimate, and the next `check` stops.
- A `--dry-run` whose dates clamp to zero days in the season prices 0 games. `--dry-run --fetch-events` reads `/v4/sports` before applying `--max-account-used`, and still refuses a `--max-credits` that cannot pay for one events call before opening a socket.
- Query names `x-api-key` and `X-API-KEY` are stripped along with `apiKey`. `--events-step-days` must be from 1 to 366. The dry-run total says the estimate counts every requested market.

Re-checked after this round and the merge of `dev`: `uv run pytest` is 365 passed with 0 expected failures (149 in `odds_history`, including these 12 probes, plus the infra tests). Ruff check and format check are clean, and `python3 scripts/check_no_data.py .` passed.

## Progress notes (for the docs PR)

### Commits

1. `test: odds_history downloader behaviour with synthetic API fixtures`
2. `feat: odds_history historical player-props downloader with credit guard`
3. `test: odds_history season boundary and credit-guard drift regressions`
4. `feat: odds_history separate 2026-27 season and anchor credit guard on the account counter`
5. `build: register odds_history in the uv workspace` — package project file, root dev dependency, `uv.lock`.
6. `docs: add the SPO-175 odds history downloader summary` — this file.
7. QA round 1 — credit-guard retries, event-id containment, season-window validation, and the 50 probes.
8. QA round 2 — quota-reset banking, unusable counters, empty date windows, and the 12 probes.

### Verification

- First landing: 87 `odds_history` tests, 270 tests in the repo, all passing.
- After QA round 1: 137 `odds_history` tests (50 probes, 0 expected failures), 320 tests in the repo, all passing.
- After QA round 2 and the merge of `dev`: 149 `odds_history` tests (62 probes, 0 expected failures), 365 tests in the repo, all passing.
- Eight season-boundary checks caught (see the list above). Credit-guard drift tests pass. Recorded live 2026-27 pull: guard 108,051, account delta 108,051.
- Ruff check and format check are clean. Data guard passed. Lockfile syncs with `uv sync --frozen` on uv 0.5.19.

### Next steps

- Open the PR into `dev`. Do not merge from this branch.
- Wait for `python`, `node`, and `data-guard`. `qa-gate` needs a human approval line.
- Keep raw downloads out of git.
