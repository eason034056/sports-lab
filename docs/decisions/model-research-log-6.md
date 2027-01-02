# Model research log, part 6

This goes on from `model-research-log-5.md`. The same rules hold: every experiment is listed, including the failures. Add entries only. Do not edit or delete old ones. A gain, an error, and the mark mean the same as in the first part.

## The user decides to go on (2027-01-02)

- The stop rule was met on 2027-01-01. The agent reported which data is missing. On 2027-01-02 the user agreed to go on with the prices around injury news, and asked the agent to keep trying until a model passes.
- **No mark changes.** `model-research-rounds.md` holds as it is: 2.5 errors, one score for each registered experiment, at most three mock exams, and one final exam.
- **The stop rule stays.** The count starts again at 0 with the next round, because the user started the work again. After three more rounds that keep nothing, the agent stops and reports again. Then the user decides again. This is the harder of two readings: "until a model passes" could also mean that the stop rule is gone.
- **Trying until something passes has a price.** 14 experiments have been judged on 2024-25. Each new one makes a pass by luck more likely. So a new recipe needs new data or a new reason, and a pass on 2024-25 only earns the mock exam.

## A correction

In part 5 we wrote that prices close to the news may not be for sale later. That was too dark. The Odds API sells past player props back to May 2023, one price about every five minutes. So the question can be asked of past seasons.

## The data: prices around injury reports

Written before any of these prices was bought or seen.

**The question.** When an injury report becomes public, how long do the bookmakers take to change the prices of the other players in that game? If a price is still old some minutes after the news, a bet at that price could earn a return. All earlier experiments used prices at four fixed times, so they could not ask this.

**Which moments.**

- A report with an hourly name was public 30 to 31 minutes after the full hour, as measured for pull request 129.
- So for each game we ask for two prices in each hour: at minute 25, before the report, and at minute 40, after it. The stored price can be up to five minutes older than the moment that we ask for. So the second one is still from after the report.
- We take the last six reports that have a price before and after them. When a game starts between minute 26 and 40, one more price at minute 25 is added, which shows what followed the last report. That is 12 or 13 prices for each game, in all ten markets, from the bookmakers of the region `us`.
- The next price at minute 25 is 54 to 55 minutes after the report. The step from minute 40 to the next minute 25 shows if the price was still moving. So we can see if a price was old about 4 to 10 minutes after the report, and not how many minutes exactly the change took.
- We take every hour, and not only those with news. So the choice of moments cannot depend on what happened, and hours without news are there to compare with.
- From 2025-12-19 on, the names and delays of the reports are different. The moments stay the same there, and the rules for the analysis must take the public time of each report and not the minute.
- The start time of the odds site is often about 10 minutes after the official one. The analysis must drop a price that is from after the official start.

**Which seasons.** 2023-24 first, then 2024-25, then 2025-26. 1,200 or 1,300 credits for each game, so about 4.7 to 5.1 million for three seasons of about 1,300 games, if every market has a price at every moment. This is calculated. The plan has 5 million for this month and ends on 2027-01-11, so all three are bought now. If the credits run out, the end of 2025-26 is missing.

- 2023-24 is for finding ideas.
- 2024-25 is for the score of a registered recipe.
- 2025-26 is bought only so that a mock exam is possible. The agent does not read its prices.

**Check of the download.** A small first part of 2023-24 shows only the number of files, the number of bookmakers and markets in them, and the times of the stored prices. No price is compared with a result or with a report.

**What comes next.** The rules for the analysis are written in this log and merged before any of these prices is analysed. If 2023-24 shows that the prices do not lag, this idea ends there, and nothing is scored on 2024-25.

## Round 6: other ways to fit the player prediction (2027-01-02)

Written before any of these models was fitted on real data. It uses only 2023-24, on held-out dates. The prices around injury reports belong to round 6 too.

- **Why now.** The player prediction of all experiments so far was fitted with LightGBM. The user asked on 2027-01-02 to try other kinds of models, each with a reason. This opens what the locked list of round 1 did not want ("neural networks") and what E10 and E11 ended ("tree settings"). The warning there still holds: a new method adds no information. It can only read the same inputs better.
- **Is this a new reason?** No. The first section of this part asks for new data or a new reason. Part 4 says that the long history failed twice without the newest report, and part 5 says that E10 fell too. A better fit of the same inputs is neither. The user's request opens this test in 2023-24, and nothing more. We accept the cost: a success is weaker proof than one with new data.
- **Before any score** a second entry is merged. It says why the bookmakers would be wrong, what else must be true, and which result in 2024-25 ends the idea.
- **Data.** `exp-20261231-injury2`, all ten markets.
- **What we compare.** The inputs, the fit seasons, and the step from prediction to price are those of `history` (E10). Only the method changes.

| Name | Method | Why it could be better | Why it could fail |
|---|---|---|---|
| `history_linear` | One weight for each input | One game is mostly luck, and a simple model follows luck the least. Averages of past games should act nearly in a straight line | It cannot learn that minutes and output per minute multiply |
| `history_network` | Small neural network, average of three starts | Smooth, and can learn that product. Trees cut it into steps | It may follow noise |
| `history_blend` | Average of `history`, linear, and network | If the three miss in different ways, the misses partly cancel | No help if they miss in the same way |
| `history_catboost` | Boosted trees of another kind | A control: it shows if the library matters | It is close to LightGBM, so we expect no clear difference |

- **Not tried, and why.** XGBoost grows nearly the same trees as LightGBM, and CatBoost already is the control. Models that read the games in order, such as an LSTM or a transformer, need more data than one row for each game gives, and `history` already holds weighted averages of the past. A count distribution was tested in round 2.
- **Settings** are in `packages/backtest/src/backtest/other_models.py`. They were chosen once, before any real result, and will not be tuned. The run fixes the kind of matrix code, because the network gives slightly different numbers on another kind of CPU.
- **Rule for registration.** One of `history_linear`, `history_network`, and `history_blend` may be registered when all of these are true:
  1. its lead over `history` has at least 2 errors in blocks, at least 1 error in forward, and is above zero in mixed
  2. its lead over `history` in blocks is above zero with a clean injury clock
  3. its lead over the old model (`old`) has at least 2 errors in blocks
  4. its weight is above zero
- The lead over `history` is the harder of two readings. The rule of round 3 asked only for a lead over the old model, and `history` had that on the earlier data. This run shows it on the corrected data.
- Every lead is the one of the group `all`. The weight is the one on the line `weight`, fitted on all of 2023-24.
- If more than one qualifies, we register only the one with the largest value of the lead over `history` in blocks. `history_catboost` is never registered.
- If none qualifies, the methods stay with LightGBM and we do not try other settings. Then the prices around injury reports are the next idea of round 6. The round counts as one that keeps nothing if that idea gives nothing either.
- **A warning.** Four methods are compared on a season that we used many times. The best of them will probably do worse in 2024-25.

## Round 6: result of the comparison (2027-01-02)

Run 53271812195 at commit `da49495`, data `exp-20261231-injury2`, all ten markets, held-out dates of 2023-24. The number in brackets is the value divided by its error.

| Method | Gain over the price, blocks | Lead over `history`, blocks | Forward | Mixed | Blocks, clean injury clock | Weight | Meets the rule |
|---|---|---|---|---|---|---|---|
| `history` (LightGBM) | +0.000750 (4.0) | | | | | +0.323 | |
| `history_linear` | +0.000683 (3.8) | -0.000067 (-0.9) | -0.000133 (-1.5) | -0.000098 (-1.3) | -0.000045 (-0.3) | +0.319 | No |
| `history_network` | +0.000902 (4.3) | +0.000151 (1.9) | +0.000122 (1.4) | +0.000144 (1.8) | +0.000352 (2.2) | +0.365 | No |
| `history_blend` | +0.000854 (4.2) | +0.000104 (2.04) | +0.000075 (1.3) | +0.000090 (1.8) | +0.000164 (1.7) | +0.368 | Yes |
| `history_catboost` | +0.000735 (3.9) | -0.000015 (-0.3) | -0.000042 (-0.9) | -0.000033 (-0.8) | -0.000060 (-0.8) | +0.317 | Control |

- `history_blend` leads the old model by +0.000551 (4.9) in blocks. `history` leads it by +0.000447 (4.8), so its lead holds on the corrected data.
- **The blend passes by very little.** It needed 2 errors and has 2.04. It is the best of three, on a season that we used many times.
- **The network is not registered,** although its lead is the largest. It has 1.9 errors, and the rule was written first.
- CatBoost and LightGBM do not differ, so the library does not matter. The linear model alone is not better.
- No number triggers the check for a leak: no total return is above +5%, and no gain is more than 5 times that of the old model.

## Round 6: registration of E16 (2027-01-02)

Written before any prediction of these methods was scored on 2024-25.

- **E16** is `history_blend`: the average of three predictions of the player, from LightGBM, the linear model, and the network. Code: `predict_players` in `packages/backtest/src/backtest/player_model.py` at commit `da49495`. For each season it is fitted on all seasons before it. Nothing else differs from E10.
- **Why the bookmakers would be wrong.** The reason is that of E10: a price may follow the last games too much, and the long record of a player says more. E10 was near the mark (2.4 of 2.5 errors). E16 claims only that we read the same record with less noise. It is not a new reason, as written above.
- **An older rule stands against this.** After two failures with the same reason, the rounds document says to test the reason itself or drop it. E16 uses the long history again. The plan above also says that the request of the user opens the test in 2023-24 "and nothing more", but it fixes a rule for registration too. To read this as leave to score is the easier of two readings. So the agent takes the harder one: **E16 is scored on 2024-25 only after the user has said yes to exactly this.** The answer is written here before the score. Without a yes, E16 is not scored. The trial on drawn results uses up nothing and may run before.
- **Region, fit, and score.** All props of all ten markets, data `exp-20261231-injury2`. Price and weight are fitted on 2023-24 and judged once on 2024-25. Levels 1, 2, and 3 of the locked list, with the mark of 2.5 errors.
- **Keep it** when all of these are true. In every other case, drop it.
  1. It passes levels 1 and 2.
  2. Its weight is above zero.
  3. Its lead over E10 is above zero. Without this, the average of methods is not what helped.
- **What else must be true if the reason is right.** The lead over E10 is above zero in at least 6 of the 10 markets. This changes no decision. If it is not true, we write that the reason is not supported.
- **Checks.** First a trial on drawn results, seed 1, where E16 may not pass level 1. If it passes, the score does not run until a test has found the error, and we do not draw again. After the score, a second run must print the same numbers. If it does not, E16 is dropped, or measured again only after a test proves a bug. A total return above +5%, or a gain more than 5 times that of the old model, counts as a leak until a test shows that it is not. If the gain of the old model is zero or below, every gain of E16 above zero counts as too good. Until the self-checks are done, E16 is neither kept nor dropped, whatever the line `decision` prints.
- **What ends this idea.** If E16 is dropped, we try no other method, setting, or average on these inputs. The round goes on with the prices around injury reports. Those go on as well if E16 is kept.
- **If it is kept,** E16 is frozen and the agent asks the user about a mock exam. It recommends one only if E16 also passes level 3. If not, it gives the calculated chance to pass and does not recommend it. Only the user starts a mock exam.
- **A warning.** E16 is the 15th experiment judged on 2024-25, and E10 was nearly at the mark there. A small change can lift it over the mark by luck. So a pass is weak proof, and we will say so.

### Additions to the registration of E16, before the score (2027-01-02)

- **The mark over E10 is easier than in rounds 4 and 5.** There a recipe had to lead E10 by more than 2.5 errors, because E10 was the kept recipe. E10 fell on 2027-01-01, and part 5 says that the old player model is what a new recipe must beat. So level 2 compares with the old player model, and a lead above zero over E10 comes on top. In 2023-24 the lead of E16 over E10 was 2.04 errors, so it would most likely fail the mark of rounds 4 and 5.
- **Stop rule.** If E16 is kept, the round has kept something and the count is 0. If E16 is dropped and the prices around injury reports give nothing either, the round counts as one that keeps nothing.
- **The name.** Part 4 once set the name E16 aside for `history_monthly`, which was never registered. Here E16 is `history_blend`.
- **What was scored before.** One of the three parts of E16 is the prediction of E10, which has been scored on 2024-25. The linear model, the network, and the average have not.
- **The errors** may be 7% to 20% too small, as written for E10. So a result just above 2.5 is weaker than it looks.
