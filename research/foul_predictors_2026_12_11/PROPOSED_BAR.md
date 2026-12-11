# Proposed "good enough" bar — foul-predictor study

Written 2026-12-11, BEFORE any multi-feature model was fitted on any season. Status: **APPROVED by Ryan (project owner) on 2026-12-11**, with his tutor's informal agreement, including the clarifications below. It is copied verbatim into the hash-bound spec, which is pushed before any test-season outcome is read.

**Primary metric:** held-out log-loss skill over the training base rate, i.e. McFadden pseudo-R² = 1 − LL_model / LL_base_rate. It is a proper scoring rule, rewards both ranking and calibration, and is what the models minimize.

**Pass, both required, on the held-out test seasons:**

1. **Statistical:** the 95% whole-game bootstrap interval of the paired log-loss difference (full model − frozen context-only logistic baseline) lies entirely below 0.
2. **Practical:** McFadden skill ≥ 0.02 (≈ ROC AUC 0.61 for a calibrated model at a 17% foul rate; the Stage 5 context model reached ≈ 0.006 / AUC 0.55).

**Secondary (reported, not pass/fail):** ROC AUC, PR AUC (average precision) against the ≈ 0.17 base rate, Brier skill score, calibration slope and intercept, and a classification report (precision, recall, F1, confusion matrix) at a threshold chosen on training data only.

**Why not accuracy or F1 as the bar:** at a 17% foul rate, "always no foul" is 83% accurate, and F1 depends on a chosen cut-off rather than on the probabilities.

**Why 0.02 and not a published sports benchmark:** published AUCs of 0.70–0.80 (xG, VAEP, shot models) condition on information inside the play; this study stops at possession start, and recorded calls carry irreducible noise. 0.02 is about 3× the context model's skill: a clear, practically visible improvement.

## Clarifications added 2026-12-11, after Stage 0 development results

These were written after the development-season (2020-21/2021-22) results were seen. That is allowed under the protocol, because no test season has been read. **The metric and the 0.02 value are unchanged.** The changes resolve ambiguities that an independent review found.

- **Base rate:** LL_base is the log loss on the test rows of a constant prediction equal to the pooled foul rate of the training seasons used to fit that model (2020-21..2023-24 for the final model).
- **Statistical condition:** the two-sided 95% whole-game percentile bootstrap interval (2,000 resamples) of the mean per-possession log-loss difference (model − frozen Stage 5 context logistic) lies entirely below 0.
- **Applied to each test season separately.** The test seasons are 2024-25 (regular season + playoffs) and 2025-26 (regular season + playoffs). Both are retrospective, with exposures declared in docs/EXPOSURE_INVENTORY.md. The original line above named "2022-23..2024-25"; the plan's split (train 2020-21..2023-24, tune on 2023-24) supersedes it. The 2026-27 season is pre-registered as the prospective test once it is complete.
- **Decision categories (approved):**
  - *Useful:* both conditions hold in both test seasons.
  - *Real but below the bar:* the statistical condition holds in both seasons, but McFadden skill is below 0.02 in at least one.
  - *Unsupported:* the statistical condition fails in both seasons.
  - *Inconclusive:* any other split between seasons.
- **The AUC equivalence is removed.** "0.02 ≈ AUC 0.61" holds only under an idealized binormal model; Stage 0 reached 0.020 at AUC 0.585. The bar is defined on log-loss skill alone.
