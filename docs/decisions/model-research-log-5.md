# Model research log, part 5

This goes on from `model-research-log-4.md`. The same rules hold: every experiment is listed, including the failures. Add entries only. Do not edit or delete old ones. A gain, an error, and the mark mean the same as in the first part.

## Rules for measuring E10 again on corrected data (2026-12-31)

Written before any number from the new data was seen, and before the new data was finished.

### The bug, and why a rerun is allowed

- An old injury report was made 30 minutes after the time in its file name, and 45 minutes after it from 2025-12-19 04 PM to 2025-12-22 08 AM. We stored the name. So E10 could read a report before it was public.
- Pull request 129 corrects this. `test_training_rows_do_not_see_a_report_before_it_was_public` in `test_injury_report_timing.py` fails on the old code. This is the bug that a test proves, as the self-checks ask for. The old scores stay in the research log.
- On the NBA site, we asked for one file for each of 904 days in six seasons. 781 of them exist, and all fit the two delays. In the old data, 37 of 48 random decision times read a report that was not public yet. With the correction it is 0 of 48.

### What is measured

- **E10 only,** the model `history`, with the same inputs, trees, settings, and price fit as before. Nothing is tuned. The code of the model has not changed since the score of round 5 at `e316420`, apart from a comment. Only the data is new: `exp-20261231-injury2`, built by the code of commit `ee0277a`, all ten markets. It has the correct report times, and also reports that were not stored before. It is a new read of the database, so a small correction of a result or price since the first read is possible too. The return of the price alone uses no report. If it is more than one of its errors (0.52%) away from the old -0.43%, we look for another change in the data before we explain the score. Fitted on 2023-24, judged once on 2024-25. The mark is 2.5 errors. The trial, the score, and the second run use one commit of `dev`, which is written here with the result.
- **"The current model"** is the old player model, trained again on the same new data. So both sides read only public reports.
- **Printed next to it:** the old model, E12, and E15 on the new data, and the lead of E10 over E12 and E15. They are information. They change no decision, and a dropped experiment stays dropped, also if its new numbers look better.
- **The name of the data.** A first try, `exp-20261231-injury`, was started before all missing reports were stored. It is not used, and no number of it was seen.
- **E11 and E13 are not measured again.** More recipes on the same season give luck more chances.

### Checks before the score

1. The old reports are complete.
   - The backfill ended before the task that built the data started. Its output has one line for each season from 2020-21 to 2025-26, each with `failed 0`, and `errors 0` at the end. An exit code of 0 is not enough. One exception: `failed` may be above 0 if every listed error is of the kind `parse`, inside the limit of 1% below.
   - That does not show a refused download. The NBA site answers 403 for a file that does not exist, and we cannot tell this from a refusal. Then the backfill takes an older report without an error. The number of props does not show it either.
   - So a query that only reads the database lists, for each decision point of the seasons 2020-21 to 2024-25, every newer report that was public and is not stored. We ask the NBA site for these files again: all of them for 2023-24 and 2024-25, and 40 drawn with seed 1 for each earlier season, or all if there are fewer. **None of them may exist.** If one does, the check fails. A timeout or any answer other than 200, 403, or 404 means that we ask again.
   - We could be refused too. So after every ten of these requests, and at the start and the end, the same machine asks for a file that is known to exist. Each of these must answer 200. If one does not, the check has not been done and is repeated.
   - No other backfill runs between the start of the build and the query.
   - For the seasons before 2023-24 the check is weak: if 5% of the gaps were refusals, 40 files find one in about 87% of cases, and if 1%, in about 33%. These seasons only feed the fit.
   - The query also counts decision points whose report could not be parsed. If these are more than 1% in 2023-24 or in 2024-25, the check fails.
2. The data names commit `ee0277a` in all ten markets.
3. The trial prints the number of props for each market and season. The old data had 457,413 in 2024-25, added over the ten markets. If the new sum is more than 1% away, or any market in either season is more than 2% away from its number in run 52936610120, the score does not run until we know why. This check uses no result.
4. On made-up results, with seed 1 as before, E10 must not pass level 1. If it passes, the score does not run until a test has found the error. We do not draw again.

If check 1 or 2 fails, or check 3 finds a fault in the data, the score does not run. The data is built again, and its new name is written here before the score. If the checks cannot be passed at all, E10 is not measured. Then there is no new round and no request for an exam, and the user decides.

### Decision

- **E10 stands** when it passes levels 1 and 2, its weight is above zero, and it passes every self-check of `model-research-rounds.md`. Then it stays the base, and the doubt about reports of the future ends.
- **While a result that is too good is not explained,** an E10 that passes the levels with a weight above zero neither stands nor falls. Until then there is no new round and no request for an exam. If a test finds a leak, E10 falls. An E10 that fails a level or the weight falls at once.
- **E10 falls** in every other case. Then we withdraw the claim that it beats the price and the old model. No kept recipe is left, and the old player model is what a new recipe must beat.
- **Two failures with the same reason.** E12 and E15 failed with the reason of E10. That rule limits new recipes. It does not make this measurement fall.
- **The printed word** `stands` or `falls` looks only at the levels and the weight. It is not final before the self-checks.
- **The clean injury clock.** Level 1 still asks for a gain above zero on props with a decision time in the second half of the hour. In the new data these props have no special meaning. We keep the condition, because that is the harder way to pass.
- **The stop rule.** This measurement is not a round.
  - If E10 stands, the count of rounds in a row that kept nothing stays at 2 of 3.
  - If E10 falls, the stop rule is met and the work stops. The count started again in round 3 only because that round kept E10 and E11. Without them, five rounds in a row kept nothing. E11 read the same reports of the future, so its old score does not hold either, and we do not measure it again to save the count. This is the harder of two readings. Only the user can decide to go on after that.

### Self-checks

- A second run gives the same numbers. If not, E10 falls. A further rerun needs a bug that a test proves.
- A return above +5%, or a gain more than 5 times that of the old model, is a leak until a test shows that it is not. The gain of the old model is the one printed on the new data. If it is zero or below, every gain of E10 above zero counts as too good.
- Made-up results: check 4 above.
- Known in time: `test_injury_report_timing.py` for the reports, and `test_player_model.py` for the history.

### The mock exam

- E10 meets the conditions when it stands.
- In round 4 we registered that E10 is not recommended for the exam if E12 fails, and E12 failed. That entry gave no reason. We read it as a result of the doubt about the report times, which the corrected data removes. So this rule replaces it, openly, and it is the easier of two readings. The agent will say this when it recommends the exam. The user decides.
- The agent recommends the mock exam only when E10 also passes level 3. If it passes only levels 1 and 2, the agent gives the calculated chance to pass, in the way of round 4, and does not recommend it. The user decides in both cases.

### Injury reports in new recipes

The rule "no other model with the injury report before the stored times are corrected" ends with the new data, whatever the score is. The registration of E15 also said that the next round cannot read the report "whatever the score shows". The more exact words after it limit this to "until its stored times are corrected", and they hold. The stored times stay the same, but every reader now corrects them, which does the same. The rule about the long history stays: E12 and E15 failed with that reason, so a next round takes another reason, or tests the reason itself in 2023-24.

### What we expect

- The lead of E10 over E15 was 0.000127, almost all of it on props that could read a report of the future. If all of that was a leak, E10 falls to about the level of E15 (2.0 errors), and fails.
- The old gain was 2.7 errors and the mark is 2.5. So a small loss is enough to fail, also when most of the lead was real. If it falls, we cannot say that E10 is useless. We can only say that it is not shown.
- The difference between the old and the new score has no printed error, because the two runs use different data. We describe it and do not test it.

### What this cannot see

- 2024-25 has been looked at for 14 experiments, and E10 was chosen there out of the first ten. E11 had a slightly larger gain, and E10 was simpler. This measurement removes the bug. It does not remove that luck. Only the mock exam and the final exam can.
- The printed errors may be 7% to 20% too small, as written for E10 in round 3. With a mark of 2.5 this matters.
- In the night of 2021-11-07 one report can still be read up to 29 minutes early. It touches no result that is judged.

### The query of check 1

It runs with the image of commit `ee0277a`.

```python
import os, random
from collections import Counter, defaultdict
from datetime import date
from dispatcher.snapshot_task import connect
from ingest.injury_backfill import load_game_tips, snapshot_needs
from ingest.injury_reports import candidate_slots, injury_report_filename

S = ["2020-21", "2021-22", "2022-23", "2023-24", "2024-25"]
c = connect(os.environ)
c.execute("SET TRANSACTION READ ONLY")
have = {
    r["url"].rsplit("/", 1)[-1]: r["parse_status"]
    for r in c.execute("SELECT url,parse_status FROM injury_reports")
}
n = defaultdict(Counter)
gaps = defaultdict(set)
for x in snapshot_needs(load_game_tips(c, S), on=date.today(), seasons=S):
    k = n[x.season]
    k["points"] += 1
    older = []
    for s in candidate_slots(x.target_utc):
        f = injury_report_filename(s)
        if f in have:
            k["older" if older else "newest"] += 1
            k["unreadable"] += have[f] not in ("ok", "empty_valid")
            break
        older.append(f[14:-4])
    else:
        k["none"] += 1
    gaps[x.season].update(older)
for s in S:
    k = n[s]
    g = sorted(gaps[s])
    print(
        "check",
        s,
        *(f"{a}={k[a]}" for a in ("points", "newest", "older", "none", "unreadable")),
        f"gaps={len(g)}",
    )
    g = g if s > "2023" else sorted(random.Random(1).sample(g, min(40, len(g))))
    for i in range(0, len(g), 6):
        print("gap", s, *g[i : i + 6])
print("CHECK DONE")
```

## The data is ready, and two cases named (2027-01-01)

Written before the trial and before the score. No result from the new data was seen.

### Check 1 passed

- The backfill ended at 09:47 UTC on 2027-01-01. Every season from 2020-21 to 2026-27 has `failed 0`, and the last line is `DONE rc 0 errors 0`. The task that built `exp-20261231-injury2` started at 10:31 UTC, after it. All ten markets are written, with 533,100 rows each.
- The query ran at 08:31 UTC, before the build. The same backfill was still running then, but it goes in order of time and had passed the five seasons of the query: the counts of the query are the same as those in its last lines. The agent asked for no other backfill, and the owner reported none. The list of tasks was not read.

| Season | Decision points | Newest public report stored | An older one used | None | Cannot be parsed | Reports not stored |
|---|---|---|---|---|---|---|
| 2020-21 | 4,684 | 1,114 | 3,570 | 0 | 0 | 3,697 |
| 2021-22 | 5,292 | 5,291 | 1 | 0 | 0 | 1 |
| 2022-23 | 5,236 | 5,236 | 0 | 0 | 0 | 0 |
| 2023-24 | 5,276 | 5,271 | 0 | 5 | 0 | 34 |
| 2024-25 | 5,284 | 5,278 | 6 | 0 | 0 | 1 |

- We asked the NBA site again for 76 of the files that are not stored: 40 drawn for 2020-21, and all of the other seasons. None of the 76 exists. For 2020-21 this is a sample of 40 out of 3,697, and the season only feeds the fit. All 9 requests for a file that is known to exist answered 200.

Checks 2, 3, and 4 come from the trial.

### Two cases that the rules did not name

- **The return of the price alone moves** by more than 0.52% from -0.43%. A move alone changes the decision in neither direction, and every self-check still applies. A printed `falls` holds at once. A printed `stands` is not final until the reason is written here, and until then there is no new round and no request for an exam. If a test proves a bug in the data, the score stays in the log but does not count, and the data is built and scored again.
- **The number of props moves** by more than the limit of check 3, and the reason is not a fault in the data. Then the reason is written here before the score, shown by a count that uses no result. Without a reason there is no score. The trial runs again on that commit, with the same seed, and must pass check 4. This does not clear a check 4 that failed.

## E10 on corrected data: result (2027-01-01)

Drawn trial: run 53188012003. Score: run 53192392771. Second run: 53196225417, with the same numbers in every line with data or scores. All at commit `327ef71` with data `exp-20261231-injury2`.

Gains and leads are in log loss, ± one standard error. In brackets is the number of errors. Fitted on 2023-24, judged on 2024-25, 457,413 props.

| | Gain over the price | Lead over the old model | Return |
|---|---|---|---|
| **E10**, newest public report | +0.000417 ± 0.000174 (2.4) | +0.000268 ± 0.000107 (2.5) | +1.09% ± 0.58% (1.9) |
| E10 on the old data, run 52936610120 | +0.000461 ± 0.000173 (2.7) | +0.000294 ± 0.000106 (2.8) | +1.22% ± 0.57% (2.1) |
| E15, earlier reports | +0.000327 ± 0.000165 (2.0) | +0.000178 ± 0.000099 (1.8) | +0.88% ± 0.58% |
| E12, no report | +0.000173 ± 0.000163 (1.1) | +0.000024 ± 0.000102 (0.2) | +0.41% ± 0.58% |
| Old model | +0.000149 ± 0.000096 (1.6) | | +0.13% ± 0.56% |

| Lead of E10 | |
|---|---|
| Over E12 | +0.000244 ± 0.000069 (3.5) |
| Over E15 | +0.000091 ± 0.000034 (2.7) |
| Over the old model, clean injury clock | +0.000052 ± 0.000183 (0.3) |

The price alone returns -0.43% ± 0.52%.

**Checks before the score.** All four passed. Check 2: the ten markets name commit `ee0277a`. Check 3: every market has the same number of props as in run 52936610120, in both seasons. Check 4: on made-up results E10 failed level 1, as it must.

**Decision, as registered**

- **E10 falls.** Its gain is 2.4 errors and the mark is 2.5, so it fails level 1, and with it levels 2 and 3. Its weight is above zero (+0.323).
- We withdraw the claim that E10 beats the price and the old model. No kept recipe is left.
- **The stop rule is met. The work stops.** Mock exams used: 0 of 3. Only the user can decide to go on.

**What we learned**

- **Most of the old gain is still there.** It went from +0.000461 to +0.000417. We expected a fall to the level of E15 if the lead over it was all a leak. It did not fall that far. This difference has no error and is no test.
- **The result is close to the mark, and it still fails.** It does not show that E10 is useless. It shows that one season cannot tell this gain from luck.
- **The newest public report seems to help the model.** E10 leads E12 by 3.5 errors and E15 by 2.7. The errors may be 7% to 20% too small, and then the second number is below the mark. No report of the future is left that can explain this. These are leads over our own models, printed as information. They are not a proven gain over the price, and they change no decision.
- **Nothing else in the data seems to have moved.** The return of the price alone and the gain and return of E12, which reads no report, are the same as before.

## The work stops: which data is missing (2027-01-01)

The stop rule asks for this report instead of more models on the same data.

1. **More seasons with prices that no model has seen.** This is the largest gap. If the true gain is the one that we measured, one season passes the mark of 2.5 in about 46% of cases, two in about 81%, and three in about 95% (calculated, with errors that shrink with the square root of the number of seasons). The true gain is more likely smaller, because E10 was picked from many, so these numbers are too good. They cover only the mark for the gain. An exam also asks for the return, so to pass one is less likely. Only time adds seasons. 2025-26 and 2026-27 are kept for the exams.
2. **News with the time when it became public.** The injury report is the only news that we read, and the newest one seems to help. We do not store expected starters, limits on minutes, or late news from reporters. Starters are stored only from 2025-26, and only after a game begins, so no model can use them before a game. Whether such news helps is a guess until it is measured.
3. **Prices close to the news.** We store prices at only four decision times for each game, and one opening price for each bookmaker. So we cannot see how long a price stays wrong after news, or if a bet at that price was possible. This is where a model that reads news would earn its return.

**For points 2 and 3** the past may not be for sale with a true time. Data that we do not store today is then lost. So the first step that we recommend is to store them from now on, and not to build a new model. This needs new data and a change of `infra/`, and the user decides both. The cost is not known yet.

The work goes on in `model-research-log-6.md`, because of the limit of 20 KB for a text file.
