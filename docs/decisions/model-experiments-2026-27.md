# Model experiments and pass marks (locked)

Locked on 2026-12-29, before any of the eight experiments had run on real data. The list, the inputs, and the marks cannot change. Only the lock record at the end may grow.

**The question:** which information makes our probability better than the bookmakers' price, by enough to earn after their margin?

**Where we are now** (measured, fit on 2023-24, tested on 2024-25, `mean` recipe, 457,413 props)

| | Gain | Return at the best price |
|---|---|---|
| Bookmakers' probability only | 0 (baseline) | -0.4% ± 0.5% |
| Bookmakers' probability plus one model weight (the current model) | 0.000168 ± 0.000103, 1.6 errors | +0.3% ± 0.6% |

Gain is the log loss saved per prop. The number after ± is one standard error, clustered by game date.

## Rules for every experiment

1. **Data.** All experiments use the same prepared data. Fit on 2023-24 and test on 2024-25. The prepared data leaves out 2025-26. The final exam is 2026-27.
2. **Baseline.** Compare each experiment with the bookmakers' probability alone, then with the current model.
3. **Change one set of inputs at a time.** E1, E2, E4, E5, and E6 use the same code (the small trees in `fit_correction`, same settings) and differ only in their inputs. Each one also gets the line, the bookmakers' probability, and the hours before tip.
4. **The recipe is always `mean`.** `median` is printed for reference only.
5. **Read the results only when all experiments have run.** Do not change a later experiment because of an earlier score.
6. **Do not rerun until something passes.** A rerun is allowed only for a bug that a test proves. Keep the old score and write down the reason.
7. **An experiment that could not run still counts.** The number of tries is always 8.

## The eight experiments

| | Name | Why the bookmakers may be wrong | New inputs or method | Main region |
|---|---|---|---|---|
| E1 | Correction | The price leans one way in some situations, such as back-to-backs | The 39 existing features, plus the gap between the current prediction and the line. The code exists | All |
| E2 | New absences | When a teammate has just gone out, the recent averages do not show it yet | Teammate minutes ruled out, minus the same number at this player's previous game | Clean injury clock |
| E3 | Minutes × rate | Minutes are easier to predict than shooting form, and absences change them most | Replace the current prediction with predicted minutes × predicted output per minute | Clean injury clock |
| E4 | Line moves | A line may move too far and then come back | How far the line and the probability moved since the previous decision time, and since 12 hours before tip | All |
| E5 | Disagreement between books | The average is less reliable when the books disagree | The spread of the books' probabilities, the number of books, and the DraftKings and FanDuel average minus the other books | All |
| E6 | Agreement across markets | One player's lines should add up. A line that does not may be an old price | For example, the `pra` line minus the sum of the `pts`, `reb`, and `ast` lines, minus the usual difference in 2023-24 | All. It applies to 7 markets. `stl`, `blk`, and `fg3m` stay as they are |
| E7 | Price comparison only | One book's line or odds are behind the others | No player model. Take the probability from the other books and bet only when one book's price is good enough | Return only |
| E8 | Combination | Inputs that pass may add to each other | Combine the inputs that pass from E1, E2, E4, E5, and E6. Do not run it if fewer than 2 pass | All, or clean injury clock if E2 is included |

**Definitions**

- **Clean injury clock.** The decision time falls in the last 30 minutes of an hour (`clean_injury_clock` in the code). Before 2025-12-22 our database stores injury reports 30 minutes too early, so other props may see news that was not public yet. In 2024-25, 154,709 props have a clean clock.
- **E2 is not the `new_absence` region that failed before.** That region looked at news between two decision times on the same day, and only asked whether the current weight worked there. E2 looks at the change since the previous game and lets the model learn from it.
  - The previous game is the last one that this player played in the same season. Use the number from 1 hour before its tip. Leave it empty for the first game of a season.
- **E2, E4, E5, and E6 do not get the current prediction.** This shows whether the new information helps by itself.
- **One SD** is the size of the market's prediction misses in 2023-24 (`spreads` in the code). E7 has no player model, so it uses the SD of the result minus the line. Divide every line difference by it, so that markets can be compared.
- **E3.** The minutes model and the rate model both use the current features and settings. Weight the rate model by minutes played. Add the new prediction to the bookmakers' probability with one weight, as the current model does. Do not use trees.
- **E4 has no earlier price at the 12-hour point,** so its inputs are empty there. Measure line moves in SDs and probability moves in log-odds.
- **The other books in E5 and E7.** At least 3 books must quote both sides at the same line. With fewer, leave the input empty (E5) or do not bet (E7).
- **How E6 is calculated.** Take the lines of the other markets at the same decision time, work out what this line should be, and subtract the real line. Then subtract the market's average difference in 2023-24 and divide by the SD. If several of the sums below are available, average them. If none is, leave the input empty.

  | Market | Should equal |
  |---|---|
  | pts | pr − reb, pa − ast, pra − ra |
  | reb | pr − pts, ra − ast, pra − pa |
  | ast | pa − pts, ra − reb, pra − pr |
  | pr | pts + reb, pra − ast |
  | pa | pts + ast, pra − reb |
  | ra | reb + ast, pra − pts |
  | pra | pts + reb + ast, pr + ast, pa + reb, ra + pts |

- **The probability in E7.** Start from the average probability of the other books at the median line. For each market, learn three numbers from the 2023-24 results: an intercept, a slope, and the value of one SD of line difference. Bet only when the expected return is above 0.
- **Wrong prices in E7.** Ignore a line more than 0.5 SD from the median. Ignore a book whose two sides add up to less than 100%. Make at most one bet per player, market, and decision time, on the highest expected return.

## Pass marks

**The mark is 2.5 errors.** With a mark of 2, eight useless experiments have about a 17% chance that at least one passes by luck. A mark of 2.5 keeps that at 5% or less.

### Level 1: it learned something the bookmakers do not know (E7 skips this)
All three must hold.
1. `gain` in the main region is above 2.5 errors.
2. `gain` is positive on props with a clean injury clock.
3. `gain` is positive in more than half of the markets it applies to (at least 6 of 10, or 4 of 7 for E6).

`trees=0` means that the model chose not to move the price. That is a fail.

### Level 2: it can replace the current model (E7 skips this)
It passes level 1, and its lead over the current model in the same region is above 2.5 errors.

### Level 3: it is worth betting on
1. The `bets` return is above 2.5 errors. With today's error, that is about **+1.4%** or more.
2. The return is also higher than `price_only_bets`. If it is not, the profit comes from comparing prices, not from the model. E7 is itself a price comparison, so it skips this check.
3. The return is positive in more than half of the markets it applies to.

E1 to E6 and E8 must pass level 1 before level 3 counts.

`measure_edge.py` keeps its own mark of 2 errors and still prints those results. The conclusions of this list use only 2.5.

### How the winner is chosen
1. Experiments that pass level 3 come first, then those that pass level 2. Within a level, the largest `gain` wins. If E2 or E3 is compared, use props with a clean injury clock for both sides.
2. If the lead over second place is not above 2.5 errors, it is a tie. Choose the one with fewer inputs.
3. E7 has no `gain`. If it passes, report it separately and do not rank it with the models.
4. **If nothing passes, the answer is that no model is worth betting on yet.** The nearest miss does not win.

## How small a difference this list can see

| How much better our probability is, on average | Chance to pass the first check, all props | Chance to pass the first check, clean injury clock |
|---|---|---|
| 1.0 points | 29% | 9% |
| 1.5 points | 97% | 53% |
| 2.0 points | almost certain | 98% |

These chances assume the current model's error. A new model may have a different one. The current model is about 0.9 points better. So a fail means that any effect is small, not that there is none. E2 and E3 need a larger effect to be seen.

## What we will not do now

| Idea | Reason |
|---|---|
| One weight per decision time | Already answered. Adding up the last results gives a gain of 0.000176, almost the same as the current 0.000168 |
| One weight per market | Same, 0.000172 |
| Bet only 12 hours before tip | We have already seen its 2024-25 score (3.2 errors, return +0.9% ± 0.75%), so testing it again is not new evidence. It is still printed, for reference |
| More settings to tune, or neural networks | They add no information, only more chances to pass by luck |
| Choose a model by its return | Return is too noisy. Choose by `gain` and use return only as the last level |
| Retrain every week or month | Only useful after something passes. Second round |
| Prices in the minutes after injury news | We store only 4 decision times a day, so this data cannot answer it |

## Known weaknesses

- **The 2024-25 test is not new.** We have seen the current model's score on it, and E4 to E7 were chosen after that. Passing earns a place in the 2026-27 exam. It does not mean that we can bet.
- **The return of E7 may be too high.** A stored price may not have been available to bet. If E7 passes, first check with live data that such prices last.
- **Lines are stamped up to 10 minutes after the decision time.** This is the same for every experiment, so the comparison is fair, but the price of a real bet may differ.

## After the run

- **Something passes level 3.** Freeze the recipe and record every 2026-27 bet after the freeze date. The rules of the final exam go in a separate document, also locked before it starts.
- **Something passes only level 1 or 2.** Freeze it as the new probability model, but do not bet. The second round starts from it.
- **Nothing passes.** Stop changing models on this data. The next step is different data, such as more decision times, not more experiments.

## Lock record

Add rows only. Do not edit old ones.

| Date | Event |
|---|---|
| 2026-12-29 | List locked |
| 2026-12-29 | Before any score was seen: `model-research-rounds.md` replaces the section "After the run". From round 2 on, "What we will not do now" no longer applies. The eight experiments, their inputs, and their marks are unchanged |
| 2026-12-30 | Before any score was seen, the user settled what the list left open. **E4:** when the previous decision time has no price, the input is empty. An older time does not replace it |
| 2026-12-30 | Before any score was seen, the user settled what the list left open. **E5, spread:** the standard deviation of the books' probabilities |
| 2026-12-30 | Before any score was seen, the user settled what the list left open. **E5, at least 3 books:** all books together for the spread and the number of books. For DraftKings and FanDuel minus the others, at least 3 books besides those two. If only one of the two has a price, use that one |
| 2026-12-30 | Before any score was seen, the user settled what the list left open. **E6, `stl`, `blk`, and `fg3m`:** they keep the bookmakers' probability, and they are left out of the training |
| 2026-12-30 | Before any score was seen, the user settled what the list left open. **E6, several sums:** each sum first loses its own average difference in 2023-24. Then the sums are averaged |
| 2026-12-30 | Before any score was seen, the user settled what the list left open. **E7, training rows:** every quote that may be bet on is one row, with a weight of 1 divided by the number of such quotes for that player, market, and decision time. Training and scoring use the same rules for which quotes count |
| 2026-12-30 | Before any score was seen, the user settled what the list left open. **E8, "pass":** an experiment passes when it passes level 1 |
| 2026-12-30 | Before any score was seen, the user settled what the list left open. **Level 3, E2 and E3:** the `bets` return is measured on props with a clean injury clock. The same holds for E8 if it includes E2 |
| 2026-12-30 | Before any score was seen, the user changed when an input of E2 is empty. A team that has not filed its injury list looks the same in our data as a team with nobody hurt. **E2:** when no teammate is out, doubtful, or questionable, and the player has no injury status either, the number is unknown and the input is empty. The same rule holds for this game and for the previous game |
| 2026-12-30 | Before any score was seen, how the agent that writes the code reads the rows above where two readings are possible. **E5:** the standard deviation divides by the number of books, not by one less. **E7:** "a quote that may be bet on" is one that meets the rules on the other books and on wrong prices, whatever its expected return. A quote whose result is a push teaches nothing, and its weight is not given to the other quotes. **Level 3:** `price_only_bets` and the count of markets must use the same props as `bets` |
| 2026-12-30 | Before any score was seen, the user settled what the list left open. **Level 3, E6:** `bets`, `price_only_bets`, and the count of markets use only its 7 markets. `gain` and the lead over the current model use all ten |
| 2026-12-30 | Before any score was seen, the user settled what the list left open. **Ranking:** if E2, E3, or an E8 that includes E2 is in the level being ranked, every experiment in that level is compared on props with a clean injury clock. Otherwise all props are used. This changes only the ranking, not which level an experiment passes |
| 2026-12-30 | Before the first run. **Data:** `exp-20261229`, prepared by commit `367d87e`, all ten markets. **Code:** the experiments run from `dev`, starting at commit `efd766b`. If a fix changes the code before the score, a new row names the commit that is scored. **Two readings:** the user decided that before a score is seen, the reading that is harder to pass is used and recorded here |
| 2026-12-30 | **Scored once.** Run 52697776085 on `dev` at commit `264e5f2`, data `exp-20261229`. The code of the experiments is the same as at `efd766b`. No experiment passed level 1, so E8 was not run. E7 failed level 3. **No model is worth betting on yet.** The scores are in `model-research-log.md` |

Before the first run, add the `data-id` of the prepared data and the commit of the code.
