# Stage 6 results artifact

Builds the private results page for the foul-predictor study (`foul-predictor-v1`): one self-contained HTML file from one results JSON. The page reports a retrospective held-out evaluation. Nothing here publishes anything. Publishing the page as a claude.ai Artifact is a separate, owner-approved step.

| File | Role |
|---|---|
| `build_artifact.py` | Validates a results JSON and renders the page (standard library plus `whistle_research.foul_guard`, installed first in `main`). |
| `../bar_contract.json` | Shared with the explorer (`predictor/`): decision enum (`useful`, `real_but_below_bar`, `unsupported`, `inconclusive` = `foul_spec.DECISION_CATEGORIES`), the withheld state (`withheld` = `foul_spec.WITHHELD`, not a category), prospective states (`foul_spec.PROSPECTIVE_STATES`, withheld included), bar parameters, declared test and prospective seasons, bar-row fields and the comparison fields a withheld row may not carry, `foul_spec.SUBSETS`, `MAIN_GROUPS`, `CONTEXT_GROUPS`, and the 2025-26 coverage note. |
| `template.html` | Page shell: CSS for light and dark themes, a tooltip script, and named placeholders in double braces that `build_artifact.py` fills. It has no front matter, so the Pages build copies it unchanged. |
| `sample_results.json` | **SAMPLE — NOT RESULTS.** Synthetic placeholder numbers in the results shape. They exist only to exercise the template and mean nothing. Its season labels are `Test A`, `Test B`, `Training season 1` and the like, never a real season. |

`tests/v2/test_foul_artifact.py` checks that the contract and the builder's declared names (analyses A–P) equal the `foul_spec` constants, that the builder's decision rule equals `foul_spec.decision_category` on every combination (withheld included), and runs the self-test. It imports module constants only and never calls `specification()`.

## Run

```sh
PY=<repo>/.venv/bin/python
$PY build_artifact.py --self-test
$PY build_artifact.py --results sample_results.json --output <new path>.html [--force]
$PY build_artifact.py --bundle <results bundle dir> --output <new dir>/results.html --repo <repo>
```

Real results are read only from a results bundle written by `../ingest_results.py` (`--bundle`): `SHA256SUMS` must
list exactly `results.json` with its sha256, the directory holds nothing else, and `results.json` carries the ingest's
`bundle` block (`foul-results-bundle-v1`: every verified input with its sha256, the freeze, the decision record). For
real results the builder also requires that block, that its freeze equals `provenance`, and that each provenance
receipt is one of its verified inputs. `--results` takes sample files only.

An existing output file is never overwritten. The one exception is `--force` on a sample render. Exit code 2 means the builder refused the input, and it prints the reason.

## What the builder refuses (fails closed)

- `schema` other than `foul-predictor-results-v1`, unknown top-level keys, NaN/Infinity, reversed intervals, missing required fields, and the retired `meta.omitted_sections` key.
- A bar that differs from the approved one: threshold 0.02, a 95% interval, 2,000 resamples.
- A `bar.decision` that disagrees with the approved rule applied to the file's own numbers. Statistical condition: the upper end of the 95% interval is below 0. Practical condition: McFadden is at least 0.02, unrounded. Both are checked per test season, and the four categories follow `PROPOSED_BAR.md` (`foul_spec.decision_category`).
- **Withheld comparisons.** A test season whose comparison with the reference is withheld (row-set difference or reference nonconvergence, spec Section 6) is given as `{"season": …, "withheld": "<reason>"}`. It needs no comparison numbers and may not carry any (`delta_logloss`, `delta_logloss_ci95`, `delta_auc`, `delta_auc_ci95`, `delong_p`). Any withheld season makes the decision `withheld`, which is not one of the four categories. The builder refuses a category when a season is withheld, and `withheld` when none is.
- Analyses A–P that name anything other than the pre-registration (spec Section 10): A and C not exactly the 11 main groups (C with 5 repeats), B not exactly the context `game_clock_score` + `team_fouls_bonus` with each of the other nine groups, F not exactly the reference, the main model, the all-feature logistic, best HGB, best LightGBM and the five networks, or other paired tests than the four declared ones; a G subset outside `overall` + `foul_spec.SUBSETS`; D without the five named pairs (the four declared pairs and I(ii)'s `off_lineup_ft_pct_min` × `endgame_window`) or with more than 5 other pairs per season; more than 8 E features or 10 H top features per season; I reads other than the declared ones; a K term outside `defense_home`, `attendance`, `defense_home:attendance` (any empty-arena term is refused), or a 2025-26 L2M fit that is not reported as missing; L models other than (a) `foul_differential` + `recent_foul` and (b) `foul_differential` + `lag_1`–`lag_10`, or the two models on different rows; M extrapolation multiples other than 2 and 5; N subsets other than `overall`, `endgame`, `other`.
- Values for a season that a section reports as withheld (for example SHAP after a failed additivity check), and E partial dependence for a season whose SHAP values are withheld.
- Banned wording anywhere in the input or output: "awaiting validation", film, manual or hand audit/review.
- **Sample files** (`meta.sample: true`) that contain any real season label such as `2024-25`. A synthetic number therefore never appears beside a protected season, and the rendered sample page shows no real season label either.
- **Real files** (`meta.sample: false`) that fail any of these checks:
  - test seasons are not exactly `2024-25` then `2025-26` (from `bar_contract.json`);
  - the 2025-26 coverage note is missing or differs from the declared text (`seasons.coverage_notes`);
  - a spec, manifest, feature or replay-script digest is not a 64-hex sha256;
  - the freeze commit is not 40-hex, or the freeze tag is not `foul-spec-v1-freeze`;
  - the replay script is not `research/foul_predictors_2026_12_11/stage5/independent_replay.py`;
  - there is not exactly one receipt per test season;
  - the freeze tag is missing from `--repo` or points at a different commit (checked locally first), or is not on `origin` at that commit (`git ls-remote`);
  - the bundle carries no git anchor (`bundle.anchor`), or the anchor does not verify in `--repo`: the manifest committed at the tag and the ledger committed at the anchor's commit (reachable from `origin/main`) must have the bundle's sha256s (`../freeze_anchor.py`);
  - the bundle's replay agreement differs from the one recomputed here.

Each check is in `--self-test` (111 checks), which `tests/v2/test_foul_artifact.py` runs inside `scripts/check.py`. The self-test's real-results path uses fictitious far-future labels injected as the declared seasons, so no synthetic number sits beside a protected season.

The replay agreement (same decision, |Δ McFadden| ≤ 0.002, interval endpoints within 0.0005, float slack 1e-12) is recomputed from the numbers. A replay season given as `withheld` was not run: it is neither agreement nor disagreement, and the replay's decision is then not computed (it needs both seasons). The agreement is *reproduced* (every season within the criterion and the same decision), *not reproduced* (a compared season, or a computed decision, differs; also a season whose runner comparison is withheld while the replay gave numbers), *incomplete* (nothing compared differs, but a season was not replayed or no decision was computed) or *not run*. A disagreement is shown on the page as "Not reproduced", next to the runner's result, never replacing it.

## Results JSON (`foul-predictor-results-v1`)

All values are plain numbers. Intervals are `[low, high]`. `null` means not available and renders as a dash, never as zero. A withheld result renders as "Withheld" with its reason, never as a number. Per-season lists use the `season` key. The two test seasons keep colour slots 1 and 2 on every chart. All other samples (training out-of-fold, tuning) share slot 3 under `seasons.other_name`. Section numbers (§) and analysis letters (A–P) refer to `docs/FOUL_PREDICTOR_SPEC.md`.

| Key | Contents |
|---|---|
| `meta` | `sample` (bool), `spec_id`, `notice`, optional `withheld_sections` {section id: reason}, optional `withheld_seasons` {section id: {test season: reason}}. Any section except bar, replay and provenance may be withheld (an output the frozen code could not produce, or a step that failed or was withheld in every season), and it then renders as "This section: withheld." with the reason. A section listed in `withheld_seasons` (bar included) renders with its other season's values and names each listed season with its reason ("… results of this section: withheld."); its per-season lists then omit that season. |
| `seasons` | `test` [two labels in order], `other_name`, `coverage_notes` {test season: declared note}; required verbatim for 2025-26 in real results and shown in the hero, the bar table and the Playoffs section |
| `bar` | `threshold_mcfadden`, `interval_level`, `bootstrap_resamples`, `base_rate_training`, `decision` (a category or `withheld`), `seasons[]`: `games`, `possessions`, `mcfadden`, `mcfadden_reference`, `delta_logloss`, `delta_logloss_ci95`, `auc`, `auc_reference`, `delta_auc`, `delta_auc_ci95`, `delong_p`, `pr_auc`, `brier_skill`, `calibration_slope`, `calibration_intercept`; or a withheld row `{season, withheld, …}` without the comparison fields (§1, §6, §8, §9) |
| `model` | `family`, `config` {}, `best_iteration`, `tuning_season`, `tuning_logloss`, `tuning_calibration_slope`, `platt_applied` (§7) |
| `models` (F) | `rows[]`: `id` (`reference`, `main`, `logistic_all_features`, `best_hgb`, `best_lightgbm`, `seq_only_gru`, `seq_only_transformer`, `nn_features`, `nn_fused_gru`, `nn_fused_transformer`), optional `name`, `per_season[]`: `mcfadden`, `auc`, `delta_logloss`, `delta_logloss_ci95` (none for the reference); a row or season may be `withheld` (e.g. logistic nonconvergence). `paired[]`: `model`, `versus` (`nn_fused_gru`/`nn_fused_transformer` against `nn_features` and against `main`), `per_season[]`: `delta_logloss`, `ci95`. Each family's bar conditions are shown as descriptive only. |
| `where` (G) | `groups[]`: `title`, `rows[]`: `subset` (`overall` or a `foul_spec.SUBSETS` id), `season`, `source`, `mcfadden_train_base`, `mcfadden_subset_base`, `mcfadden_reference`, `auc`, `delta_logloss`, `delta_logloss_ci95`, `possessions` |
| `ablation` (A) | `rows[]` (the 11 main groups): `group`, `per_season[]`: `delta_logloss` (without group − full), `ci95`, `ci995` (contains `ci95`), `p_holm` |
| `add_one` (B) | `context_groups` [`game_clock_score`, `team_fouls_bonus`], `rows[]` (the other nine groups): `group`, `per_season[]`: `delta_logloss`, `ci95` |
| `permutation` (C) | `repeats` (5), `rows[]` (the 11 main groups): `group`, `per_season[]`: `mean`, `sd` |
| `shap` (D) | `sample_size` (the rows used, when every season used the same; else `null`), `sample_rows` {season: rows}, optional `withheld` {season: reason; also a failed or withheld D step}, `features[]`: `feature`, `group`, `per_season[]`: `mean_abs` |
| `interactions` (D) | `sample_size`, `sample_rows`, optional `withheld` {season: reason}, `pairs[]`: `pair` [a, b], `declared` (true for exactly the five named pairs), `per_season[]`: `mean_abs` (mean of \|Φ_jk + Φ_kj\|) |
| `pdp` (E) | `sample_size`, `sample_rows`, optional `withheld` {season: reason} (must cover every season whose SHAP values are withheld), `features[]`: `feature`, `x_label`, optional `categories[]`, `curves[]`: `season`, `x[]`, `pd[]`, `ice_centred_p10[]`, `ice_centred_p50[]`, `ice_centred_p90[]`, optional `pd_missing`. For a categorical feature, `x` is 0..k−1 indexing `categories`. The band is drawn as `pd[0]` + the centred ICE quantiles; `pd_missing` is shown separately, never on the curve. |
| `foul_types` (H) | `rows[]`: `target` (`y_shooting`, `y_nonshooting`, optional `y_any`), `label`, `per_season[]`: `mcfadden`, `auc`, `base_rate`, `top_features[]` (≤ 10) or `top_features_withheld` (reason) |
| `players` (I) | `min_possessions`, `bootstrap_refits`, optional `lambda`, `groups[]` (`defense`, `offense`): `role`, `label`, `top[]`/`bottom[]`: `name`, `effect`, `ci95`, `possessions`; `replication[]`: `season`, `pearson`, `spearman`, `n_players`. `reads[]`: `read` (`bigs`, `hack_a_player`, `intentional_fouling_when_trailing`, `star_usage`), `feature` (exactly the declared features of the read), `per_season[]`: `mean_abs_shap` (SHAP reads only, absent where SHAP is withheld) and a curve as in `pdp`, or `empty` (reason). The `lineup_profiles` ablation and the `off_lineup_ft_pct_min` × `endgame_window` interaction are read from A and D. |
| `referees` (J) | `variance[]`: `sample`, `source`, `s_official`, `s_official_ci95` [low, high or `null` when the profile interval reaches the bound 3], `s_game`, `games`, `officials`, `games_unknown_crew`, optional `s_official_vb` (variational cross-check only), `official_at_lower_bound`, `game_at_lower_bound` (the runner's flags), optional `share` (the runner's value) and `share_note`. The page computes s_o² and, when neither standard deviation is at its lower bound, the share 3 s_o² / (3 s_o² + s_g²); at the bound the share is "not identified", never a number or part of the title. `officials_fit` (text), `officials_top[]`/`officials_bottom[]`: `name`, `conditional_mode`, `conditional_sd`, `games`. `pbp_sensitivity[]`: `season`, `delta_logloss`, `ci95` (or `withheld`). The crew rows of `ablation`/`add_one` are reused. |
| `crowd` (K) | `selection_note`, `l2m_fits[]` in order: pooled training (`season: null`), the first test season (regular season only), the second test season (`missing`: reason); each fitted set has `games`, `possessions`, `rows_dropped_missing_context`, `terms[]`: `term`, `estimate`, `ci95`, optional `dropped_terms[]`: `term`, `reason`. `home_by_season[]`: `season`, `note`, `estimate`, `ci95`. `season_contrast`: `estimate`, `ci95` (defense_home × 1{season = 2020-21} in the pooled training model) |
| `history` (L) | `models[]`: `model` (`stage5_comparable`, `lags`), `fits[]`: `season`, `rows`, `rows_excluded`, `terms[]`: `term`, `estimate`, `ci95`, `se_cluster`, optional `dropped_terms[]`. `group_added[]`: `season`, `delta_logloss`, `ci95` (or `withheld`) |
| `learning_curve` (M) | `fractions`, `seeds`, `points[]`: `eval_set`, `n_possessions` (mean over seeds; the curve's n), `n_games`, `skill_mean`, `skill_min`, `skill_max`. `fit[]`: `eval_set`, `a`, `b`, `c`, `n_scale` for skill(n) = a − b·(n / n_scale)^(−c). `extrapolation[]`: `eval_set`, `multiple` (2 or 5), `skill`, `ci95`, `failed_fits`. `extrapolation_note` |
| `calibration` (N) | `bins`, `reliability[]`: `season`, `bins[]`: `mean_pred`, `observed`, `n`. `classification` {`threshold`, `threshold_source`, `rows[]`: `season`, `subset` (`overall`, `endgame`, `other`), `precision`, `recall`, `f1`, `tn`, `fp`, `fn`, `tp`} |
| `playoffs_descriptive` (O) | `label`, `games`, `possessions`, `mcfadden`, `mcfadden_reference`, `auc`, `auc_reference`, `pr_auc`, `brier_skill`, `delta_logloss`, `ci95` |
| `replay` (P) | `script`, `script_sha256`, `decision_replay` (a category or `withheld`), optional `decision_computed` (false when the replay computed no decision; default: every season replayed), `seasons[]`: `season`, `mcfadden_replay`, `ci_replay`, or `withheld` (reason: the replay did not run) |
| `provenance` | `spec_id`, optional `spec_version`, `spec_sha256`, `freeze_tag`, `freeze_commit`, `manifest_sha256`, `feature_table_digest`, `cohort_ledger_sha256`, `modules` {name: sha256}, `environment` {component: version}, `receipts[]`: `season`, `receipt_sha256` (`null` with `status: aborted` for a hard-killed scoring, which writes no receipt), `scored_at_utc` (§3, §12) |
| `bundle` | written by `../ingest_results.py`; required for real results: `version`, `kind` (`study` or `synthetic-dry-run`), `freeze`, `ledger_sha256`, `anchor` (study bundles: the git anchor of `../freeze_anchor.py`), `decision`, `inputs[]` (`role`, `path`, `sha256`, `bytes`, `expected_from`), `checks[]`, and the paper's and explorer's extras (`primary`, `replay`, `predictions`, `games`, `withheld`) |

The page also records the sha256 of the results file, the template and the builder.

## Page design

- The page uses the explorer's own type and colours: Barlow Condensed, IBM Plex Sans, and a navy band. Series colours are the dataviz reference slots 1–3. These passed `validate_palette.js` against all pairs on white, `#0c1724` and `#142a43`. Light mode gives a contrast WARN for slots 2–3, so every chart also prints its values as text or in a table view.
- Marker shape carries season identity too (circle, square, diamond), so colour is never the only cue.
- The charts are HTML rows positioned by percentage, plus SVG with `preserveAspectRatio="none"` and non-scaling strokes. Text is never scaled. Narrow containers switch layout through container queries.
- The page has no script library and makes no external request: it uses system fonts (no web fonts), so opening it sends nothing to a third party. All input text is HTML-escaped.
- A sample page carries a full-width "SAMPLE — NOT RESULTS" strip, the same label in the hero and on every section and in the footer, and "Sample" in the page title.
- The sample stamp and strip use a soft red (`#f6c9c4`), not amber, so the navy hero does not pair with amber (the artifact guide's leave-out list).
- Withheld results (a test season's comparison, a section, a model, SHAP for a season) show "Withheld" with the reason in a muted, left-ruled note; they are never drawn as a mark or printed as zero.
- Section titles make a claim only when the numbers support it: the feature-group title names a group only when its 95% interval lies above 0 in both seasons (never when a season is missing); model-family and player titles are neutral (no family skill intervals and no declared replication threshold); the referee title states the officials' share as a point estimate, and only for fit sets where no variance component is at its lower bound; the learning-curve title says "(descriptive)" and reports the declared 2× extrapolation.
- Subset labels avoid season labels ("Rule era 1 (first training season)"), so a sample page never shows a real season; the subset id is printed beside each label in the numbers tables.
