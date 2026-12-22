# Weekly retrain and gated model switch

## Decision

Weekly retrain keeps the variants locked by the completed 2025-26 exam. LightGBM, median, pooled, direct, and box-only stay in place for most markets. `stl` stays `per_snapshot`. Combo markets `pr`, `pa`, `ra`, and `pra` stay `sum_components`. Variants are not retuned.

Comparison of a candidate with the live model uses only a strict out-of-sample holdout of recent days. Those days are removed from the candidate training set. Both models are scored only on holdout days strictly after the live model's `trained_through` and strictly after the candidate training cutoff. In-sample scores are not computed and are not written to the comparison report. The report names the actual scored window. If no such days remain, the candidate is not declared a winner, no approval email text is written, and the live model stays.

A candidate wins only when its holdout MAE is not worse than the live model: candidate holdout MAE <= live holdout MAE. Otherwise the live model stays.

A switch requires explicit approval. Weekly retrain registers a `candidate` and does not promote it. `promote_model_version`, `register_model(..., status='live')`, `switch_live_model`, and `rollback_live_model` refuse to make a version live unless `approved=True`. The default path is that Eason tells the Lead, and the Lead asks an engineer to switch. After an approved switch, the serving model may be retrained on all labeled rows through yesterday.

The four snapshot points of the same game (`12h`, `6h`, `3h`, `1h`) share one model version. A switch during a game does not change the version used by later snapshots of that game.

Rollback restores the previous live version.

The 2025-26 final exam is not rerun. That exam already ran once on Dec 21 and passed 14 of 40 gate cells. The locked split and the exam record stay unchanged.

The betting line is not a training input. Models use box-score plus injury features.
