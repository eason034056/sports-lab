# Model research log, part 2

This goes on from `model-research-log.md`, which holds rounds 1 and 2 and the plan of round 3. The same rules hold: every experiment is listed, including the failures. Add entries only. Do not edit or delete old ones. A gain, an error, and the mark mean the same as there.

## Additions to the plan of round 3 (2026-12-30)

Written in the pull request of the diagnosis before the run, and copied here after it.

- The rule counts only for a run with data `exp-20261229` and all ten markets.
- Any later idea in round 3 must meet the same rule, and every try goes into this log.
- The reason to remove the three counts is the test inside 2023-24: with 82 added to them, the gain of the trees fell to -0.001656.
- "All seasons" means since 2020-21. So a veteran looks like a new player in the first stored season.

## Round 3: diagnosis and registration (2026-12-30)

All numbers here are from held-out dates of 2023-24. Run 52842968393 at commit `6dc8888`, data `exp-20261229`, all ten markets. No result of 2024-25 was used.

### Diagnosis

A number is the lead over the current model, with its errors in brackets.

| Player model | Blocks | Mixed | Forward | Blocks, clean injury clock | Weight | Meets the rule |
|---|---|---|---|---|---|---|
| `more_trees` | +0.000030 (0.6) | +0.000048 (1.0) | +0.000031 (0.7) | +0.000018 (0.3) | +0.217 ± 0.037 | No |
| `history` | +0.000422 (4.7) | +0.000436 (4.8) | +0.000453 (4.8) | +0.000327 (2.0) | +0.328 ± 0.040 | Yes |
| `history_by_minute` | +0.000423 (4.1) | +0.000435 (4.3) | +0.000483 (4.8) | +0.000282 (1.5) | +0.329 ± 0.040 | Yes |
| `both` | +0.000448 (4.5) | +0.000460 (4.7) | +0.000495 (5.0) | +0.000324 (1.8) | +0.339 ± 0.041 | Yes |
| Current model | | | | | +0.208 ± 0.038 | |

- In blocks the gain over the price is +0.000342 ± 0.000131 for the current model, +0.000764 for `history`, and +0.000789 for `both`. The bets return +1.9% ± 0.6%, +2.7% ± 0.6%, and +2.9% ± 0.6%.
- The new trees alone add nothing that we can see. The long history does.
- The lead of `history` and `both` is above zero in 9 of 10 markets or more. It is near zero in `pts`, `pa`, and `pra`, and largest in `stl` and `fg3m`.
- No number triggers the check for a leak: no total return is above +5%, and no gain is more than 5 times that of the current model.
- By the rule we register exactly two: `both`, which has the largest lead in blocks, and `history`, the simplest of the others.

### E10 and E11: a long history of each player

- **E10** uses the player model `history`. **E11** uses `both`, the average of `history` and `history_by_minute`.
- **Why the bookmakers would be wrong.** A line and its price react to the last games of a player. For stats with few events per game, such as steals and three-pointers, a few games are mostly luck. A longer record says more about what the player usually does. If a bookmaker leans too much on recent games, the price is wrong when recent games and the long record disagree.
- **The change.** Only the prediction in the current model is replaced. The rest stays: the price of each market, and one weight for the gap between prediction and line. The prediction comes from `predict_players` in `packages/backtest/src/backtest/player_model.py` at commit `6dc8888`. Its settings do not change. For each season it is fitted on all seasons before it.
- **Region.** All props. Both apply to all ten markets.
- **Fit and score.** Data `exp-20261229`. The price and the weight are fitted on 2023-24, and judged once on 2024-25. Levels 1, 2, and 3 of the locked list, with the mark of 2.5 errors.
- **What else must be true if the reason is right.**
  1. The weight is above zero.
  2. The lead over the current model is above zero in at least 6 of the 10 markets of 2024-25.
  3. The prediction is closer to the result than that of the current model. On the priced props of 2024-25, the mean of the squared misses is smaller in at least 6 of the 10 markets.
- **Checks before the score.** Tests show that a later result does not change an input. On made-up results, neither may pass level 1. The draw is the one of E9, with seed 1: one draw per player, game, and market, from the posted probability. The predictions stay as they are, because they never read the drawn results. If one passes, the score does not run until a test has found the error. We do not draw again.
- **Decision.** For each one: keep it if it passes level 2 and its weight is above zero. In every other case, drop it. Points 2 and 3 do not change this. If one of them is not true, we write that the reason is not supported.
- **If both are kept,** the ranking rule of the locked list picks one: level 3 first, then the largest gain. If the lead of the first over the second is not above 2.5 errors, it is a tie, and E10 wins because it is simpler.
- **Self-checks after the score.** The same numbers in a second run. A return above +5% in total, or a gain more than 5 times that of the current model, counts as a leak until a test shows that it is not. A rerun for any other reason needs a bug that a test proves.
- **What would end this idea.** Both are dropped. Then we do not try other half-lives or tree settings.
- **What a pass means.** The kept recipe is frozen, and we ask the user for the mock exam. No one bets before the exams.

### For the stop rule

If both are dropped, this is the third round in a row that keeps nothing, and the work stops.

### Additions before the score of E10 and E11 (2026-12-30)

- **The weights in the table** are fitted on all of 2023-24. All other numbers there are from held-out dates.
- **Markets.** "Near zero in `pts`, `pa`, and `pra`" is about blocks. In forward, `pts` and `pra` have a lead of about +0.0003, with 1.5 to 1.8 errors.
- **Check for a leak.** No total triggers it. Some single groups do: bets in `stl` return up to +5.3% in mixed, January 2024 up to +6.4%, and June 2024 up to +12.3% on few props. In December, and in `pa` in forward, the gain is more than 5 times that of the current model, because that one is near zero. The current model also returns +5.2% in January in mixed. With so many groups a few such values can be noise.
- **What changes against the current model.** Three things at once: the long history, the new trees, and no counts of past games. `more_trees` has only the last two, and its lead is +0.000030 (0.6 errors).
- **The reason is not tested closely.** The three points would hold for any better prediction. If they are true, we know that a long history helps. We do not know that the bookmakers lean too much on recent games. The squared misses were not measured in 2023-24.
- **Not the input of E9.** The history does not read a line or a past miss of a line.
- **A warning.** These two are the best of several tries, so their lead in 2024-25 will probably be smaller. With a clean injury clock the lead has only 1.8 to 2.0 errors.
- **What the score prints.** For each experiment: the weight, the levels, the decision, and in every market the gain, the lead, the return, and the squared misses of both predictions.

### More exact words, before the score (2026-12-30)

- **Tie rule.** As in the locked list, the ranking first keeps only those that pass the highest level. The tie rule applies between those.
- **Fit.** The spread of each market is worked out again from the misses of the new prediction in 2023-24, by `fit_price_model`. The price and the weight are fitted again too. The diagnosis did the same.
- **E11 changes one more thing.** Half of its prediction comes from a model of minutes times output per minute.
- **The reason is an assumption.** We did not measure that a line reacts too much to the last games. It is related to "lines follow too fast" in the result of round 2, but the input is different.
- **June 2024.** The return up to +12.3% is for E10 and E11. The current model returns up to +13.9% in June, so this is not a sign of the new inputs.

## Round 3: result (2026-12-30)

- **Data:** `exp-20261229`. Fitted on 2023-24, judged on 2024-25.
- **Code:** `dev` at commit `ef9ce9d`. Trial on made-up results: run 52854181014. Score: run 52860891493.
- **Result:** E10 and E11 both pass levels 1 and 2 and fail level 3. Both are kept. They tie, so E10 is the best recipe. Mock exams used: 0 of 3.

| | E10, `history` | E11, `both` | Current model |
|---|---|---|---|
| Weight | +0.328 ± 0.040 | +0.339 ± 0.041 | Not printed |
| Gain over the price | +0.000461 ± 0.000173 (2.7 errors) | +0.000480 ± 0.000178 (2.7) | +0.000168 ± 0.000103 (1.6) |
| Gain, clean injury clock | +0.000328 ± 0.000286 | +0.000337 ± 0.000292 | +0.000260 ± 0.000190 |
| Lead over the current model | +0.000294 ± 0.000106 (2.8) | +0.000312 ± 0.000113 (2.8) | |
| Lead, clean injury clock (calculated) | +0.000068 | +0.000077 | |
| Lead, all other props (calculated) | About +0.00041 | About +0.00043 | |
| Return of the bets | +1.22% ± 0.57% (2.1) | +1.41% ± 0.59% (2.4) | +0.31% ± 0.56% |
| Return, price alone | -0.43% ± 0.52% | -0.43% ± 0.52% | -0.43% ± 0.52% |
| Markets with a gain above zero | 9 of 10 | 10 of 10 | |
| Levels 1, 2, 3 | Pass, pass, fail | Pass, pass, fail | |

The two calculated rows are the difference of the printed gains. The run did not print their errors.

### A warning about the injury clock

- About 92% of the lead comes from props without a clean injury clock. There the stored injury report can be up to 30 minutes from the future. So a part of the lead can be a leak. We can not exclude it.
- Both player models read the same injury inputs, so a leak would help both. It helps the new one more only if the new one uses it better. In 2023-24 `more_trees`, with the same injury inputs and stronger trees, had almost no lead (0.6 errors). In 2024-25 the current model gains less on the other props (about +0.00012, calculated) than with a clean clock (+0.00026). Both speak against a leak, but they are no proof.
- With a clean clock the lead of E10 fell to about a fifth of the one inside 2023-24 (+0.000327 to +0.000068). The total lead kept about 70%.
- Level 2 looks at all props, so the registered decision stands. But the agent does not recommend a mock exam with E10 before a test has answered this question.

### What else had to be true

1. The weight is above zero for both. True.
2. The lead is above zero in 9 of 10 markets for both. `pra` is below. True.
3. The squared misses are smaller than those of the current model in 10 of 10 markets for both. True.

As written before the score, this shows that a long history helps. It does not show that the bookmakers lean too much on recent games.

### Self-checks

- **Made-up results.** Neither passes level 1. The gains are -0.000007 ± 0.000006 and -0.000006 ± 0.000006.
- **Known in time.** The tests in `test_player_model.py` change later results, and no earlier input changes. The new inputs use only games at least two days old. The reviewers also changed every result of 2024-25 in made-up data, and the weights did not change. This is about the new inputs only. The injury inputs are old ones, see the warning above.
- **Too good means a leak.** The total return is below +5%, and the gain is 2.7 and 2.9 times that of the current model, below the mark of 5. One single market is above +5%: `blk` returns +6.5% ± 2.0% on about 6,900 bets. The rule is about totals, so this triggers nothing, but it is the first place to look if a later test fails.
- **Same inputs, same score.** Run 52865771487 repeated the score at the same commit. All 58 lines with data and scores are the same.

### What we learned

- This is the first time that a recipe passes. The passes are narrow: 2.7 and 2.8 errors, with a mark of 2.5.
- The errors may be a little too small. They treat dates as independent, but the new prediction leans the same way on a player all season. A reviewer simulated this. If the bookmakers' mistakes on a player also last, the true error was 7% to 20% larger. With 7% more, the gain of E10 is at 2.5 errors. The size in the real data is not known.
- Ten experiments have now been judged on 2024-25: E1 to E7 and E9 to E11. The best of ten looks a little too good.
- The gain is about 60% of the one inside 2023-24, and the lead about 70%. We expected it to be smaller.
- The gain is largest in markets with few events per game: `blk`, `stl`, `ast`. It is near zero in `pr` and `pra`. This breakdown is of 2024-25, so it is not a reason for a new experiment.
- With a clean injury clock the gain is above zero but only 1.1 (E10) and 1.2 errors (E11).
- That the long history helps, and not only the new trees or the missing counts, was shown in 2023-24. The score run did not print `more_trees` for 2024-25.

### What follows

- E10 is frozen as the new best recipe: the player model `history` at commit `6dc8888`, one price per market, and one weight for the gap. The next round starts from it and counts its lead over it.
- This round kept something. So the count of rounds in a row that keep nothing starts again at zero.
- **A change of plan.** The registration says that we ask the user for the mock exam after a pass. We recommend to wait, for two reasons. First, the question about the injury clock is open. Second, the exam also needs a return above 2.5 errors in one season. If the true return is the one measured here, with the same error, E10 would pass that part about 36% of the time (calculated, not measured), and probably less. The user decides.
- **The cost of waiting.** Each new round scores 2024-25 again, so the best recipe looks a little better by luck each time.
- **First step of round 4.** Inside 2023-24, compare E10 with the same recipe without any injury input. This shows how much of the lead needs them.
- **No one bets.** Level 3 failed, and no exam has run.

### Additions to the result of round 3 (2026-12-31)

- **Errors.** If the true error is 20% larger, the gain of E10 is at 2.2 errors and its lead at 2.3. Then E10 would fail levels 1 and 2.
- **The drop with a clean clock may be noise.** The clean lead inside 2023-24 already had an error of 0.000166, and the score run printed none.
- **More that speaks against a leak.** Inside 2023-24 most of the lead stayed with a clean clock: +0.000327 against +0.000467 on the other props in blocks, and +0.000365 against +0.000496 in forward.
- **Markets.** The three largest gains are in `blk`, `stl`, and `ast`. "Few events per game" does not describe `ast` well, and `fg3m` has a smaller gain. So the result does not support that explanation.

## Round 4: plan of the diagnosis (2026-12-31)

Written before any number of this round was seen. Only 2023-24 is used, with data `exp-20261229` and all ten markets. The base is E10. The three ways to hold out dates are those of the earlier rounds.

### Question 1: does the lead of E10 need the injury report?

- **`no_reports`** is E10 without the ten inputs from the injury report. A report from the future cannot help it.
- **The answer is "no leak needed"** when, in blocks, its lead over the old model is at least 2 errors on all props and at least 2 errors on the props without a clean injury clock (`clock:late`).
- **Every other result is not clear.** The report also holds real, public news. So a smaller lead does not prove a leak.
- This is a test inside 2023-24. It does not explain why the clean lead was small in 2024-25.
- **If the answer is "no leak needed",** we register `no_reports` as E12 and score it once on 2024-25 against the old model, with levels 1, 2, and 3. If it passes levels 1 and 2 with a weight above zero, it replaces E10 as the recipe for a mock exam, because it cannot hold this leak. This does not count as "kept something" for the stop rule, unless it also leads E10 by more than 2.5 errors.

### Question 2: does one of these add to E10?

| Name | The change | Why the bookmakers would be wrong, or why we lose something today |
|---|---|---|
| `own_spread` | The gap between prediction and line is divided by the expected miss of this player and game, not by one spread per market. A second model of the same trees learns the misses of E10 on earlier seasons | A gap of 2 points means much for a player who always scores 8, and little for one who scores between 10 and 40. Today both get the same weight |
| `points` | A second weight for the gap in `pts`, `pr`, `pa`, and `pra` | Most bets are on points, so those lines should be the best. Then the same gap should count less there |

- **Where the ideas come from.** `points` follows from the diagnosis of round 3, where the lead was near zero in `pts`, `pa`, and `pra` in blocks. The score on 2024-25 showed something similar. We had seen it when we wrote this, so `points` is not fully independent of 2024-25.
- `own_spread` is a new form of the idea behind `chance` in round 2, which had no lead. If it fails, this is the second failure with the same reason, and we stop building on it.
- **Rule for registration.** All of these on the group `all`, unless another group is named: a lead over E10 of at least 2 errors in blocks, at least 1 error in forward, and above zero in mixed; a lead over E10 above zero in blocks with a clean injury clock; and weights with the expected sign, fitted on all of 2023-24. That is `own_gap` above zero, and for `points`, `gap` above zero and `points_gap` below zero.
- If both qualify, we register both. We do not register their combination in this round.
- **If nothing qualifies,** we may test other ideas in 2023-24 under the same rule. Every try goes into this log.

## Where the log goes on

The result of the diagnosis of round 4 and everything after it are in `model-research-log-3.md`, because of the same limit of 20 KB. The rule "add entries only" holds for all parts.
