# Model research log, part 4

This goes on from `model-research-log-3.md`. The same rules hold: every experiment is listed, including the failures. Add entries only. Do not edit or delete old ones. A gain, an error, and the mark mean the same as in the first part.

## Round 5: plan of the diagnosis (2026-12-31)

Written before any number of this round was seen. Only 2023-24 is used, with data `exp-20261229` and all ten markets. The base is E10. The three ways to hold out dates are those of the earlier rounds.

### Why

In 2024-25 the lead of E10 went away without the injury report. The stored time of a report is 30 minutes too early before 2025-12-22. So we do not know if the lead came from real news or from reports of the future. A recipe for the exam must read the news without this doubt.

### Two player models

| Name | The change to E10 | Why it could be better |
|---|---|---|
| `history_known_reports` | The ten inputs from the injury report come only from a report that was surely public | Bookmakers may follow news about injuries too slowly. Older news can still help, because most absences are known for hours |
| `history_monthly` | The same, and the trees are fitted again for each month. They also learn from this season, up to two days before the month starts | The way teams play and rest players changes from season to season. A model of the last seasons does not know this yet. This makes our prediction better. It is not a new mistake of the bookmakers |

- **Surely public.** With a clean injury clock (the decision is in the last 30 minutes of an hour) the model reads the report of its own decision time. In all other cases it reads the report that was used at the decision time before: 3 hours for 1 hour, 6 for 3, and 12 for 6. That report is at least two hours older, so an error of 30 minutes cannot matter. At 12 hours it reads none, as if the report were missing.
- The rule is the same in the fit and in the prediction, and in every season.
- Settings, trees, and all other inputs are those of E10. Nothing is tuned.

### Rules for registration

All on the group `all`, unless another group is named. The weights are fitted on all of 2023-24.

- **`history_known_reports`** is registered as E15 when its lead over the old model is at least 2 errors in blocks, at least 1 error in forward, and above zero in mixed; at least 2 errors in blocks on props without a clean clock (`clock:late`); when its lead over `history_no_reports` is above zero in blocks and in forward; and when its weight is above zero.
- **`history_monthly`** is registered as E16 when its lead over `history_known_reports` is at least 2 errors in blocks, at least 1 error in forward, and above zero in mixed; above zero in blocks with a clean injury clock; and when its weight is above zero. It can be registered without E15.
- **A lead of `history_known_reports` over `history_no_reports` that is not above zero** means that news that is surely old does not help in 2023-24. Then we do not build on the injury report before the stored times are corrected. That needs new data, which the user must prepare.
- **If nothing qualifies,** we may test other ideas in 2023-24 under the same kind of rule. Every try goes into this log.

### Warnings

- E12 had a lead of 3.5 errors in blocks here, and none in 2024-25. So a lead in 2023-24 is weak evidence.
- In blocks and mixed, a result of a held-out date can reach a later prediction through the history, and now also through the monthly fit. Forward does not have this problem. If the lead of `history_monthly` is large in blocks and not in forward, we trust forward.
- An experiment that passes levels 1 and 2 can only be recommended for the mock exam when it also passes level 3, as in round 4.
