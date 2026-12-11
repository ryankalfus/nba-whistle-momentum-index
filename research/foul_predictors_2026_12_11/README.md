# Foul-predictor study — Stage 0 exploration (2026-12-11)

EXPLORATORY_ONLY_NOT_VALIDATED. This folder starts the successor question from the 2026-11-09 session: **which information available at possession start best predicts a called defensive foul?** The staged plan is [docs/FOUL_PREDICTOR_PLAN.pdf](../../docs/FOUL_PREDICTOR_PLAN.pdf) (HTML source alongside it).

## Contents

- [PROPOSED_BAR.md](PROPOSED_BAR.md): the primary metric and "good enough" bar, committed in `048e730` **before** any multi-feature model was fitted. It is pending sign-off.
- [LITERATURE.md](LITERATURE.md): research report on predictors, metrics, importance methods and models, with read status and unverified items.
- `build_features.py`: possession-start feature builder. It re-reads the hash-verified archives, reconstructs games with the canonical v7 parser, and snapshots lineups, personal fouls, game flow and how the previous possession ended before each possession's start event. Player, team and referee rates use strictly earlier dates only.
- `explore_models.py`: logistic and gradient-boosted tree models, drop-group ablation, add-one-group tests, grouped permutation importance and a classification report.
- `explore_followup.py`: tests the literature features (foul differential, end-game pressure) and the effect of dropping team identity.

## Scope guard

Only the development seasons are read: train 2020-21 and validate 2021-22. Both scripts refuse any other season. The 2022-23 to 2025-26 outcomes were not touched by this study.

## Reproduce

From the repository root:

```sh
D=research/hypotheses_2026_09_12; S=output/v2/plan-stage5-2026-11-09/analysis; O=output/v2/foul-predictors-explore-<date>
.venv/bin/python research/foul_predictors_2026_12_11/build_features.py --rows $S/rows.selected.jsonl --team-fouls $S/team_foul_states.jsonl --source-manifest $D/source_manifest.json --cache $D/cache $(for y in 2020 2021 2022 2023 2024; do echo --metadata $D/cdnnba_${y}_games.csv; done) --metadata $D/cdnnba_po_2024_games.csv --schedule research/rewrite_completion_2026_11_02/schedule_expected.json --output $O/features-v3
.venv/bin/python research/foul_predictors_2026_12_11/explore_models.py --features $O/features-v3/features.pkl --output $O/models-v3
PYTHONPATH=src:research/foul_predictors_2026_12_11 .venv/bin/python research/foul_predictors_2026_12_11/explore_followup.py --features $O/features-v3/features.pkl --output $O/followup-v3
```

Inputs are the verified v7 cohort rows and team-foul states from the Stage 5 run. Environment: Python 3.14.7, numpy 2.5.4, pandas 3.1.0, scikit-learn 1.9.1. The first local run is in the ignored `output/v2/foul-predictors-explore-2026-12-11/`.

## Results (validation season 2021-22; optimistic because variants were compared on it)

These were rerun on 2026-12-11 after an independent review fixed four problems:
- rates and rest days now use corrected (actually played) dates; postponed 2020-21 games had leaked into earlier training rows;
- technical free throws no longer count as how a possession ended;
- lineups with an unexplained actor or a fouled-out player are marked unknown;
- a duplicate column was removed.

The current outputs are `features-v3/`, `models-v3/` and `followup-v3/`.

- **Data:** 285,941 possessions in 1,443 games, with no failed games.
- **Lineups:** known on 99.9% of possessions. In 150 sampled games, the fouler was in the defensive lineup 99.3% of the time.
- **Best model:** trees without team identity, plus the literature features.

| | McFadden skill | ROC AUC | PR AUC | Calibration slope |
|---|---|---|---|---|
| Best model | 0.0202 | 0.5855 | 0.237 | 0.99 |
| Stage 5 context logistic | 0.0056 | 0.554 | 0.201 | 0.81 |

- **Best model vs the Stage 5 logistic:** paired log loss −0.0067 [−0.0073, −0.0061].
- **Drop-group ablation, with 99.5% intervals to allow for about 11 groups tested:**
  - *Clear:* game clock and score, how the possession started, lineup player rates.
  - *Borderline:* team fouls/bonus and game flow.
  - *No unique signal:* player foul trouble, referee crew, schedule, team prior rates.
  - *Team identity hurts.*
- **End game:**

| Possessions | Tree AUC |
|---|---|
| Last 3 minutes of the 4th quarter and of each OT period | 0.663 |
| All other possessions | 0.574 |

Full numbers are in [the plan's §13](../../docs/FOUL_PREDICTOR_PLAN.html).
