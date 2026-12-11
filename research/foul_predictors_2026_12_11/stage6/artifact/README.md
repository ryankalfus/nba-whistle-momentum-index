# Stage 6 results artifact

Builds the private results page for the foul-predictor study (`foul-predictor-v1`): one self-contained HTML file from one results JSON. The page reports a retrospective held-out evaluation. Nothing here publishes anything. Publishing the page as a claude.ai Artifact is a separate, owner-approved step.

| File | Role |
|---|---|
| `build_artifact.py` | Validates a results JSON and renders the page (standard library plus `whistle_research.foul_guard`, installed first in `main`). |
| `../bar_contract.json` | Decision enum (`useful`, `real_but_below_bar`, `unsupported`, `inconclusive`), bar parameters, declared test seasons and the 2025-26 coverage note, shared with the explorer (`predictor/`). |
| `template.html` | Page shell: CSS for light and dark themes, a tooltip script, and `{{placeholders}}`. |
| `sample_results.json` | **SAMPLE — NOT RESULTS.** Synthetic numbers from a seeded generator. They exist only to exercise the template and mean nothing. |

## Run

```sh
PY=<repo>/.venv/bin/python
$PY build_artifact.py --self-test
$PY build_artifact.py --results sample_results.json --output <new path>.html [--force]
$PY build_artifact.py --results <stage5 results>.json --output <new dir>/results.html --repo <repo>
```

An existing output file is never overwritten. The one exception is `--force` on a sample render. Exit code 2 means the builder refused the input, and it prints the reason.

## What the builder refuses (fails closed)

- `schema` other than `foul-predictor-results-v1`, unknown top-level keys, NaN/Infinity, reversed intervals, missing required fields.
- A bar that differs from the approved one: threshold 0.02, a 95% interval, 2,000 resamples.
- A `bar.decision` that disagrees with the approved rule applied to the file's own numbers. Statistical condition: the upper end of the 95% interval is below 0. Practical condition: McFadden is at least 0.02. Both are checked per test season, and the four categories follow `PROPOSED_BAR.md`.
- Any key named `residual_wmi`, `wmi` or `residual`. The owner dropped residual WMI on 2026-12-11.
- Banned wording anywhere in the input or output: "awaiting validation", film, manual or hand audit/review.
- **Sample files** (`meta.sample: true`) that contain any real season label such as `2024-25`. A synthetic number therefore never appears beside a protected season.
- **Real files** (`meta.sample: false`) that fail any of these checks:
  - test seasons are not exactly `2024-25` then `2025-26` (from `bar_contract.json`);
  - the 2025-26 coverage note is missing or differs from the declared text (`seasons.coverage_notes`);
  - a spec, manifest or feature digest is not a 64-hex sha256;
  - the freeze commit is not 40-hex;
  - there is not exactly one receipt per test season;
  - the freeze tag is missing from `--repo`, is not on `origin` (`git ls-remote`), or points at a different commit.

Each check is in `--self-test` (32 checks), which `tests/v2/test_foul_artifact.py` runs inside `scripts/check.py`. The self-test's real-results path uses fictitious far-future labels injected as the declared seasons, so no synthetic number sits beside a protected season.

The replay agreement (same category, |Δ McFadden| ≤ 0.002, interval endpoints within 0.0005) is recomputed from the numbers. A disagreement is shown on the page, not hidden.

## Results JSON (`foul-predictor-results-v1`)

All values are plain numbers. Intervals are `[low, high]`. `null` means not available and renders as a dash, never as zero. Per-season lists use the `season` key. The two test seasons keep colour slots 1 and 2 on every chart. All other samples (training out-of-fold, tuning) share slot 3 under `seasons.other_name`.

| Key | Contents (spec section in `stage3_design_notes.md`) |
|---|---|
| `meta` | `sample` (bool), `spec_id`, `notice`, optional `omitted_sections` {section id: reason}. Any section except bar, replay and provenance may be omitted, and it then renders as "Not run: reason". |
| `seasons` | `test` [two labels in order], `other_name`, `coverage_notes` {test season: declared note}; required verbatim for 2025-26 in real results and shown in the hero, the bar table and the Playoffs section |
| `bar` | `threshold_mcfadden`, `interval_level`, `bootstrap_resamples`, `base_rate_training`, `decision`, `seasons[]`: `games`, `possessions`, `mcfadden`, `mcfadden_reference`, `delta_logloss`, `delta_logloss_ci95`, `auc`, `auc_reference`, `delta_auc`, `delta_auc_ci95`, `delong_p`, `pr_auc`, `brier_skill`, `calibration_slope`, `calibration_intercept` (§0, §5, §6) |
| `model` | `family`, `config` {}, `best_iteration`, `tuning_season`, `tuning_logloss`, `tuning_calibration_slope`, `platt_applied` (§4) |
| `models` | `rows[]`: `name`, `kind` (reference/main/variant), `per_season[]`: `mcfadden`, `auc`, `delta_logloss`, `delta_logloss_ci95`. `paired[]`: `label`, `per_season[]`: `delta_logloss`, `ci95` (§7F) |
| `where` | `groups[]`: `title`, `rows[]`: `subset`, `season`, `source`, `mcfadden_train_base`, `mcfadden_subset_base`, `auc`, `delta_logloss`, `delta_logloss_ci95`, `possessions` (§7G) |
| `ablation` | `rows[]`: `group`, `per_season[]`: `delta_logloss`, `ci95`, `ci995`, `p_holm` (§7A) |
| `add_one` | `context_groups[]`, `rows[]`: `group`, `per_season[]`: `delta_logloss`, `ci95` (§7B) |
| `permutation` | `repeats`, `rows[]`: `group`, `per_season[]`: `mean`, `sd` (§7C) |
| `shap` | `sample_size`, `features[]`: `feature`, `group`, `per_season[]`: `mean_abs` (§7D) |
| `interactions` | `sample_size`, `pairs[]`: `pair` [a, b], `declared`, `per_season[]`: `mean_abs` (§7D) |
| `pdp` | `sample_size`, `features[]`: `feature`, `x_label`, optional `categories[]`, `curves[]`: `season`, `x[]`, `pd[]`, `ice_p10[]`, `ice_p90[]`. For a categorical feature, `x` is 0..k−1 indexing `categories` (§7E) |
| `foul_types` | `rows[]`: `target`, `label`, `top_features[]`, `per_season[]`: `mcfadden`, `auc`, `base_rate` (§7H) |
| `players` | `min_possessions`, `bootstrap_refits`, `groups[]`: `role`, `label`, `top[]`/`bottom[]`: `name`, `effect`, `ci95`, `possessions`. `replication[]`: `season`, `r`, `n_players` (§7I) |
| `referees` | `variance[]`: `sample`, `source`, `variance_logit`, `ci95`, `share_between_game`, `games`, `officials`. `officials_top[]`/`officials_bottom[]`: `name`, `effect`, `sd`, `games`. `pbp_sensitivity[]`: `season`, `delta_logloss`, `ci95`. The crew rows of `ablation`/`add_one` are reused (§7J) |
| `crowd` | `selection_note`, `l2m` {`games`, `possessions`, `terms[]`: `term`, `estimate`, `ci95`}, `home_by_season[]`: `season`, `note`, `estimate`, `ci95` (§7K) |
| `history` | `terms[]`: `term`, `estimate`, `ci95`. `group_added[]`: `season`, `delta_logloss`, `ci95` (§7L) |
| `learning_curve` | `fractions`, `seeds`, `points[]`: `eval_set`, `n_games`, `skill_mean`, `skill_min`, `skill_max`. `fit[]`: `eval_set`, `a`, `b`, `c` for skill(n) = a − b·n^(−c). `extrapolation_note` (§7M) |
| `calibration` | `bins`, `reliability[]`: `season`, `bins[]`: `mean_pred`, `observed`, `n`. `classification` {`threshold`, `threshold_source`, `rows[]`: `season`, `subset`, `precision`, `recall`, `f1`, `tn`, `fp`, `fn`, `tp`} (§6, §7N) |
| `playoffs_descriptive` | `label`, `games`, `possessions`, `mcfadden`, `auc`, `delta_logloss`, `ci95` (§7O) |
| `replay` | `script`, `script_sha256`, `decision_replay`, `seasons[]`: `season`, `mcfadden_replay`, `ci_replay` (§7P) |
| `provenance` | `spec_id`, `spec_sha256`, `freeze_tag`, `freeze_commit`, `manifest_sha256`, `feature_table_digest`, `cohort_ledger_sha256`, `modules` {name: sha256}, `environment` {component: version}, `receipts[]`: `season`, `receipt_sha256`, `scored_at_utc` (§1, §8) |

The page also records the sha256 of the results file, the template and the builder.

## Page design

- The page uses the explorer's own type and colours: Barlow Condensed, IBM Plex Sans, and a navy band. Series colours are the dataviz reference slots 1–3. These passed `validate_palette.js` against all pairs on white, `#0c1724` and `#142a43`. Light mode gives a contrast WARN for slots 2–3, so every chart also prints its values as text or in a table view.
- Marker shape carries season identity too (circle, square, diamond), so colour is never the only cue.
- The charts are HTML rows positioned by percentage, plus SVG with `preserveAspectRatio="none"` and non-scaling strokes. Text is never scaled. Narrow containers switch layout through container queries.
- The page has no script library. Its only external request is the Google Fonts stylesheet, which the artifact CSP allows, and system fonts take over if that fails. All input text is HTML-escaped.
- A sample page carries a full-width "SAMPLE — NOT RESULTS" strip, the same label in the hero and on every section and in the footer, and "Sample" in the page title.
- The sample stamp and strip use a soft red (`#f6c9c4`), not amber, so the navy hero does not pair with amber (the artifact guide's leave-out list).
- Section titles make a claim only when the numbers support it: the feature-group title names a group only when its 95% interval lies above 0 in both seasons; model-family and player titles are neutral (no family skill intervals and no declared replication threshold); the learning-curve title says "Extrapolated asymptote (descriptive)".
