# Model research log, part 4

This goes on from `model-research-log-3.md`. The same rules hold: every experiment is listed, including the failures. Add entries only. Do not edit or delete old ones. A gain, an error, and the mark mean the same as in the first part.

## Round 5: plan of the diagnosis (2026-12-31)

Written before any number of this round was seen. Only props and results of 2023-24 are judged, with data `exp-20261229` and all ten markets. The trees learn from the seasons before, as always. The base is E10. The three ways to hold out dates are those of the earlier rounds.

### Why

The stored time of an injury report is 30 minutes too early before 2025-12-22. E10 reads these reports, and in 2024-25 its lead went away without them. So we do not know if the lead came from real news or from reports of the future. A recipe for the exam must read the news without this doubt, or not at all.

### Two player models

| Name | The change to E10 | Why it could be better |
|---|---|---|
| `history_earlier_reports` | The ten inputs from the injury report come from the report of the decision time before | Bookmakers may follow news about injuries too slowly. Then news of some hours ago can still help |
| `history_monthly` | The same, and the trees are fitted again for each month. They also learn from this season, up to two days before the month starts | The way teams play and rest players can change from season to season. A model of the last seasons does not know this yet. So this could make our prediction better. It is not a new mistake of the bookmakers |

- **The decision time before** is 3 hours for 1 hour, 6 for 3, and 12 for 6. If that row is missing, it is the next earlier one. That report is at least two hours older, so an error of 30 minutes cannot matter. At 12 hours there is none, and the model reads the same as for a missing report.
- **Also with a clean injury clock.** At minute 30 the report that we read has its own printed time at exactly the decision time. It may have appeared some minutes later. Many games start at half past. We could not check how large this is, because our data does not hold the real time of publication. So we use the older report for every prop. This also means that "clean injury clock" in earlier entries is less sure than its name says.
- The rule is the same in the fit and in the prediction, and in every season.
- Settings, trees, and all other inputs are those of E10. Nothing is tuned.

### Rules for registration

All on the group `all`, unless another group is named. The weights are fitted on all of 2023-24. A lead "in errors" is the printed lead divided by the printed error, not rounded.

- **`history_earlier_reports`** is registered as E15 when its lead over the old model is at least 2 errors in blocks, at least 1 error in forward, and above zero in mixed; at least 2 errors in blocks on props without a clean clock (`clock:late`); when its lead over `history_no_reports` is above zero in blocks and in forward; and when its weight is above zero.
- **`history_monthly`** is registered as E16 when its lead over `history_earlier_reports` is at least 2 errors in blocks, at least 1 error in forward, and above zero in mixed; above zero in blocks with a clean injury clock; when its lead over the old model is at least 2 errors in blocks and at least 1 in forward; when its lead over `history_no_reports` is above zero in blocks and in forward; and when its weight is above zero. It can be registered without E15.
- **If the lead of `history_earlier_reports` over `history_no_reports` is not above zero in blocks or in forward,** we write that old news does not help in 2023-24 by itself. This does not stop E16, which has its own rule.
- **No other model with the injury report,** whatever the result, before the stored times are corrected. That needs new data, which the user must prepare. This holds from now on.
- **If one or both qualify,** nothing more is tested before the score of this round.
- **If none qualifies,** we may test other ideas in 2023-24. Each one needs its own written rule, merged before its run, with marks that are not lower than those above. Every try goes into this log.

### Warnings

- E12 had a lead of 3.5 errors in blocks here, and none in 2024-25. So a lead in 2023-24 is weak evidence.
- In blocks and mixed, a result of a held-out date can reach a later prediction through the history, and now also through the monthly fit. Forward does not have this problem. This changes no rule above. That is why forward has a mark of its own.
- An experiment that passes levels 1 and 2 can only be recommended for the mock exam when it also passes level 3, as in round 4.

## Round 5: result of the diagnosis (2026-12-31)

All numbers are from held-out dates of 2023-24, except the weights. Run 52919233968 at commit `3adfcb2`, data `exp-20261229`, all ten markets. No result of 2024-25 was used. In brackets is the lead in errors.

| `history_earlier_reports` | Blocks | Mixed | Forward |
|---|---|---|---|
| Lead over the old model | +0.000345 (4.1) | +0.000360 (4.3) | +0.000361 (3.9) |
| The same, other props (`clock:late`) | +0.000399 (4.0) | +0.000413 (4.1) | +0.000401 (3.7) |
| The same, clean injury clock | +0.000230 (1.5) | +0.000249 (1.6) | +0.000277 (1.6) |
| Lead over `history_no_reports` | +0.000039 (0.8) | +0.000033 (0.7) | +0.000048 (0.8) |
| Lead over E10 | -0.000077 (-2.4) | -0.000076 (-2.4) | -0.000093 (-2.7) |

| `history_monthly` | Blocks | Mixed | Forward |
|---|---|---|---|
| Lead over `history_earlier_reports` | +0.000011 (0.3) | +0.000019 (0.6) | +0.000003 (0.1) |
| Lead over the old model | +0.000356 (3.8) | +0.000379 (4.0) | +0.000364 (3.6) |

- **`history_earlier_reports` meets its rule.** Its weight is +0.310. So we register it as E15.
- **`history_monthly` does not.** Its lead over `history_earlier_reports` is 0.3 errors in blocks, and the rule asks for 2. In forward it is 0.1, and the rule asks for 1. The other marks are met: the weight is +0.321, the lead over `history_no_reports` is +0.000050 in blocks and +0.000051 in forward, and the lead over `history_earlier_reports` with a clean clock in blocks is +0.000045. It is dropped. There is no E16.
- **We cannot see that old news helps.** The lead over `history_no_reports` is above zero in all three, as the rule asks, but it is less than one error. Most of the lead over the old model comes from the long history, not from the report.
- **It is worse than E10,** by about 2.5 errors. So the newest report seems to help in 2023-24. This can be real news or reports of the future. In blocks the loss is 0.000097 with a clean clock and 0.000068 on the other props. In forward it is 0.000088 and 0.000095. The errors are about 0.00005, so this run cannot tell which.
- In blocks its lead over the old model is above zero in 7 of 10 markets. In `pts`, `pa`, and `pra` it is slightly below zero.
- Nothing more is tested before the score of this round.

## Round 5: E15 (2026-12-31)

| | Recipe | The change |
|---|---|---|
| **E15** | `history_earlier_reports` | E10, with the ten inputs of the injury report from the decision time before |

- **Why the bookmakers would be wrong.** The reason is that of E10: they may weigh the long history of a player too little. The new part is that they may also follow news of some hours ago too slowly.
- **Code.** The model `history_earlier_reports` in `packages/backtest/src/backtest/player_model.py` at commit `3adfcb2`. For each season it is fitted on all seasons before it. The price and the weight use `fit_price_model` of `edge.py`, as for E10.
- **Region, fit, and score.** All props, all ten markets, data `exp-20261229`. Fitted on 2023-24, judged once on 2024-25. The mark is 2.5 errors.
- **Levels.** Levels 1, 2, and 3 of the locked list. "The current model" in level 2 is the old player model, as for E10 to E14. The leads over E10 and over E12 are printed too.
- **What else must be true if the reasons are right.**
  1. The weight is above zero.
  2. The lead over the old model is above zero in at least 6 of 10 markets.
  3. The lead over E12 is above zero. If not, we write that old news is not supported. If it is above zero but not more than 2.5 errors, we write that we cannot see it.
- **Two separate decisions,** as in round 4.
  - **Keep.** E15 is kept when it passes levels 1 and 2, has a weight above zero, leads E10 by more than 2.5 errors, and passes every self-check. Only this counts as "kept something" for the stop rule. If it is not kept, E10 stays the base.
  - **Exam.** E15 meets the conditions of the mock exam when it passes levels 1 and 2, has a weight above zero, and passes every self-check. It cannot read a report of the future, so the doubt about E10 does not hold here. In round 4 we wrote that only a recipe without the injury report may go to the exam. The plan of round 5 changed that: old reports are allowed.
- **What the agent tells the user.** If E15 also passes level 3, the agent recommends the mock exam. If it passes only levels 1 and 2, the agent gives the calculated chance to pass, in the way of round 4, and does not recommend it. The user decides in both cases.
- **Known in time.** `test_player_model.py` shows that each report is that of the decision time before, that the newest report reaches no prediction, and that a changed later result changes no prediction.
- **Checks before the score.** On made-up results, E15 must not pass level 1. The draw is that of E9 to E14, with seed 1. If it passes, the score does not run until a test has found the error. We do not draw again.
- **Self-checks after the score.** The same numbers in a second run. A total return above +5%, or a gain more than 5 times that of the old model, counts as a leak until a test shows that it is not. A rerun for any other reason needs a bug that a test proves.
- **A result to look at.** The lead over the old model with a clean injury clock, with its error. It changes no decision.
- **What would end this idea.** If E15 fails level 2, the injury report ends as an input of our recipes until its stored times are corrected. The rule "no other model with the injury report" holds in every case.
- **The next round.** Its new models cannot read the injury report, whatever the score shows. If E15 is kept, it is the recipe that they must beat. If not, that is E10. If E15 fails level 2, the long history has failed twice without the newest report, in E12 and E15. Then the rule about two failures with the same reason holds: the next round does not add to that reason. It tests the reason itself in 2023-24, or it takes another reason.
- **What we expect.** E15 was behind E10 in 2023-24, so it will most likely not be kept, and this would be the second round in a row that keeps nothing. E12 had about the same lead in 2023-24 and none in 2024-25, so E15 may well fail too. We score it because it is the only registered recipe that reads the news without the doubt about the stored times. After this, 14 experiments have been judged on 2024-25. The errors may be 7% to 20% too small, as written for E10.

### More exact words, before the score of E15 (2026-12-31)

These change no keep rule and no exam rule.

- **If E15 fails level 2,** the injury report ends as an input of new recipes, until its stored times are corrected. E10 stays only as the base that they are compared with.
- **The long history** may stay as an input of a new recipe in that case. But the reason that the recipe is registered for must be another one. The other way in the registration stays open too: to test the reason itself in 2023-24.
- **"What else must be true".** If point 1 or 2 is false, we write that the long history is not supported as a reason. Point 3 is about old news only. If the lead over E12 is more than 2.5 errors, we write that old news is supported in 2024-25.

## Round 5: result (2026-12-31)

Drawn trial: run 52932354816. Score: run 52936610120. Second run: 52943150316, with the same numbers in every line with data or scores. All at commit `e316420` with data `exp-20261229`. In the trial E15 failed level 1, as it must.

Gains and leads are in log loss, ± one standard error. In brackets is the number of errors. Fitted on 2023-24, judged on 2024-25.

| | Gain over the price | Lead over the old model | Return |
|---|---|---|---|
| **E15**, earlier reports | +0.000334 ± 0.000165 (2.0) | +0.000167 ± 0.000098 (1.7) | +0.94% ± 0.59% |
| E10, newest report | +0.000461 ± 0.000173 (2.7) | +0.000294 ± 0.000106 (2.8) | +1.22% ± 0.57% |
| E12, no report | +0.000173 ± 0.000163 (1.1) | +0.000006 ± 0.000102 (0.1) | +0.41% ± 0.58% |
| Old model | +0.000168 ± 0.000103 (1.6) | | +0.31% ± 0.56% |

| Lead of E15 | |
|---|---|
| Over E10 | -0.000127 ± 0.000038 (-3.3) |
| Over E12 | +0.000161 ± 0.000050 (3.2) |
| Over the old model, clean injury clock | +0.000056 ± 0.000167 (0.3) |

The price alone returns -0.43% ± 0.52%. The three references repeat their earlier numbers.

**Decisions, as registered**

- E15 passes no level. It is dropped, and it does not meet the conditions of the mock exam. E10 stays the base. Mock exams used: 0 of 3.
- Rounds in a row that kept nothing: 2 of 3.
- E15 fails level 2. So the injury report ends as an input of new recipes until its stored times are corrected.
- The long history has now failed twice without the newest report, in E12 and E15. So the rule about two failures with the same reason holds. The next round may test this reason itself in 2023-24, or register a recipe for another reason. The long history may stay as an input. E10 is the recipe to beat.

**What else had to be true**

1. The weight is above zero (+0.310). True.
2. The lead over the old model is above zero in at least 6 of 10 markets. True: 7 of 10. It is below zero in `pr`, `pa`, and `pra`.
3. The lead over E12 is above zero. True, and it is more than 2.5 errors. So old news is supported in 2024-25.

**What we learned**

- **Older injury reports helped our model in 2024-25.** E15 cannot read a report of the future, and it beats the same model without any report by 3.2 errors. In 2023-24 this lead was much smaller (0.8 errors), but the difference between the seasons may be noise. This is a lead over E12. It is not a proven gain over the price.
- **The lead of E10 over E12 has two parts.** In 2024-25 the older reports give 0.000161 of 0.000288, about 56% (calculated). In blocks of 2023-24 it was about 34%. The newest report gives the rest.
- **Where the two parts are.** Calculated from the printed gains. The run printed no errors for these splits, so they are hints and no proof.

| Part of the lead | Clean injury clock | Other props |
|---|---|---|
| Older reports (E15 over E12) | 0.000057 | about 0.00021 |
| Newest report (E10 over E15) | 0.000011 | about 0.00019 |
| Both (E10 over E12) | 0.000068 | about 0.00040 |

- **This corrects round 4 in part.** We wrote that a larger loss on the other props "is what a leak would look like". But the part from the older reports has the same pattern, and it cannot be a leak. So the pattern alone does not show a leak.
- **The doubt about E10 stays.** The part from the newest report is almost all on the props where the report can be from the future. It can be real late news or a leak. We cannot separate them with this data.
- **The check for results that are too good** finds nothing. The return is +0.94%, and the gain is 2.0 times that of the old model.
- **Data with corrected report times would answer this.** Then a recipe can use the newest report that was really public. Whether that passes is not known.

The measurement on corrected data and everything after it are in `model-research-log-5.md`, because of the limit of 20 KB for a text file.
