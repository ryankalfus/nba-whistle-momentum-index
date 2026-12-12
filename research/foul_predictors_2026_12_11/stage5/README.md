# Independent replay (`foul-replay-v1`)

Spec section 10P (`foul-predictor-v1`). `independent_replay.py` (`foul_spec.REPLAY_SCRIPT`) reproduces the primary result of both test seasons with its own target, feature, model, metric and bootstrap code. An error in the main pipeline therefore cannot also hide here. It checks the analysis code, not the reconstruction. The freeze binds this script, this README and the script's `whistle_research` import closure byte for byte (`foul_freeze.FREEZE_FILES`, `foul_freeze.bound_modules`).

## Independence

From `whistle_research` the script may import only what spec 10P allows (`ALLOWED_DIRECT`):

| Module | Use |
|---|---|
| `foul_guard` | `install()` is the first statement of `main`; pool workers start with `initializer=foul_guard.install` and run tasks through `call_guarded`. |
| `foul_lock` | Lock checks before any protected-season target is derived, `load_targets` only to cross-check the replay's own targets, and the cohort identity rows and hashes (`cohort_identity_rows`, `cohort_file_sha256`), which never evaluate the lock. |
| `foul_archives` | The archive registry for verified reading of the raw archives. |
| `foul_parser` (with `possessions` and `reconcile`) | Reconstruction only: events and possession boundaries, which Stage 1 checks. `foul_parser`'s own static closure also brings `metrics`, `audit`, `sources` and the legacy `features` module; the replay never calls them. |

Every other study module is forbidden (`FORBIDDEN_MODULES`), including `team_fouls` (its team-foul, penalty and fouls-to-give rules feed main-model and reference columns, so the replay implements them itself), `foul_state`, `foul_features`, `foul_sequences`, `foul_model`, `foul_seqmodel`, `foul_eval`, `foul_analysis`, `foul_runner`, `foul_spec`, `foul_freeze` and `plan_stage5`. The static import graph is the enforced check (`tests/v2/test_foul_replay.py`). Modules `foul_lock` imports for its own lock evaluation are not the replay's imports: every `foul_lock` call that can evaluate the lock from git runs in a separate guarded child interpreter (`locked_targets`: `python -I -c LOCK_CHILD`), which returns only the lock decision, its access log and the target columns, and `assert_independent()` checks at run time that the replay process never loads a forbidden module.

## What it re-implements

- **Targets.** `counted_defensive_fouls` re-derives each possession's counted defensive fouls from the raw archive events, within the reconstructed possession boundaries: a foul event that is not administrative (technical fouls are), with a subtype in `COUNTED_FOUL_SUBTYPES` (personal, shooting, loose ball, flagrant 1 and 2, clear path, away from play, take, transition take; a personal foul described as double excluded), committed by the possession's defense (spec section 2). For a protected season this happens only after the child confirms the season is readable. The replay scores on its own `y_any` and compares it row by row with `foul_lock.load_targets` `y_any`; any difference or unmatched row fails the replay. The receipt also counts the rows where the reconstruction's own counted-foul list differs (diagnostic).
- **Every main tree feature.** `MAIN_FEATURES` has the 11 main groups and 65 columns of `foul_features.MAIN_TREE_FEATURES` (`recent_foul` is in `history_lags`, not in the main model), built from the cohort identity rows, the event stream and the outcome-free metadata, with its own team-foul, penalty and fouls-to-give rules (NBA Rule 12 B.V) and the owner's crew rule: the current game's crew is the Stage 1 metadata crew whatever its source; history uses the same metadata crew of every earlier game. `--feature-crosscheck` compares them with the Stage 2 table on the development seasons (diagnostic).
- **The reference.** Its own scikit-learn pipeline from the declared constants (`plan-stage5-v1` Model A): training-only median imputation plus fixed missing indicators, standardization, one-hot teams with unseen teams as zeros, L2, C = 0.1, lbfgs, `max_iter` 2000; nonconvergence fails.
- **The main model.** Refit on the replay's own training features with the frozen family, hyperparameters, n*, `prev_end` encoding (one 0/1 indicator per `PREV_END` category at its position; the frozen design columns must match), thread settings and fixed learner settings (`HGB_FIXED` / `LGBM_FIXED`, copies of `foul_spec`'s that the tests and `foul_freeze` keep equal), read from the freeze manifest's `main_model` block. No re-tuning.
- **Calibration.** The frozen Platt coefficients (a, b) are applied when recalibration was chosen. The replay's own re-estimate of the declared rule (its tuning refit on all tuning-fold training rows for n* iterations, scored on the tuning evaluation season; y ~ a + c era_2024b + b logit(p) by IRLS; Platt iff b is outside [0.9, 1.1]) is reported as an alternative only (`seasons_alternative_calibration`). On the development split, where era_2024b is constant, the alternative uses y ~ a + b logit(p), labelled.
- **Metrics, bootstrap and decision.** Log loss (clip 1e-6), McFadden skill against the pooled training base rate, ROC AUC, the whole-game percentile bootstrap with `default_rng([SEED, k])` (k = `SEASON_INDEX`: 1 for 2024-25, 2 for 2025-26, 3 for 2026-27; 0 for development seasons; one `integers(n_games, size=(2000, n_games))` call over the games sorted by id; resampled game sums over resampled possessions; numpy linear quantiles) and the PROPOSED_BAR.md decision rule.

## Agreement criterion (`compare_with_runner`)

The replay agrees with the runner only if all of these hold: the same decision category; every season present in both; per season |Δ McFadden| ≤ `SKILL_TOLERANCE` (0.002); each 95% interval endpoint of the paired log-loss difference within `INTERVAL_TOLERANCE` (0.0005). `FLOAT_SLACK` (1e-12) absorbs binary rounding only. A failed agreement is reported next to the runner's result as "not reproduced", with the differences; it never replaces it.

## Timing and single run (final split)

The replay runs once per test season, after that season's runner receipt. With `--split final --season <S>` it first requires the outcome lock, evaluated in the guarded child interpreter, to have lifted phase 2; `foul_lock` does that only when the freeze tag on origin is verified and `foul_freeze.verify()` passes, so the replay never imports `foul_freeze` itself (spec 10P). This script's sha256 must equal the freeze manifest's `files` entry, and the results ledger must hold the season's `scoring_completed` entry made under this freeze (same manifest sha256 and tag commit). Only then are the arguments and inputs checked (cohort and metadata hashes, the archives, `--runner-results`, `--prior-receipt`, the new output directory). Before the lock check, every input path (`--cohort`, `--metadata`, `--targets`, `--root`, `--runner-results`, `--prior-receipt`) must resolve inside this checkout, the one whose git state decides the lock (`final_input_problems`, Stage 4 review LL-2), so a scratch clone with a lifted lock cannot read another checkout's cohort, targets or archives. After all of these pass, and right before the first target is derived, the one-time marker `research/foul_predictors_2026_12_11/results/attempts/replay-<S>.json` is created exclusively. A second replay of the season is refused, but a refused or failed check never uses up the season's replay. On macOS with a LightGBM main model, `main` re-executes the process with scikit-learn's bundled OpenMP before any check, so the re-exec cannot consume the marker. The marker shares the runner's attempt directory (`foul_runner.ATTEMPTS_RELDIR`, which the runner's clean-checkout check allows), so the order below works in one checkout. Commit the marker with the ledger. Write `--output` under `output/` (gitignored), never into the repository's tracked tree. The configuration is always the verified manifest's `main_model` block. The decision category is computed when both test seasons are available: run 2025-26 with `--prior-receipt` pointing at the 2024-25 replay receipt (same script and configuration). Agreement includes the category, so before its marker a final replay refuses unless `--runner-results` gives exactly the seasons it scores (each season's `primary/result.json`) and, when it computes the category, also the runner's `decision/decision.json` (`final_comparison_problems`; review finding ENG-3: without it the comparison would report "not reproduced" for an input mistake).

Order of the final runs: (1) runner 2024-25; (2) replay `--season 2024-25 --runner-results <2024-25>/primary/result.json`; (3) runner 2025-26; (4) `foul_runner --decide`; (5) replay `--season 2025-26 --prior-receipt <2024-25 replay>/replay_receipt.json --runner-results <2025-26>/primary/result.json --runner-results <decision>/decision.json`. Commit and push the ledger and markers after each step.

## CLI

Run from the repository root with the project `.venv` (editable install):

```sh
.venv/bin/python research/foul_predictors_2026_12_11/stage5/independent_replay.py --split dev \
  --cohort research/foul_sources_2026_12_11/<cohort dir> \
  --metadata research/foul_sources_2026_12_11/game_metadata.csv \
  --targets output/foul-study/stage2/features_v5 \
  --root . --output output/foul-study/<new-dir> \
  [--config <foul_model main.json sidecar>] [--runner-results <runner JSON> ...] \
  [--season <S>] [--prior-receipt <receipt>] [--feature-crosscheck output/foul-study/stage2/features_v5] [--workers 8]
```

- `--split dev` trains on 2020-21 and evaluates 2021-22 (both always readable); `final` trains on 2020-21..2023-24 (tuning fold 2020-21..2022-23 → 2023-24) and evaluates 2024-25 and 2025-26.
- Without `--config` (development only) `DEV_FALLBACK_CONFIG` selects n* by the declared early-stopping rule (holdout of max(1, floor(0.1 n + 0.5)) training games from `default_rng([SEED, 11])`, patience 50, at most 3,000 iterations, n* = 1 + the first minimum).
- With a LightGBM configuration on macOS, `ensure_lightgbm_runtime()` sets `DYLD_FALLBACK_LIBRARY_PATH` to scikit-learn's bundled `sklearn/.dylibs` and re-executes the CLI once. Nothing is downloaded.
- Output: `replay_receipt.json` (inputs and hashes, configuration and source, iterations, calibration, per-season results, the decision, the runner comparison, the target check, independence, the lock access log, guard violations, module sha256s, environment, timing) and `replay_features.pkl` (keys, features and team ids; no targets).

## Development check (2026-12-11, automated)

Stage 4 dev dry run (`output/foul-study/stage4/dryrun_dev/replay_dev_v3`; smoke LightGBM configuration from the `foul_model` dev sidecar, 79 iterations, no recalibration). Development seasons only; 2021-22 is also the dev tuning season, so the numbers are optimistic code-path checks, not results.

- Targets: the replay's own counted-foul indicator equals `load_targets` `y_any` on all 302,831 rows of 2020-21 and 2021-22 (0 differences, 0 unmatched; the reconstruction's own counted-foul list agrees on every row).
- Features: all 65 main features match the Stage 2 `features_v5` table on every row, NaN patterns included (largest difference 6.7e-16, one column).
- Runner agreement: 2021-22 McFadden 0.01950 in both; the 95% interval of the paired log-loss difference agrees to 1e-18. No category on the development split.
- Independence: no forbidden module loaded in the replay process; no guard violation. Timing: about 26 s for the feature pass (8 workers), under 2 s for the models.
- Re-run after the Stage 4 review fixes (2026-12-12, `output/foul-study/stage4/dryrun_dev2/replay_dev`, freshly refit smoke models, LightGBM 79 iterations): the same target check (302,831 rows, 0 differences), the same 2021-22 McFadden 0.01950 and interval, agreement with the runner (largest difference 8.7e-19), no forbidden module, no guard violation.

## Limits

- Protected-season foul counts are used as in-game and prior-rate history (as Stage 2 does) only after the child confirms the season is readable; they are never summarized.
- The feature cross-check is a diagnostic; no replay result depends on it.
- Results describe recorded calls only; they say nothing about call correctness, referee intent or causation.
