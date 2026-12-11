# Proposed "good enough" bar — foul-predictor study

Written 2026-12-11, BEFORE any multi-feature model was fitted on any season. Status: PROPOSED, pending Ryan's and Joe's sign-off. It must be frozen before any 2022-23..2024-25 (test) outcome is examined.

**Primary metric:** held-out log-loss skill over the training base rate, i.e. McFadden pseudo-R² = 1 − LL_model / LL_base_rate. It is a proper scoring rule, rewards both ranking and calibration, and is what the models minimize.

**Pass, both required, on the held-out test seasons:**

1. **Statistical:** the 95% whole-game bootstrap interval of the paired log-loss difference (full model − frozen context-only logistic baseline) lies entirely below 0.
2. **Practical:** McFadden skill ≥ 0.02 (≈ ROC AUC 0.61 for a calibrated model at a 17% foul rate; the Stage 5 context model reached ≈ 0.006 / AUC 0.55).

**Secondary (reported, not pass/fail):** ROC AUC, PR AUC (average precision) against the ≈ 0.17 base rate, Brier skill score, calibration slope and intercept, and a classification report (precision, recall, F1, confusion matrix) at a threshold chosen on training data only.

**Why not accuracy or F1 as the bar:** at a 17% foul rate, "always no foul" is 83% accurate, and F1 depends on a chosen cut-off rather than on the probabilities.

**Why 0.02 and not a published sports benchmark:** published AUCs of 0.70–0.80 (xG, VAEP, shot models) condition on information inside the play; this study stops at possession start, and recorded calls carry irreducible noise. 0.02 is about 3× the context model's skill: a clear, practically visible improvement.
