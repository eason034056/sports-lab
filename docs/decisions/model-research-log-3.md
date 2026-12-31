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
