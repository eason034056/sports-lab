# Model research log

Every experiment is listed here, including the failures. Add entries only. Do not edit or delete old ones. A wrong conclusion gets a correction below it. The rules are in `model-research-rounds.md`.

A gain is how much better the probability is than one made from the price alone, in log loss. "Errors" is the value divided by its standard error, clustered by date. The mark is 2.5.

## Round 1 (2026-12-30)

- **List:** E1 to E8 in `model-experiments-2026-27.md`, locked before the run.
- **Data:** `exp-20261229`. Fitted on 2023-24, judged on 2024-25.
- **Code:** `dev` at commit `264e5f2`. Trial: run 52693642304. Score: run 52697776085.
- **Result:** nothing passed. Nothing is kept. Mock exams used: 0 of 3.

| | Props compared | Trees kept | Gain | Errors | Return of the bets | Return of the price alone | Decision |
|---|---|---|---|---|---|---|---|
| E1 every current input, with trees | All | 10 | -0.001810 ± 0.000254 | -7.1 | -1.63% ± 0.51% | -0.43% ± 0.52% | Drop |
| E2 new absences | Clean injury clock | 0 | 0 | 0 | +0.82% ± 0.89% | +0.82% ± 0.89% | Drop |
| E3 minutes times rate | Clean injury clock | None used | +0.000419 ± 0.000184 | 2.3 | +1.14% ± 0.96% | +0.82% ± 0.89% | Drop |
| E4 line moves | All | 0 | 0 | 0 | -0.43% ± 0.52% | -0.43% ± 0.52% | Drop |
| E5 disagreement between books | All | 0 | 0 | 0 | -0.43% ± 0.52% | -0.43% ± 0.52% | Drop |
| E6 related markets | All | 0 | 0 | 0 | -0.44% ± 0.60% | -0.44% ± 0.60% | Drop |
| E7 best price against the other books | All | No model | None | None | -0.41% ± 0.56% | Not compared | Drop |
| E8 combination | | | | | | | Not run: fewer than 2 passed |
| Current model, for reference | All | None used | +0.000168 ± 0.000103 | 1.6 | +0.31% ± 0.56% | -0.43% ± 0.52% | |

- "All" for E6 means a gain over all ten markets and returns over its 7 markets. E7 covers only props with enough other books.
- E3 must be compared with the current model on the same props. With a clean injury clock the current model has a gain of +0.000260 ± 0.000190. The lead of E3 is +0.000159 ± 0.000081, or 2.0 errors.

### What we learned

- **E2, E4, E5, and E6 never moved the price.** On held-out dates of 2023-24 their inputs did not help enough to keep one tree. Their returns are those of the price alone, not of an idea that lost money.
- **E1 is much worse than the price.** Its trees helped on held-out dates of 2023-24 and hurt in every market of 2024-25. The held-out dates lie between the training dates, so a pattern of one season can pass that check. Whether this is the cause is not measured yet.
- **E3 came closest and did not pass.** It has 2.3 errors, and its lead over the current model has 2.0. A near miss does not win.
- **E7 finds no profit.** The best price against the other books returns about the same as the price alone.

### Checks

- The scored run has the same number of props and offers as the trial.
- The totals do not trigger the check for a leak: no total return is above +5%, and no total gain is more than 5 times that of the current model.
- Three single markets have a return above +5%: E3 in `ra` (+6.57% ± 2.36%), E7 in `blk` (+5.44% ± 3.42%), and E2 in `ra` (+5.07% ± 2.48%). E2 kept no trees, so its return in `ra` is that of the price alone. With so many small groups a few such values can be noise. No test has shown that they are not a leak. None of them is used for a decision.
- Not done, because nothing passed: a fit on made-up results, and a second run to compare the scores.
- E1 fails far below zero, which is a surprise. Round 2 starts by looking for its cause in 2023-24.

### For the stop rule

"Three rounds in a row keep nothing" can be read with or without round 1. The harder reading counts it. So this is the first of three.

### Additions to round 1 (2026-12-30)

- The trial of round 1 ran at commit `52f8b4d`.
- "Hurt in every market" is too strong for E1. Its gain was below zero in every market, but in `blk` it was only 1.3 errors below zero (-0.000654 ± 0.000490).
- The return of E7 is not compared with the price alone on the same props. The two numbers cover different props.
- **Likely cause of E1.** `team_games_played`, `player_games_played`, and `opp_games_played` count from the first stored season and never start again. Most of a new season therefore lies above almost every value in the fit. On held-out blocks of 2023-24 the trees of E1 have a gain of +0.000201 ± 0.000104. With 82 added to the three counts, the gain is -0.001656 ± 0.000357. The real gain in 2024-25 was -0.001810. With other ways to hold out dates the effect is smaller: -0.000799 ± 0.000225 in mixed and -0.000184 ± 0.000191 in forward. This points to the counts, but it is not proof.
- Without the three counts, the gain of the trees is +0.000215, still below the current model. The current model itself does not change without them (+0.000338 against +0.000342). So taking them out is not an experiment of its own.

## Round 2: diagnosis and registration (2026-12-30)

All numbers here are from held-out dates of 2023-24. Runs 52811470087 (commit `b964a31`) and 52827276372 (commit `d5e32e1`). No result of 2024-25 was used.

### Diagnosis

- The current model has a gain of +0.000342 ± 0.000131 when one fifth of the season is held out at a time.
- We compared three other recipes, and none does better in total: E3 (+0.000287), the average of E3 and the current model (+0.000331), and the trees of E1 (+0.000201).
- Where the current model is weakest: the markets `pa` (+0.000103, 0.4 errors), `pts` (+0.000105, 0.4), and `pra` (+0.000166, 0.6), and the months June (-0.000445, -0.3), October (-0.000048, 0.0), December (+0.000116, 0.4), and March (+0.000131, 0.5). June and October have few props. On props where the prediction is above the line, the bets return +0.5% ± 0.8%. Where it is below the line, they return +2.6% ± 0.8%. Props with a price near even gain least (+0.000174, 0.9). At 12, 6, 3, and 1 hours before tip the gain is above zero each time. After a new absence it is +0.000679 (1.4) in blocks, but -0.000198 (-0.5) in forward.
- So the same information in another form is not enough. We tried six new kinds of terms on top of the price.

"Blocks" holds out one fifth of the season at a time. "Mixed" holds out every fifth date. "Forward" learns only from the past. A number is the lead over the current model, with its errors in brackets.

| Added to the current model | Blocks | Mixed | Forward | Next step |
|---|---|---|---|---|
| Past misses of the line | +0.000217 (2.6) | +0.000194 (2.2) | +0.000187 (1.5) | Register as E9 |
| Extra weight 12 and 6 hours before tip | +0.000002 (0.7) | 0 (0) | +0.000002 (0.7) | Leave |
| P(over) from a count distribution | -0.000028 (-2.0) | -0.000013 (-1.1) | -0.000002 (-0.3) | Leave |
| The same, instead of the gap | -0.000032 (-1.0) | -0.000008 (-0.3) | -0.000014 (-0.4) | Leave |
| Recent bias toward unders, by market and in total | -0.000073 (-2.8) | -0.000046 (-3.1) | -0.000351 (-3.6) | Leave |
| Everything above together | +0.000125 (1.4) | +0.000144 (1.6) | -0.000115 (-0.8) | Leave |
| 10 trees on the gap, the line, the price, and the hours before tip, instead of the gap | -0.000155 (-1.5) | -0.000152 (-1.5) | -0.000187 (-1.9) | Leave |
| The same with 40 trees | -0.000114 (-1.2) | -0.000134 (-1.5) | -0.000180 (-1.9) | Leave |

The rule was at least 2 errors in blocks, and above zero in the other two. The agent told the user this rule after it had started run 52827276372 and before that run ended. It was not written down in this repository. Only past misses meet it. The best of several tries looks a little too good, so its lead in 2024-25 will probably be smaller.

Warnings about the lead of past misses:

- In blocks and mixed, a result of a held-out date can reach the fit through the input of a later prop. Forward does not have this problem, and there the lead has only 1.5 errors.
- With a clean injury clock the lead is +0.000128 (0.7 errors) in blocks and +0.000062 (0.3) in forward.
- In June the lead in blocks is -0.002320 (-2.4), on 1,987 props.

### E9: past misses of the line

- **Why the bookmakers would be wrong.** A bookmaker sets the line close to what a player usually does. When a player's role or form changes, the line may follow too slowly. The player then ends on the same side of the line more often than the price says.
- **The change.** One new input and one new weight for all markets, next to the gap of the current model. The input:
  - Take the player's earlier games in the same season for which we have a priced prop in the same market. Use only games at least two days earlier. The night before may not be over 12 hours before tip. These are the "known games".
  - For each known game, take the result minus the last line before tip that we have.
  - Take the last 20 known games. Divide the sum by the number of these games plus 5, which pulls a short history toward 0.
  - Divide by one SD of the market, as for the gap. The SD comes from the fit on 2023-24, also when 2024-25 is scored.
  - The code is the recipe `gap_misses` in `packages/dispatcher/src/dispatcher/run_experiments.py` at commit `d5e32e1`. It uses `past_misses`, `lookup`, and `fit_terms` in `packages/backtest/src/backtest/signals.py`. The numbers 20, 5, and 2 were chosen once and not tuned. They do not change.
- **Region.** All props. It applies to all ten markets.
- **Fit and score.** Data `exp-20261229`. Fitted on 2023-24, judged once on 2024-25. Levels 1, 2, and 3 of the locked list, with the mark of 2.5 errors.
- **What else must be true if the reason is right.**
  1. The weight is above zero. Below zero means that lines follow too fast, which is another reason.
  2. The lead over the current model is above zero in at least 6 of the 10 markets of 2024-25. In 2023-24 it was in 8, not in `reb` and `blk`.
  3. The lead is larger for props with at least 10 known games than for props with fewer. We compare the two numbers, without a mark.
- **Checks before the score.** A test shows that a later result does not change the input. On made-up results, E9 must not pass level 1. For those we draw one number between 0 and 1 for each player, game, and market. The over wins when the number is below the bookmakers' probability of the over. When the drawn side is not the real side, the result moves to the other side of the line, at the same distance. A result equal to the line stays. The input is worked out again from the drawn results. There is one draw, with seed 1. If E9 passes on it, the score does not run until a test has found the error. We do not draw again.
- **Decision.** Keep E9 if it passes level 2 and its weight is above zero. In every other case, drop it. The self-checks still apply: the same numbers in a second run, and a too good result counts as a leak until a test shows that it is not. A rerun needs a bug that a test proves. Point 2 or 3 does not change this decision. If one of them is not true, we write that the reason is not supported, and we do not build on that reason. A pass of level 3 is written down, but no one bets before the exams.
- **What would end this idea.** A drop ends it. Then we do not try another number of games, another pull, or another form of the same input.

### For the stop rule

This is the second of three rounds if it keeps nothing.

### Additions before the score of E9 (2026-12-30)

- **The draw.** Python's `random.Random` starts from the text `1:game:player:market`, and its first number is the draw. So the order of the props does not matter. The bookmakers' probability is the posted one (`fair_over`), not a fitted one. `--trial` runs this check, and it fails when E9 passes level 1.
- **What the score prints.** It prints the weight, the lead in every market, and the lead for props with at least 10 known games and with fewer.
- **Two corrections to the entry above.** Without the three counts, the current model hardly changes, which is more exact than "does not change". A new season lies above almost every value in the fit for the two team counts. The count of a player varies more, so many of its values lie inside the old range.
- **Returns by side.** The price alone returns -1.0% where the prediction is above the line and +2.2% where it is below. So most of the +2.6% does not come from the model.

## Round 2: result (2026-12-30)

- **Data:** `exp-20261229`. Fitted on 2023-24, judged once on 2024-25.
- **Code:** `dev` at commit `17de93a`. Check on drawn results: run 52833346648. Score: run 52835213325.
- **Result:** E9 passes no level. **Dropped.** Nothing is kept. Mock exams used: 0 of 3.

| | Gain | Errors | Lead over the current model | Errors | Return of the bets | Decision |
|---|---|---|---|---|---|---|
| E9 past misses of the line | +0.000232 ± 0.000136 | 1.7 | +0.000064 ± 0.000087 | 0.7 | +0.65% ± 0.57% | Drop |
| Current model, for reference | +0.000168 ± 0.000103 | 1.6 | | | +0.31% ± 0.56% | |
| Price alone, for reference | | | | | -0.43% ± 0.52% | |

### What had to be true

1. **The weight is above zero: false.** It is -0.2467. In 2023-24, a player who had ended above the lines then ended above the next one less often than the price said, once the other terms are counted.
2. **The lead is above zero in at least 6 of 10 markets: false.** It is in 5: `ast`, `fg3m`, `stl`, `blk`, and `ra`.
3. **The lead is larger with at least 10 known games: true, but within the error.** +0.000070 ± 0.000097 against +0.000044 ± 0.000181.

The reason "lines follow too slowly" is not supported. We do not build on it.

### What we learned

- **The lead shrank from +0.000217 in 2023-24 to +0.000064.** The entry expected a smaller lead, because E9 was the best of several tries.
- **A mistake in the diagnosis.** The sign of the weight in 2023-24 was known to the fit, but the diagnosis did not print it. We had removed the weights because the one of another term was misleading. So E9 was registered with a reason that the same data already spoke against. From now on the diagnosis checks the sign of a term before it is registered.
- The negative weight could mean that lines follow too fast. We saw this only after the score. The registered rule forbids another form of the same input, so it is not tried.
- `ast` has a lead of +0.000490 ± 0.000179, or 2.7 errors. It is one of ten markets, and it was not registered. It is not a reason for a new experiment.

### Checks

- On drawn results E9 has a gain of -0.000035 ± 0.000026 and passes no level, as it should.
- No total return is above +5%, and the gain is not more than 5 times that of the current model.
- The current model has the same gain and return as in round 1.
- A second run was not done, because nothing passed.

### For the stop rule

This is the second of three rounds that keep nothing, by the harder reading. One round is left.

### Additions to the result of round 2 (2026-12-30)

- On drawn results, where the true weight is 0, the weight of E9 was -0.0985. So part of the real weight of -0.2467 may be noise or come from the fit. We have no error for it. "The same data already spoke against it" is therefore too firm. The weight was not above zero, and that is all we know.
- The lead of +0.000217 in 2023-24 is the number for blocks. It was +0.000194 in mixed and +0.000187 in forward.

## Round 3: plan of the diagnosis (2026-12-30)

Written before any of these models was fitted on real data. It uses only 2023-24, on held-out dates.

- **Why.** Rounds 1 and 2 added terms on top of the same player model. That model has 40 small trees, and its settings were never studied. Its averages cover the last 5 and 10 games and the season, so it forgets what a player did before. If the prediction is noisy, its gap to the line is noisy too, and the gain stays small.
- **What we compare.** The current model, with only the prediction replaced:

| Name | Trees | Inputs | Target |
|---|---|---|---|
| `more_trees` | 400 new ones | The same as now, without the three counts of past games | The stat |
| `history` | The same 400 | Also a long history | The stat |
| `history_by_minute` | The same 400 | Also a long history | Minutes, and output per minute weighted by minutes, multiplied |
| `both` | | | The average of the last two |

- **Long history.** Minutes, output, and output per minute over all earlier games of the player in this market, in all seasons. An older game counts less: half as much after 15, 40, or 120 games. Only games at least two days earlier count. The number of these games is an input too, up to 82.
- **No counts that never start again.** `player_games_played`, `team_games_played`, and `opp_games_played` count from the first stored season. They are the likely cause of the failure of E1, so no new model sees them. The current model keeps them. In the diagnosis of round 2 it hardly changed without them.
- **The new trees.** They are not only more. They learn slower (0.03 against 0.1), are deeper (6 levels and 31 leaves against 4 and 16), need 200 rows in a leaf instead of 5, and each sees half of the rows and inputs. If `more_trees` wins, we know that this set is better, not which part of it.
- **Settings.** They are in `packages/backtest/src/backtest/player_model.py`. They were chosen once and will not be tuned on 2023-24.
- **Rule for registration.** A model may be registered when all of these are true:
  1. its lead over the current model has at least 2 errors in blocks
  2. its lead has at least 1 error in forward, and is above zero in mixed
  3. its lead in blocks is above zero with a clean injury clock
  4. its weight is above zero, so that the reason fits the sign
- The lead is the one of the group `all`. The weight is the one on the line `weight`, fitted on all of 2023-24.
- If one qualifies, we register it. If more qualify, we register exactly two: the one with the largest lead in blocks, and the simplest of the others. From simple to complex: `more_trees`, `history`, `history_by_minute`, `both`.
- In blocks and mixed, the averages of a later prop can hold a result of a held-out date. This is true for the current model too. Forward does not have this problem.
- If none qualifies, we may test another idea in 2023-24 before we register.

### Additions to the plan of round 3 (2026-12-30)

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
