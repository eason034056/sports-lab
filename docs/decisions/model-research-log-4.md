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
