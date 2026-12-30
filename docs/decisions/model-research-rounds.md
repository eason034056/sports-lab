# Model research rounds

Agreed on 2026-12-29, before any of the eight experiments had run on real data.

The cloud agent owns the model work. It reads its own results, decides what to try next, and corrects itself until a recipe passes an exam or a stop rule ends the work.

**The risk this document controls.** An agent that picks its next experiment from the last score will, after enough tries, find a recipe that looks good on that data by luck. So the agent may practice as much as it wants, but it never sees the exam.

## Four sets of data

| Data | Used for | Who can read it | How often |
|---|---|---|---|
| 2023-24 | Finding ideas, breaking down errors, fitting | Agent | No limit |
| 2024-25 | The score of each experiment, with the checks of levels 1 to 3 | Agent | Once per registered experiment |
| 2025-26 | Mock exam | Not the agent. The user starts it on AWS | At most 3 times in total |
| 2026-27, after the freeze date | Final exam | Not the agent. The user starts it | Once |

- Look for ideas only in 2023-24, on held-out dates. A breakdown of 2024-25 may be printed, but it is not a reason for a new experiment.
- 2025-26 is not fully new. We scored the old models on it. No recipe that starts from the bookmakers' price has been scored on it.
- The prepared data has no rows from 2025-26 or later, and the experiment role can read only the prepared data. The database is not reachable from GitHub.

## Round 1

Round 1 is the locked list of eight experiments in `model-experiments-2026-27.md`. It does not change. All eight run before any score is read.

From round 2 on, the agent chooses the experiments. This document replaces the section "After the run" of the locked list. The table "What we will not do now" applies to round 1 only.

## One round

1. **Diagnose.** Use the 2023-24 held-out dates. Find where the current best recipe loses the most against the price: market, decision time, month, injury news, price range.
2. **Register 1 to 3 experiments** in the research log, and merge that entry before the code runs. Each entry has:
   - why the bookmakers would be wrong here
   - the change, one set of inputs or one method at a time
   - what else must be true if the reason is right
   - the result that would end this idea
3. **Build.** Failing test first, then code, then a review by a new agent.
4. **Run once** on the prepared data.
5. **Check yourself** before you believe a score. See the next section.
6. **Decide.** Mark each experiment as keep, drop, or bug, and write what you learned. The next round starts from the best kept recipe.

The agent may choose features, targets, methods, settings, and combinations. It may also decide that the last round's conclusion was wrong. Then it adds a correction to the log. It never edits or deletes an old entry.

## Self-checks

- **Made-up results.** Draw every result from the bookmakers' probability, one draw per player, game, and market, and fit and score the recipe again. The bookmakers are then right by design, so the recipe must not pass. This finds errors in the fit and the score. It does not find a leaked input.
- **Known in time.** For every new input, a test shows that it uses only what was public at the decision time. Changing a later game, report, or price must not change the input.
- **Too good means a leak.** A return above +5%, or a gain more than 5 times that of the current model, is a leak until a test shows that it is not.
- **Same inputs, same score.** A second run must give the same numbers.
- **Two failures with the same reason.** Stop building on that reason. Test the reason itself, or drop it.
- **A rerun needs a bug that a test proves.** Keep the old score.

## Asking for the mock exam

The agent may ask for a mock exam when one frozen recipe

1. passes level 1 and level 2 of the locked list on 2024-25, with the mark of 2.5 errors, and
2. passes every self-check.

A recipe with no player model, such as E7, has no gain. It needs level 3 instead of levels 1 and 2, and its exam looks only at the return.

The recipe is then fitted on 2023-24 and 2024-25 and scored once on 2025-26. It passes when its gain and its return at the best price are both above 2.5 errors, and its return is higher than that of the price alone. All of these look at the recipe's main region, the same region as in its score on 2024-25.

The agent gets back only pass or fail, the total gain, and the total return with their errors. It gets no breakdown, because a breakdown would turn the exam into practice data.

A useless recipe passes one gain check by luck about 0.6% of the time. Three exams keep that under 2%.

## When to stop

- **A mock exam is passed.** Freeze the recipe. Write the rules of the 2026-27 final exam in a separate document and lock them before it starts.
- **The three mock exams are used.** Stop. No fourth.
- **Three rounds in a row keep nothing.** Stop and report which data is missing, instead of trying more models on the same data.

Passing the mock exam does not mean that we can bet. Only the final exam can show that.

## Who decides what

| The agent decides alone | The user decides |
|---|---|
| Which experiments to run, and in which order | Starting a mock exam or the final exam |
| Features, methods, settings, combinations | Preparing new data on AWS |
| Dropping an idea, correcting a wrong conclusion | Changes to `infra/`, `.github/`, `scripts/check_*`, CODEOWNERS, or migrations |
| Merging into `dev` after a review by a new agent and green checks | Anything on `master`, deploys, and live models |
| Starting experiment runs on `dev` | Changing this document |

If an idea needs data that is not in the prepared files, the agent writes a data request: which tables, which seasons up to 2024-25, and which experiment needs them.

## What the agent keeps up to date

- The research log, `docs/decisions/model-research-log.md` and its second part, `docs/decisions/model-research-log-2.md`: every experiment, including the failures.
- The private web page: before and after, every try with its score, the number of tries, the exams left, and why the current best is the best.

Public logs show totals only.
