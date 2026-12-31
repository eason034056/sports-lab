# Model research log, part 3

This goes on from `model-research-log-2.md`. The same rules hold: every experiment is listed, including the failures. Add entries only. Do not edit or delete old ones. A gain, an error, and the mark mean the same as in the first part.

## Additions to the plan of round 4 (2026-12-31)

Written in pull request 120 before the run, and copied here after it.

- **Mock exam.** `own_spread` and `points` still read the injury report. So if one of them passes in 2024-25, the agent does not recommend it for the mock exam. A version without the report has to be registered and pass first. E12 can be recommended if it passes.
- **Question 1 "not clear".** Then `no_reports` is not registered, E10 stays the base, and the agent recommends no mock exam with it.
- **"If nothing qualifies"** is about question 2 only.
- **Question 1 has no condition in forward and mixed.** This is on purpose. It asks where the lead comes from, not which recipe is better.
- **`points`.** In 2023-24 `pr` did not show the pattern: its lead in blocks was +0.000376 (2.0 errors). `pr` is in the group only because it holds points.
- **`own_spread`.** The second model learns absolute misses on the rows that E10 was fitted on, so they are too small. The lowest expected miss is 0.1 times the mean. The divisor is now an absolute miss and not a spread, so the balance between markets changes too. A lead can come from that and not only from the players.

## Round 4: result of the diagnosis (2026-12-31)

All numbers are from held-out dates of 2023-24, except the weights. Run 52875535435 at commit `57e9ab6`, data `exp-20261229`, all ten markets. No result of 2024-25 was used.

### Question 1: the lead of E10 does not need the injury report

| Lead over the old model, in errors | Blocks | Mixed | Forward |
|---|---|---|---|
| E10, all props | +0.000422 (4.7) | +0.000436 (4.8) | +0.000453 (4.8) |
| `no_reports`, all props | +0.000306 (3.5) | +0.000328 (3.8) | +0.000313 (3.1) |
| `no_reports`, clean injury clock | +0.000193 (1.1) | +0.000209 (1.2) | +0.000252 (1.3) |
| `no_reports`, other props | +0.000359 (3.3) | +0.000384 (3.6) | +0.000343 (2.7) |

- By the rule the answer is "no leak needed": both marks of 2 errors are met in blocks. So we register `no_reports` as E12.
- It keeps about 70% of the lead of E10. It is behind E10 by 0.000117 (1.7 errors) in blocks. The loss is about the same with a clean clock (0.000134) and on the other props (0.000108). A leak would make the loss larger on the other props. We do not see that.
- With and without the report the lead is smaller with a clean clock. So the report does not cause this difference. We do not know what does. The clean clock depends on the minute of the tip, so it picks other games.

### Question 2: `own_spread` meets the rule, `points` does not

| Lead over E10, in errors | Blocks | Mixed | Forward | Blocks, clean injury clock | Weights | Meets the rule |
|---|---|---|---|---|---|---|
| `own_spread` | +0.000084 (2.5) | +0.000088 (2.7) | +0.000108 (3.1) | +0.000085 (1.2) | `own_gap` +0.269 | Yes |
| `points` | +0.000050 (1.4) | +0.000057 (1.6) | +0.000038 (0.9) | +0.000032 (0.5) | `gap` +0.415, `points_gap` -0.188 | No |

- `own_spread` helps most in `blk` and `ast`, and is worse than E10 in `pts`, `pr`, `pa`, and `pra`. This fits the warning above: a part of the lead can come from the balance between markets.
- `points` is dropped.

## Round 4: one more test before the registration (2026-12-31)

Written before its numbers were seen. Only a recipe without the injury report may go to the mock exam. So we test the combination of the two results above now, and not after a score on 2024-25.

- **`clean_own_spread`** is `no_reports`, with its gap divided by the expected miss of `no_reports`. The model of the misses does not read the report either.
- **Rule.** It is registered as E14 when its lead over `no_reports` is at least 2 errors in blocks, at least 1 error in forward, and above zero in mixed, all on the group `all`; above zero in blocks with a clean injury clock; and when its weight is above zero.
- E12 (`no_reports`) and E13 (`own_spread`) are registered whatever this test shows. All registered experiments are scored in one run. That is at most three, as the rules allow.
- If E14 does not qualify, round 4 tests nothing more before the score.

### Additions before the extra test (2026-12-31)

Written in pull request 121 before the run, and copied here after it.

- **Correction about the leak.** "A leak would make the loss larger on the other props. We do not see that" is true in blocks and mixed only. In forward the loss is 0.000113 with a clean clock and 0.000153 on the other props. All errors are about 0.0001, so this comparison cannot decide anything. The answer to question 1 does not depend on it.
- **The difference between a clean clock and other props may be noise.** For `no_reports` in blocks it is about 0.00017, with an error of about 0.0002.
- **The lead of `own_spread` is in two markets.** In blocks about 98% of it comes from `blk` and `ast`. The other eight add up to about zero.
- **`clean_own_spread` is an extra test.** The plan of round 4 did not have it. Both parts were already seen to do well on the same dates. So it will probably meet the rule, and its lead will look a little too high.
- **The rule.** Data `exp-20261229`, all ten markets, the same three splits. The printed lead is divided by the printed error and not rounded. In either case round 4 tests nothing more before the score.

## Round 4: result of the extra test (2026-12-31)

Run 52880808352 at commit `be57554`. Held-out dates of 2023-24, except the weight.

| `clean_own_spread` | Blocks | Mixed | Forward | Blocks, clean injury clock | Weight |
|---|---|---|---|---|---|
| Lead over `no_reports` | +0.000081 (2.6) | +0.000075 (2.5) | +0.000104 (3.1) | +0.000066 (1.1) | +0.239 |
| Lead over the old model | +0.000387 (4.0) | +0.000403 (4.2) | +0.000417 (4.0) | +0.000259 (1.4) | |
| Lead over E10 | -0.000035 (-0.5) | -0.000034 (-0.5) | -0.000036 (-0.4) | -0.000068 (-0.5) | |

- It meets the rule. So we register it as E14.
- It is about as good as E10, but never reads the injury report.
- As before, `blk` and `ast` gain most. In `pts`, `pr`, `pa`, and `pra` it is worse than `no_reports`.

## Round 4: E12, E13, and E14 (2026-12-31)

| | Recipe | The change |
|---|---|---|
| **E12** | `no_reports` | E10 without the ten inputs from the injury report |
| **E13** | `own_spread` | E10, with the gap divided by the expected miss of this player and game |
| **E14** | `clean_own_spread` | E12, with the gap divided by the expected miss of this player and game. The model of the misses does not read the report either |

- **Why the bookmakers would be wrong.** For E12 the reason is that of E10. For E13 and E14 the bookmakers are not more wrong than before. We read our own prediction better: a gap of 2 points means more for a player who is easy to predict.
- **Code.** `predict_players` and `expected_misses` in `packages/backtest/src/backtest/player_model.py` at commit `be57554`. E13 uses the model `history`, E12 and E14 use `history_no_reports`. For each season they are fitted on all seasons before it. E12 uses `fit_price_model` of `edge.py`. E13 and E14 use `fit_terms` of `signals.py` with one term, the gap over the expected miss.
- **Region, fit, and score.** All props, all ten markets, data `exp-20261229`. The price and the weight are fitted on 2023-24, and judged once on 2024-25, all three in one run. The mark is 2.5 errors.
- **Levels.** Levels 1, 2, and 3 of the locked list. "The current model" in level 2 is the old player model for all three, as for E10. The lead over E10 is printed too.
- **What else must be true if the reasons are right.**
  1. All weights are above zero.
  2. The lead of E12 over the old model is above zero in at least 6 of 10 markets.
  3. E13 leads E10, and E14 leads E12. The second one is the difference of their printed gains.
- **Two separate decisions.**
  - **Keep.** An experiment is kept when it passes levels 1 and 2, has a weight above zero, leads E10 by more than 2.5 errors, and passes every self-check. Only this counts as "kept something" for the stop rule. A kept one is the base of the next round. If two or three are kept, the one with the largest gain is the base, without a tie rule. If none is kept, E10 stays the base.
  - **Exam.** E12 or E14 meets the conditions of the mock exam when it passes levels 1 and 2, has a weight above zero, and passes every self-check. One that fails a self-check is removed before the pick. If none is left, the agent does not ask for an exam. E13 never meets them, because it reads the injury report. If both E12 and E14 do, the ranking of the locked list picks one: level 3 first, then the largest gain. A lead of 2.5 errors or less between the two is a tie. Then E12 wins, because it is simpler.
- **What the agent tells the user.** If the picked recipe also passes level 3, the agent recommends the mock exam. If it passes only levels 1 and 2, the agent gives the calculated chance to pass and does not recommend it. As for E10, the chance uses only the return of 2024-25 with the same error, and a normal distribution around it. The true chance is lower, because the exam also asks for the gain. The user decides in both cases.
- **Known in time.** `test_player_model.py` shows that a changed later result changes no prediction and no expected miss, and that the model without the report ignores all ten inputs.
- **Checks before the score.** On made-up results, none may pass level 1. The draw is that of E9 to E11, with seed 1. If one passes, the score does not run until a test has found the error. We do not draw again.
- **Self-checks after the score.** The same numbers in a second run. A total return above +5%, or a gain more than 5 times that of the old model, counts as a leak until a test shows that it is not. A rerun for any other reason needs a bug that a test proves.
- **A result to look at.** The lead over the old model with a clean injury clock, with its error. It was small for E10 in 2024-25. It changes no decision.
- **What would end these ideas.** The rules for "Keep" and "Exam" come first in every case. This point only says what we do not build on in later rounds.
  - **The expected miss (E13, E14).** We try no other form of it, whatever the score shows. If E13 does not lead E10 or E14 does not lead E12, with a value above zero, we also write that the reason is not supported.
  - **The long history without the report (E12).** If E12 fails level 2, the idea ends as a recipe for the exam. Then E10 is not recommended for the mock exam either.
- **A warning.** After this, 13 experiments have been judged on 2024-25. The errors may be 7% to 20% too small, as written for E10. Inside 2023-24 the lead of E13 over E10 was +0.000084 with an error of 0.000033. If both are the same in 2024-25, it passes 2.5 errors about half of the time, and less if the lead shrinks. E12 and E14 were not ahead of E10 in 2023-24, so they will most likely not be kept. They are here for the mock exam.

### More exact words, before the score of round 4 (2026-12-31)

- **Tie rule for the exam.** As in the locked list, the ranking first keeps only those that pass the highest level. A lead of 2.5 errors or less is a tie only between those. So a recipe that passes level 3 is always picked before one that passes only level 2.

## Round 4: result (2026-12-31)

Drawn trial: run 52887597992. Score: run 52893742163. Second run: 52902955124, with the same numbers in all 42 lines. All at commit `df5ce4a` with data `exp-20261229`. In the trial all three failed level 1, as they must.

Gains and leads are in log loss, ± one standard error. Fitted on 2023-24, judged on 2024-25.

| | Weight | Gain over the price | Lead over the old model | Lead over E10 | Return | Levels | Result |
|---|---|---|---|---|---|---|---|
| **E12**, no injury report | +0.293 | +0.000173 ± 0.000163 (1.1) | +0.000006 ± 0.000102 (0.1) | -0.000288 ± 0.000075 (-3.8) | +0.41% ± 0.58% | none | drop |
| **E13**, expected miss | +0.269 | +0.000520 ± 0.000181 (2.9) | +0.000352 ± 0.000113 (3.1) | +0.000059 ± 0.000031 (1.9) | +1.18% ± 0.58% | 1 and 2 | drop |
| **E14**, both | +0.239 | +0.000180 ± 0.000172 (1.0) | +0.000013 ± 0.000111 (0.1) | -0.000281 ± 0.000086 (-3.3) | +0.41% ± 0.58% | none | drop |
| E10, reference | | +0.000461 ± 0.000173 (2.7) | +0.000294 ± 0.000106 (2.8) | | +1.22% ± 0.57% | | |
| Old model, reference | | +0.000168 ± 0.000103 (1.6) | | | +0.31% ± 0.56% | | |

The price alone returns -0.43% ± 0.52%. Both references repeat run 52860891493, and the weights repeat run 52880808352.

**Decisions, as registered**

- Nothing is kept. E13 passes levels 1 and 2, but its lead over E10 is 1.9 errors, not more than 2.5. E10 stays the base.
- No recipe meets the conditions of the mock exam. E12 fails level 2, so E10 is not recommended for it either. Mock exams used: 0 of 3.
- Rounds in a row that kept nothing: 1 of 3.

**What else had to be true**

1. All weights are above zero. True.
2. E12 leads the old model in at least 6 of 10 markets. False: 5 of 10.
3. E13 leads E10, and E14 leads E12. Both are above zero, but the second is only +0.000007. As registered, we try no other form of the expected miss.

**What we learned**

- **In 2024-25 we see no lead without the injury report.** Without the ten inputs the lead over the old model is +0.000006 with an error of 0.000102. The loss against E10 is 3.8 errors. In 2023-24 the same recipe kept a lead over the old model of 3.1 to 3.8 errors in the three splits. So that lead did not repeat in the next season.
- **The loss is mostly where the report can be from the future.** Calculated from the printed gains, leaving out the report costs 0.000068 with a clean injury clock and about 0.00040 on the other props. This is what a leak would look like.
- **It is not proof.** The run did not print an error for these two losses. Two reviewers scaled the printed error of 0.000075 by the number of props. Then the two losses differ by roughly 2 errors. In 2023-24 the loss was not larger on the other props in blocks and mixed, but it was in forward (0.000153 against 0.000113). All those errors were about 0.0001. Real news in the report would also give a loss.
- **With a clean injury clock** no recipe has a clear lead over the old model: E12 +0.000000 ± 0.000170, E13 +0.000148 ± 0.000189, E14 +0.000081 ± 0.000174.
- **Our earlier answer was too positive.** We wrote "no leak needed" after the diagnosis. That is true inside 2023-24 only. The keep of E10 in round 3 stands, because its rules were set before the score, but its lead in 2024-25 must be read with this doubt.
- **E12 ends as a recipe for the exam,** as registered.
- **The check for results that are too good** finds nothing. The highest return of the three is +1.18%, and the largest gain is 3.1 times that of the old model.
- **The gain differs by market.** It is above zero in all three for `stl`, `blk`, `fg3m`, `ast`, `reb`, and `ra`, and below zero in all three for `pr` and `pra`. This was seen in 2024-25, so it can not be the reason for a new experiment.

## Where the log goes on

Round 5 and everything after it are in `model-research-log-4.md`, because of the limit of 20 KB for a text file.
