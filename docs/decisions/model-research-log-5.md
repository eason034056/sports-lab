# Model research log, part 5

This goes on from `model-research-log-4.md`. The same rules hold: every experiment is listed, including the failures. Add entries only. Do not edit or delete old ones. A gain, an error, and the mark mean the same as in the first part.

## Rules for measuring E10 again on corrected data (2026-12-31)

Written before any number from the new data was seen, and before the new data was finished.

### The bug, and why a rerun is allowed

- An old injury report was made 30 minutes after the time in its file name, and 45 minutes after it from 2025-12-19 04 PM to 2025-12-22 08 AM. We stored the name. So E10 could read a report before it was public.
- Pull request 129 corrects this. `test_injury_public_time.py` and `test_injury_report_timing.py` fail on the old code. This is the bug that a test proves, as the self-checks ask for. The old scores stay in the research log.
- On the NBA site, one file for each day of six seasons was checked, 781 files on 904 days. All fit the two delays. In the old data, 37 of 48 random decision times read a report that was not public yet. With the correction it is 0 of 48.

### What is measured

- **E10 only,** the model `history`, with the same inputs, trees, settings, and price fit as before. Nothing is tuned. Only the data is new: `exp-20261231-injury`, built by the code of commit `ee0277a`, all ten markets. Fitted on 2023-24, judged once on 2024-25. The mark is 2.5 errors.
- **"The current model"** is the old player model, trained again on the same new data. So both sides read only public reports.
- **Printed next to it:** the old model, E12, and E15 on the new data, and the lead of E10 over E12 and E15. They are information. They change no decision, and a dropped experiment stays dropped, also if its new numbers look better.
- **E11 and E13 are not measured again.** More recipes on the same season give luck more chances.

### Checks before the score

1. The data names commit `ee0277a` in all ten markets.
2. The trial prints the number of props. The old data had 457,413 in 2024-25. If the new number is more than 1% away, the score does not run until we know why. This check uses no result.
3. On made-up results, with seed 1 as before, E10 must not pass level 1. If it passes, the score does not run until a test has found the error. We do not draw again.

### Decision

- **E10 stands** when it passes levels 1 and 2 and its weight is above zero. Then it stays the base, and the doubt about reports of the future ends.
- **E10 falls** in every other case. Then we withdraw the claim that it beats the price and the old model. No kept recipe is left, and the old player model is what a new recipe must beat.
- **The clean injury clock.** Level 1 still asks for a gain above zero on props with a decision time in the second half of the hour. In the new data these props have no special meaning. We keep the condition, because that is the harder way to pass.
- **No round.** This measurement is not a round. It keeps nothing new, so the count of rounds in a row that kept nothing stays at 2 of 3, also when E10 stands.

### The mock exam

- E10 meets the conditions when it stands and passes every self-check: the same numbers in a second run, and no result that is too good. A return above +5%, or a gain more than 5 times that of the old model, is a leak until a test shows that it is not.
- The agent recommends the mock exam only when E10 also passes level 3. If it passes only levels 1 and 2, the agent gives the calculated chance to pass, in the way of round 4, and does not recommend it. The user decides in both cases.

### Injury reports in new recipes

The rule "no other model with the injury report before the stored times are corrected" ends with the new data, whatever the score is. The rule about the long history stays: E12 and E15 failed with that reason, so the next round takes another reason, or tests the reason itself in 2023-24.

### What we expect

- The lead of E10 over E15 was 0.000127, almost all of it on props that could read a report of the future. If all of that was a leak, E10 falls to about the level of E15 (2.0 errors), and fails.
- The old gain was 2.7 errors and the mark is 2.5. So a small loss is enough to fail, also when most of the lead was real. If it falls, we cannot say that E10 is useless. We can only say that it is not shown.
- The difference between the old and the new score has no printed error, because the two runs use different data. We describe it and do not test it.

### What this cannot see

- 2024-25 has been looked at for 14 experiments, and E10 was chosen there as the best of them. This measurement removes the bug. It does not remove that luck. Only the mock exam and the final exam can.
- In the night of 2021-11-07 one report can still be read up to 29 minutes early. It touches no result that is judged.
