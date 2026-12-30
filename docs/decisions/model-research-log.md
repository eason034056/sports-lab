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
