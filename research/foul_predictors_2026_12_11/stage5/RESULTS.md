# Stage 5 results: foul-predictor-v1.1

Recorded 2026-12-14 UTC (2026-12-13 US Eastern) from the Stage 5 outputs and the verification files listed in §5. Nothing was rerun, refit or changed to write it; the one new computation is the post hoc completion of analysis O in §3, which is labelled **post hoc, not pre-registered**.

**State.** Stage 5 is *implemented* (the frozen runner scored both test seasons once) and *automated-verified* (independent replay, independent rederivation, analyses review and integrity audit, §5). The results are **committed to the public repository** (pushed branch `codex/foul-stage5-record`, PR #32) and **released on the project site** by the owner's decision of 2026-12-14 UTC (2026-12-14 US Eastern) (`docs/DECISIONS.md`, "Release on the project site"). The Stage 6 paper carries them and is released with them; the explorer carries them and is released with PR #34; the private results artifact is built into ignored `output/` and is not on the site. Dates and times in this file are UTC, as in the ledger.

**What these numbers are.** They are retrospective held-out evaluations of **recorded** defensive-foul calls. Both test seasons were at least partly exposed before this study (spec §15; §6 below). The numbers say nothing about whether a call was correct, about referee intent, or about causes.

**Freeze.**
- Tag `foul-spec-v1-freeze`, commit `2fd449d`.
- Manifest `research/foul_predictors_2026_12_11/freeze/freeze_manifest.json`, sha256 `2eb17af6...`.
- Spec `docs/FOUL_PREDICTOR_SPEC.md`, foul-predictor-v1.1, `spec_sha256` `520b5efd...`.
- Bar: `research/foul_predictors_2026_12_11/PROPOSED_BAR.md`.

**Paths.** All paths are relative to the repository root. `output/` is gitignored and exists only in the operator's checkout; the sha256 of the record files are pinned in `research/foul_predictors_2026_12_11/stage5/records.json` and, for every runner output, in the committed ledger `research/foul_predictors_2026_12_11/results/scoring_ledger.json`.

**2025-26 playoff coverage note.** It applies to every 2025-26 number below (marked †).
- 2025-26 includes only 31 early-round playoff games.
- The archive holds 60 of the 85 playoff games. It is cut by date (it ends 2026-05-09; the missing games run 2026-05-10 to 2026-06-13), not by outcome.
- Round 1 is complete. Round 2 is partial (CLE-DET missing 4 games, MIN-SAS 3, LAL-OKC 1, NYK-PHI 1).
- The conference finals (OKC-SAS, CLE-NYK) and the Finals (NYK-SAS) are missing.
- 31 of the 60 archived games pass `whole_game_quality_filter_v1`. The owner accepted this on 2026-12-11.
- Source: `output/foul-study/stage5/2025-26/primary/result.json` `coverage_note`; spec §5 and §15.

---

## 1. Primary analysis (spec §8, bar in PROPOSED_BAR.md)

**Rule.** A season meets the bar only if both conditions hold:
- **Practical:** McFadden skill ≥ 0.02 over the pooled training base rate.
- **Statistical:** the two-sided 95% whole-game percentile bootstrap interval of the mean per-possession log-loss difference (main − reference) lies entirely below 0. It uses 2,000 resamples with stream `[SEED, k]`.

The rule is applied to each test season separately.

**Inputs.**
- Training base rate (`y_any`, pooled 2020-21 to 2023-24 regular season + playoffs): 0.16775324700142047, from 627,964 rows in 3,174 games.
- Main model: LightGBM. No recalibration was chosen (`p_main == p_main@raw`).
- Reference: plan-stage5-v1 Model A, refit on the same training rows.

| | 2024-25 (k=1) | 2025-26 (k=2) † |
|---|---|---|
| Rows / games | 166,332 / 838 (7,522 playoff rows, 39 games) | 149,122 / 746 (5,940 playoff rows, 31 games) |
| Season foul rate | 0.16266 | 0.17162 |
| Mean log loss: main / reference / base | 0.4357093 / 0.4413723 / 0.4441524 | 0.4514746 / 0.4565224 / 0.4585062 |
| **McFadden skill, main** | **0.0190097** | **0.0153360** |
| McFadden skill, reference | 0.0062593 | 0.0043266 |
| **Δ mean log loss (main − ref)** | **-0.0056631** | **-0.0050478** |
| **95% bootstrap interval of Δ** | **[-0.0061662, -0.0051302]** | **[-0.0055754, -0.0044822]** |
| Practical condition (skill ≥ 0.02) | **FALSE** (0.01901) | **FALSE** (0.01534) |
| Statistical condition (upper < 0) | **TRUE** | **TRUE** |
| Season result | Bar not met: statistical condition met (lower log loss than the reference), skill below 0.02 | Bar not met: statistical condition met (lower log loss than the reference), skill below 0.02 |

**Overall decision category: `real_but_below_bar`.** The rule reads: "the statistical condition holds in both seasons, but McFadden skill is below 0.02 in at least one". Here skill is below 0.02 in both seasons.

Sources:
- `output/foul-study/stage5/2024-25/primary/result.json`
- `output/foul-study/stage5/2025-26/primary/result.json`
- `output/foul-study/stage5/decision/decision.json` (decided 2026-12-14T00:54:41Z, sha256 `9caf8b44...`)

**Descriptive extras, not part of the bar.** The primary files also hold:
- a 99.5% interval of Δ: 2024-25 [-0.0064319, -0.0049000]; 2025-26 [-0.0057840, -0.0042044];
- a bootstrap p-value of 0.0009995 in both seasons;
- a skill interval, labelled `undeclared_descriptive` by the runner: 2024-25 [0.017508, 0.020547]; 2025-26 [0.013765, 0.016931].

The 2024-25 skill interval straddles 0.02. That does not change the practical condition: the pre-registered rule compares the point estimate with 0.02.

---

## 2. Secondary metrics (spec §9; reported, not pass/fail)

Source: `output/foul-study/stage5/<season>/secondary_metrics/result.json`. The main model's numbers (overall, end game, other) also appear in `analysis_N`, with max |diff| = 0; `analysis_N` holds no reference-model numbers.

| Metric | 2024-25 main | 2024-25 ref | 2025-26 main † | 2025-26 ref † |
|---|---|---|---|---|
| ROC AUC | 0.58122 [0.57779, 0.58473] | 0.55654 [0.55287, 0.56015] | 0.57432 [0.57037, 0.57854] | 0.54817 [0.54440, 0.55203] |
| Paired ΔAUC (main − ref), primary draws | +0.02468 [0.02165, 0.02764] | | +0.02616 [0.02307, 0.02909] | |
| DeLong ΔAUC (sensitivity only; treats possessions as independent) | +0.02468, z 16.08, p 3.4e-58 | | +0.02616, z 16.59, p 8.3e-62 | |
| PR AUC | 0.22239 | 0.19211 | 0.22853 | 0.19768 |
| Prevalence baseline (PR AUC lift) | 0.16266 (lift 1.367) | (lift 1.181) | 0.17162 (lift 1.332) | (lift 1.152) |
| Brier | 0.133605 | 0.135483 | 0.139891 | 0.141620 |
| Brier skill vs training base rate | 0.019266 | 0.005482 | 0.016128 | 0.003968 |
| Calibration intercept | +0.0380 | -0.0384 | **+0.1026** | +0.0316 |
| Calibration slope | 0.9928 | 0.9113 | 0.9333 | 0.7813 |
| Classification at t = 0.155934 (training out-of-fold, F1-max): precision / recall / F1 | 0.194 / 0.589 / 0.292 | 0.178 / 0.667 / 0.282 | 0.199 / 0.578 / 0.296 | 0.187 / 0.651 / 0.290 |
| Confusion (tp, fp, fn, tn) | 15,944; 66,385; 11,112; 72,891 | 18,049; 83,102; 9,007; 56,174 | 14,783; 59,370; 10,810; 64,159 | 16,655; 72,478; 8,938; 51,051 |

**Reading the calibration rows.** The main model is close to calibrated in 2024-25. In 2025-26 it under-predicts: intercept +0.103, so observed rates sit above predicted rates in every reliability bin. For example, the top bin has mean predicted 0.241 against observed 0.252, and the bottom bin 0.089 against 0.102.

**End game vs other.** The end game is period ≥ 4 and clock ≤ 180 s. Values are model / reference; intervals use subset streams `[SEED, k, 1000/1001]`.

| | 2024-25 end game (10,976 rows) | 2024-25 other (155,356) | 2025-26 end game † (9,711) | 2025-26 other † (139,411) |
|---|---|---|---|---|
| Foul rate | 0.2051 | 0.1597 | 0.2130 | 0.1687 |
| McFadden skill | 0.1040 / 0.0190 | 0.0120 / 0.0052 | 0.1028 / 0.0223 | 0.0083 / 0.0029 |
| ROC AUC | 0.6646 / 0.5830 | 0.5730 / 0.5504 | 0.6628 / 0.5754 | 0.5656 / 0.5423 |
| ΔAUC [95%] | +0.0816 [0.0682, 0.0960] | +0.0226 [0.0195, 0.0258] | +0.0873 [0.0740, 0.1001] | +0.0234 [0.0203, 0.0266] |
| Δ log loss [95%] | -0.04354 [-0.04952, -0.03800] | -0.00299 [-0.00336, -0.00258] | -0.04223 [-0.04795, -0.03638] | -0.00246 [-0.00289, -0.00204] |
| PR AUC (lift) | 0.4208 (2.05) / 0.2409 | 0.1973 (1.24) / 0.1821 | 0.4286 (2.01) / 0.2456 | 0.2037 (1.21) / 0.1879 |
| Calibration intercept / slope (main) | +0.012 / 1.017 | +0.040 / 0.988 | +0.080 / 1.020 | +0.104 / 0.891 |
| Calibration intercept / slope (ref) | -0.139 / 1.017 | -0.029 / 0.962 | -0.081 / 0.911 | +0.041 / 0.785 |
| Brier skill (model / ref) | 0.1247 / 0.0173 | 0.0101 / 0.0045 | 0.1224 / 0.0208 | 0.0072 / 0.0026 |
| Precision / recall / F1 at t = 0.155934, main | 0.240 / 0.845 / 0.374 | 0.189 / 0.566 / 0.283 | 0.251 / 0.833 / 0.385 | 0.194 / 0.555 / 0.288 |
| Precision / recall / F1 at t = 0.155934, ref | 0.209 / 0.980 / 0.345 | 0.175 / 0.639 / 0.275 | 0.217 / 0.971 / 0.355 | 0.183 / 0.623 / 0.283 |

The 10-bin reliability tables and confusion matrices for every part are in the files. The subset files also carry the bar-rule flags that `foul_eval.bar_test` returns. A subset is never a bar test, so those flags are descriptive only.

---

## 3. Analyses A-P (spec §10)

**Conventions.**
- Intervals are 95% unless stated.
- "Δ" is a mean per-possession log-loss difference, computed on the primary draw matrix where §8 says so.
- All variant contrasts use raw probabilities.
- 2025-26 entries are †.
- Source for each analysis: `output/foul-study/stage5/<season>/analysis_<X>/result.json`.

### A. Drop-group refit ablation

**Asked:** does held-out log loss get worse when each of the 11 main groups is removed? The statistic is without − full, so a positive value means the group adds information. Holm adjustment is across the 11 groups.

**Found:** in both seasons, removing `game_clock_score`, `team_fouls_bonus`, `possession_start` or `lineup_player_rates` worsens held-out log loss (Holm p ≤ 0.018). In 2025-26, removing `schedule_setting` or `referee_crew` *lowers* held-out log loss: those groups hurt the model in that season.

| Group | 2024-25 Δ [95%], Holm p | 2025-26 † Δ [95%], Holm p |
|---|---|---|
| game_clock_score | +0.001294 [+0.001078, +0.001501], 0.011 | +0.001061 [+0.000852, +0.001276], 0.011 |
| team_fouls_bonus | +0.000548 [+0.000397, +0.000693], 0.011 | +0.000523 [+0.000369, +0.000671], 0.011 |
| possession_start | +0.000481 [+0.000323, +0.000641], 0.011 | +0.000272 [+0.000114, +0.000431], 0.018 |
| lineup_player_rates | +0.000415 [+0.000257, +0.000561], 0.011 | +0.000325 [+0.000160, +0.000491], 0.011 |
| endgame_pressure | +0.000114 [-0.000013, +0.000246], 0.511 | +0.000155 [+0.000022, +0.000279], 0.115 |
| schedule_setting | +0.000073 [-0.000094, +0.000230], 1.0 | **-0.000525 [-0.000687, -0.000363], 0.011** |
| lineup_profiles | +0.000044 [-0.000063, +0.000160], 1.0 | +0.000042 [-0.000077, +0.000170], 0.596 |
| player_foul_trouble | +0.000025 [-0.000085, +0.000138], 1.0 | +0.000060 [-0.000052, +0.000170], 0.596 |
| game_flow | +0.000018 [-0.000104, +0.000134], 1.0 | -0.000099 [-0.000225, +0.000023], 0.336 |
| referee_crew | -0.000009 [-0.000117, +0.000089], 1.0 | **-0.000170 [-0.000265, -0.000073], 0.014** |
| team_prior_rates | -0.000003 [-0.000100, +0.000099], 1.0 | -0.000096 [-0.000192, +0.000003], 0.224 |

99.5% intervals are in the files. In 2025-26, `endgame_pressure`'s 99.5% interval includes 0.

### B. Context plus one group

**Asked:** how much does each of the other 9 groups add on its own over the context trees (`game_clock_score` + `team_fouls_bonus`)? The statistic is context+group − context, so a negative value means the group adds information. Only 95% intervals are declared.

**Found:** lineup player rates and lineup profiles add the most in both seasons. `schedule_setting` adds nothing in 2024-25 and hurts in 2025-26. `referee_crew` changes sign between the seasons: a small gain in 2024-25, a loss in 2025-26.

| Group | 2024-25 Δ [95%] | 2025-26 † Δ [95%] |
|---|---|---|
| lineup_player_rates | -0.000738 [-0.000940, -0.000527] | -0.000752 [-0.000994, -0.000504] |
| lineup_profiles | -0.000361 [-0.000554, -0.000182] | -0.000564 [-0.000804, -0.000332] |
| possession_start | -0.000268 [-0.000468, -0.000072] | -0.000045 [-0.000248, +0.000163] |
| referee_crew | -0.000066 [-0.000133, -0.000003] (small gain) | +0.000096 [+0.000028, +0.000164] (worse) |
| team_prior_rates | -0.000082 [-0.000185, +0.000024] | -0.000119 [-0.000229, -0.000013] |
| game_flow | -0.000032 [-0.000131, +0.000061] | +0.000104 [+0.000006, +0.000212] (worse) |
| schedule_setting | +0.000017 [-0.000137, +0.000179] | **+0.000783 [+0.000617, +0.000945]** (worse) |
| endgame_pressure | -0.000031 [-0.000108, +0.000044] | -0.000058 [-0.000135, +0.000019] |
| player_foul_trouble | -0.000041 [-0.000134, +0.000050] | -0.000053 [-0.000158, +0.000052] |

The context-only skill is not a stored Stage 5 number. The analyses review recomputed it as 0.01569 (2024-25) and 0.01399 (2025-26); see `output/foul-study/stage5_review/analyses_review/recompute_<season>.json`.

The B file also lists unadjusted p-values. They are undeclared and are not used for inference here.

### C. Grouped permutation importance (descriptive)

**Asked:** how much does log loss rise when one group's columns are permuted jointly? Each group gets 5 repeats, using stream `[SEED, k, 2000]`.

**Found:** the same top order in both seasons. The groups are correlated, so this is descriptive only. Values are mean increase [min, max over repeats].

| Group | 2024-25 | 2025-26 † |
|---|---|---|
| game_clock_score | 0.006575 [0.006247, 0.007000] | 0.006222 [0.005926, 0.006527] |
| endgame_pressure | 0.004049 [0.003883, 0.004229] | 0.003943 [0.003797, 0.004069] |
| lineup_player_rates | 0.001343 [0.001214, 0.001511] | 0.001224 [0.001129, 0.001286] |
| game_flow | 0.001189 [0.001084, 0.001341] | 0.001043 [0.001004, 0.001131] |
| team_fouls_bonus | 0.001072 [0.001047, 0.001128] | 0.001032 [0.000950, 0.001099] |
| possession_start | 0.000907 [0.000863, 0.000978] | 0.000753 [0.000637, 0.000910] |
| lineup_profiles | 0.000314 | 0.000354 |
| player_foul_trouble | 0.000275 | 0.000324 |
| schedule_setting | 0.000095 | 0.000051 |
| team_prior_rates | 0.000043 | 0.000087 |
| referee_crew | 0.000048 [0.000013, 0.000076] | 0.000019 [-0.000052, 0.000057] |

### D. SHAP

**Asked:** exact TreeSHAP on the main booster's raw log-odds: a 50,000-row sample for importance and a 5,000-row sample for interactions.

**Found:**
- The additivity checks pass. Max error is 1.8e-14 (2024-25) and 1.7e-14 (2025-26) for SHAP values, and ≤1.3e-14 for interaction values. Expected value: -1.64012.
- Top features by mean |SHAP| (2024-25 / 2025-26):

| Feature | 2024-25 | 2025-26 |
|---|---|---|
| game_seconds_left | 0.0801 | 0.0800 |
| prev_end | 0.0610 | 0.0603 |
| offense_margin | 0.0498 | 0.0506 |
| off_lineup_draw_sum | 0.0439 | 0.0457 |
| era_2024b | 0.0437 | 0.0430 |
| def_lineup_commit_sum | 0.0425 | 0.0436 |
| clock | 0.0419 | 0.0425 |
| off_committed_so_far | 0.0389 | 0.0390 |
| foul_differential | 0.0327 | 0.0349 |
| game_possessions_so_far | 0.0252 | 0.0248 |

- Named interactions (mean |total interaction|, 2024-25 / 2025-26):
  - defense_in_penalty × clock: 0.0094 / 0.0096
  - foul_differential × clock: 0.0036 / 0.0036
  - clock × offense_margin: 0.0019 / 0.0019
  - deficit_vs_time × clock: 0.0014 / 0.0016
  - off_lineup_ft_pct_min × endgame_window: 0.0 / 0.0. This one is structurally zero: the booster never splits on `endgame_window`.
- Top-5 pairs: prev_end × era_2024b (0.0165 / 0.0164), game_seconds_left × era_2024b (0.0148 / 0.0153), prev_end × era_2022 (0.0128 / 0.0124), possessions_left_est × late_close (0.0091 / 0.0094), game_seconds_left × foul_differential (0.0080 / 0.0084).

**Interpretation caveat: `era_2024b`.**
- `era_2024b` (played on or after 2024-02-01), like `era_2021` and `era_2022`, equals 1 on every test row. In training it is 1 only on the 45.3% of 2023-24 possessions after 2024-02-01 (spec §7), so what the booster attached to it was learned from about half of one season.
- On the test rows its SHAP is close to a constant downward shift: mean SHAP -0.0434 / -0.0427 against mean |SHAP| 0.0437 / 0.0430. Its two large interaction pairs (with `prev_end` and `game_seconds_left`) change how those features enter every test prediction alike.
- None of this separates one test possession from another, and the test seasons cannot show whether it reflects a rule or officiating change: no test row has `era_2024b` = 0. Its 5th / 6th rank is therefore not evidence that the era predicts fouls in these seasons. The same holds for `era_2022` in H.
- The shift points the same way as the lower post-February-2024 training foul rate (0.1575, against 0.1678 for all training rows). The 2025-26 rate is 0.1716 and the main model under-predicts that season (§2). This is consistent with a level learned from a short window; no cause is claimed.

### E. Partial dependence and ICE (descriptive)

**Asked:** partial dependence (PD) of the top 8 SHAP features on a 20,000-row sample.

**Found:** for the seven features that vary on the test rows, partial-dependence ranges are 0.016-0.051 in probability; `era_2024b` is constant there and its range is 0. Values are 2024-25 / 2025-26.
- `game_seconds_left`: 0.0506 / 0.0508. The prediction rises from 0.127 at the top grid value (2,747 / 2,742 s left) to 0.178 at the bottom one (135 / 143 s).
- `prev_end`: 0.0285 / 0.0285. Highest after a live-ball turnover (0.168) or a missed FG (0.165); lowest after an offensive foul (0.140 / 0.139).
- `offense_margin`: 0.0262 / 0.0283. Higher when the offense trails (0.172 at -20, 0.146 at +19).
- `def_lineup_commit_sum`: 0.0258 / 0.0251.
- `clock`: 0.0251 / 0.0220.
- `off_lineup_draw_sum`: 0.0220 / 0.0236.
- `off_committed_so_far`: 0.0159 / 0.0157.
- `era_2024b`: 0 (one grid value; see the D caveat).
- The files also hold the centred ICE quantiles (10th/50th/90th) at each grid value and, for `off_lineup_draw_sum` and `def_lineup_commit_sum`, the separate all-missing PD value (0.1566 / 0.1566 and 0.1537 / 0.1517).

### F. Model families on identical rows

**Asked:** how do the other model families compare with the main model, and does raw event history add information? Bar flags here are descriptive and never change the decision.

**Found:** the main model (equal to `lightgbm_best`) has the lowest log loss (highest skill) in both seasons. It does not lead on every rank metric: `nn_fused_gru` has a slightly higher ROC AUC in 2024-25 (0.5825 vs 0.5812) and a higher PR AUC in both seasons (0.2253 vs 0.2224; 0.2308 vs 0.2285). Every family beats the reference on log loss, and none reaches 0.02. Event history helps the networks, but the fused networks' log loss stays above the main model's.

**Correction, 2026-12-23 (after the fact):** 69% (2024-25) and 77% (2025-26) of `nn_fused_gru`'s gain over `nn_features` comes from about 170 possessions per season in which the feed names no stealer, which hints at a foul about to be called. Without them the gain is -0.00058 [-0.00084, -0.00030] and -0.00040 [-0.00067, -0.00012], and `nn_fused_gru` no longer leads the main model on any metric. The fused transformer's gain barely changes (-0.00060 and -0.00199), the main model's gain over the reference is slightly larger (-0.00575 and -0.00515), and the decision does not change. Nothing was refitted; see `docs/paper/FOUL_PAPER.md` Section 6.6 and `research/foul_simulator_2026_12_23/feed_artifact.json`.

| Model | 2024-25 skill / AUC / Δ vs ref [95%] | 2025-26 † skill / AUC / Δ vs ref [95%] |
|---|---|---|
| main = lightgbm_best | 0.01901 / 0.5812 / -0.00566 [-0.00617, -0.00513] | 0.01534 / 0.5743 / -0.00505 [-0.00558, -0.00448] |
| hgb_best | 0.01872 / 0.5803 / -0.00554 [-0.00604, -0.00501] | 0.01517 / 0.5735 / -0.00497 [-0.00549, -0.00442] |
| nn_fused_gru | 0.01719 / 0.5825 / -0.00485 [-0.00545, -0.00425] | 0.01143 / 0.5733 / -0.00326 [-0.00396, -0.00259] |
| nn_fused_transformer | 0.01459 / 0.5738 / -0.00370 [-0.00411, -0.00330] | 0.01212 / 0.5662 / -0.00357 [-0.00402, -0.00313] |
| nn_features | 0.01304 / 0.5748 / -0.00301 [-0.00357, -0.00245] | 0.00762 / 0.5669 / -0.00151 [-0.00212, -0.00091] |
| logistic_all | 0.00968 / 0.5694 / -0.00152 [-0.00190, -0.00114] | 0.00529 / 0.5606 / -0.00044 [-0.00086, -0.0000008] |
| seq_only_transformer | 0.00965 / 0.5644 / -0.00150 [-0.00197, -0.00103] | 0.00704 / 0.5549 / -0.00124 [-0.00174, -0.00076] |
| seq_only_gru | 0.00942 / 0.5671 / -0.00140 [-0.00184, -0.00096] | 0.00870 / 0.5573 / -0.00200 [-0.00243, -0.00156] |

Paired tests:

| Pair | 2024-25 | 2025-26 † | Reading |
|---|---|---|---|
| nn_fused_gru − nn_features | -0.00184 [-0.00217, -0.00150] | -0.00175 [-0.00211, -0.00139] | Event history adds information |
| nn_fused_transformer − nn_features | -0.00069 [-0.00104, -0.00036] | -0.00207 [-0.00242, -0.00172] | Event history adds information |
| nn_fused_gru − main | +0.00081 [+0.00038, +0.00127] | +0.00179 [+0.00128, +0.00225] | Main is better |
| nn_fused_transformer − main | +0.00196 [+0.00164, +0.00229] | +0.00147 [+0.00113, +0.00180] | Main is better |

### G. Where predictability lives

**Asked:** where in the game is the model's skill? Skill is against the training base rate; Δ is main − ref with 95% intervals from subset streams.

**Found:** skill is concentrated in the end game and overtime, and in Q1 and Q4. Q2 and Q3 are weakest. Values are 2024-25 / 2025-26 †.
- End game: 0.1040 / 0.1028 (0.0959 / 0.0909 against the subset base rate). AUC 0.665 / 0.663.
- Other possessions: 0.0120 / 0.0083.
- By period:
  - Q1: 0.0270 / 0.0163
  - Q2: 0.0090 / 0.0059
  - Q3: 0.0080 / 0.0057
  - Q4: 0.0306 / 0.0312, with Δ -0.01201 [-0.01362, -0.01040] / -0.01100 [-0.01273, -0.00937]
  - Overtime (35 / 31 games): 0.1121 / 0.1079, with Δ -0.04911 [-0.07748, -0.02019] / -0.05294 [-0.07497, -0.03092]
- Regular season: 0.0192 / 0.0149.
- Playoffs (39 / 31 games): 0.0144 / 0.0249, with Δ -0.00429 [-0.00705, -0.00158] / -0.00828 [-0.01094, -0.00567].
- Rule eras: the three earlier eras are unavailable on the test seasons and are recorded with a reason ("fewer than two games or one outcome class"). `era_post_shift` equals the whole season.
- Training out-of-fold (labelled out-of-fold, not held-out): overall 0.0217 (AUC 0.589). By season, 2020-21 0.0241, 2021-22 0.0222, 2022-23 0.0193, 2023-24 0.0214. End game 0.1193.

### H. Foul types

**Asked:** how predictable are shooting and non-shooting fouls separately? Base rates are the training rates for each target: shooting 0.09851, non-shooting 0.07422.

**Found:** non-shooting fouls are more predictable than shooting fouls in both seasons. Values are 2024-25 / 2025-26 †.
- `y_nonshooting`: skill 0.03650 / 0.03130; AUC 0.6048 / 0.5970.
  - Top features: game_seconds_left, era_2022 (a constant on test rows; see the D caveat), prev_end, def_lineup_commit_sum, foul_differential.
- `y_shooting`: skill 0.00897 / 0.00790; AUC 0.5671 / 0.5631.
  - Top features: prev_end, offense_margin, off_lineup_fta_rate_sum (first in 2025-26), game_seconds_left, clock.
- Spec §10H reports the top features "under D's additivity check". The H files record no additivity error for the shooting and non-shooting models. The analyses review recomputed it: ≤1.2e-14 for both targets in both seasons, with identical top-10 lists (`output/foul-study/stage5_review/analyses_review/recompute_h_shap.py`). The additivity evidence for H therefore rests on that recompute, not on the stored files.

### I. Players

**(i) Player on-court effects.** This is a ridge logistic regression with an offset from the main model without lineup groups.
- λ = 300, the cross-validation minimum.
- Training out-of-fold: 401 defenders and 399 offensive players. Bootstrap intervals exclude 0 for 93 defenders and 104 offensive players.
- Test fits: 129 / 124 players (2024-25) and 86 / 80 (2025-26 †).
- Training-to-test replication covers players eligible under both rules (118 / 114 in 2024-25; 63 / 59 in 2025-26):
  - 2024-25: defense Pearson 0.291 (Spearman 0.284); offense 0.511 (0.529).
  - 2025-26 †: defense 0.189 (0.197); offense 0.287 (0.350).
- Test-season player intervals that exclude 0: 25 defenders and 25 offensive players (2024-25); 15 and 20 (2025-26 †). The top and bottom 20 per side, with intervals, are in the file.
- These coefficients are associations between a player being on court and recorded calls, given the offset model. They say nothing about how players play or how officials treat them.

**(ii) Lineup profiles.**
- Bigs: `def_lineup_reb_share_max` has the largest mean |SHAP| (0.0205 in both seasons) and a PD range of 0.0128 / 0.0129. The other three bigs measures have mean |SHAP| ≤ 0.0074.
- The `lineup_profiles` drop-group (A) includes 0: +0.000044 [-0.000063, +0.000160] / +0.000042 [-0.000077, +0.000170].
- Hack-a-player (PDP of `off_lineup_ft_pct_min` at clock > 120): flat, range 0.0017 / 0.0014.
- Intentional fouling when trailing: the end-game PDP of `off_lineup_ft_pct_min` (1,313 / 1,239 rows) is flat, range 0.0015 / 0.0013. The declared SHAP interaction `off_lineup_ft_pct_min` × `endgame_window` is a **structural zero**: the booster never splits on `endgame_window`, so this SHAP read carries no information. Only the flat PDP is informative.

**(iii) Stars and usage.**
- Mean |SHAP|: `off_star` 0.0004, `def_star` 0.0023 / 0.0022, `off_lineup_usage_max` 0.0024 / 0.0026.
- PD ranges are ≤ 0.0007.

### J. Referees

Crews are the metadata crews. Unknown-crew games are excluded: 1 per test season (193 / 185 rows) and 3 in training (622 rows).

**(i) Variance component (Laplace fit).** s_o is the officials' SD; s_g is the game SD; the share is the officials' share of between-game variance.

| Fit | s_o [95% profile interval] | s_g | Share | Officials |
|---|---|---|---|---|
| Training (out-of-fold offsets) | 0.0219 [0.0167, 0.0282] | 1e-4, at the lower bound | 0.99999, near 1 by construction | 92 |
| 2024-25 | 0.0293 [0.0178, 0.0413] | 0.0393 | 0.625 | 77 |
| 2025-26 † | 0.0137 [0, 0.0280] | at the lower bound | near 1 by construction | 83 |

The VB cross-check (variational Bayes; a cross-check only) did not converge in training or 2025-26; this is recorded. It converged in 2024-25 (0.0300).

s_o measures how much recorded-call rates vary between officials after the offset. It is not a measure of bias or of call accuracy.

**(ii) Per-official conditional modes.**
- 2024-25: range -0.044 to +0.034.
- 2025-26: -0.015 to +0.014.
- Training: -0.058 to +0.040.

**(iii) Held-out value of crew features.** These are the `referee_crew` rows of A (without − full) and B (context+crew − context):
- 2024-25: A -0.000009 [-0.000117, +0.000089] includes 0, so crew features add nothing given the other groups. B -0.000066 [-0.000133, -0.000003]: added alone to the context, they lower held-out log loss by a very small amount (unadjusted; the upper end is close to 0).
- 2025-26 †: A -0.000170 [-0.000265, -0.000073] (removing them lowers log loss) and B +0.000096 [+0.000028, +0.000164] (adding them raises it). In this season crew features worsen held-out log loss in both contrasts.

**(iv) Play-by-play crews everywhere** (the main model refit with the `crew_pbp_sensitivity` columns in place of `referee_crew`; refit − main, so negative favours the refit):
- 2024-25: -0.000036 [-0.000125, +0.000047] (includes 0).
- 2025-26 †: -0.000136 [-0.000232, -0.000044]: the refit with play-by-play crews in training too has lower held-out log loss than the main model.

### K. Crowd (L2M attendance subset)

**L2M model.** The subset is close games with a Last Two Minute report and recorded attendance. It is selected and not representative.
- Training (897 games):
  - `defense_home` -0.0367 [-0.0603, -0.0132]
  - attendance (log1p, centred) +0.0282 [+0.0054, +0.0509]
  - interaction -0.0169 [-0.0494, +0.0156]
- 2024-25 regular season (249 games; the `playoff` term was dropped as constant): all three intervals include 0.
  - `defense_home` -0.0172 [-0.0652, +0.0308]
  - attendance -0.1853 [-0.5294, +0.1588]
  - interaction -0.0908 [-0.5378, +0.3562]
- 2025-26: reported as missing, not fitted. There is no L2M attendance for that season.

**Home coefficient on all possessions.** `defense_home` is 1 when the home team defends. Each fit is a logistic regression of the target on `defense_home` plus the Stage 5 context, cluster-robust by game. A negative coefficient means lower odds of a recorded defensive foul on possessions where the home team defends.
- Separate fits by season: 2020-21 -0.0272 [-0.0535, -0.0010]; 2021-22 -0.0019 [-0.0275, +0.0236]; 2022-23 -0.0352 [-0.0610, -0.0093]; 2023-24 -0.0310 [-0.0559, -0.0061]; 2024-25 -0.0230 [-0.0492, +0.0033]; 2025-26 † -0.0232 [-0.0501, +0.0038]. Both test-season intervals include 0.
- Pooled training model (season fixed effects and `defense_home` × 1{season = 2020-21}):
  - `defense_home` -0.0232 [-0.0379, -0.0084]. In this model it is the home coefficient of 2021-22 to 2023-24, not an average over all four training seasons.
  - 2020-21 contrast (`defense_home_x_season_2020_21`, the spec's only empty-arena read): -0.0028 [-0.0323, +0.0267].
- **Reading.** The contrast interval includes 0, so no difference between 2020-21 and 2021-22 to 2023-24 is detected. The interval is wide: it also includes +0.0232, the value at which the 2020-21 home coefficient would be 0. It therefore neither shows nor excludes a 2020-21 difference. The separate 2020-21 fit is negative, with an interval that excludes 0.
- These are associations in recorded calls. They do not show crowd influence, home bias or call accuracy.

### L. Evening out and history

These are offset logistic regressions, with the offset from the main model without `game_flow`. The intervals below are the declared 200-refit game bootstrap. The files also carry cluster-robust Wald intervals.
- Rows with fewer than 10 earlier possessions are excluded: 8,380 (838 × 10) and 7,460 (746 × 10).
- `recent_foul` = lag_1 OR lag_2 on 100% of rows.

**(a) Stage 5 comparable model:**

| Term | Training | 2024-25 | 2025-26 † |
|---|---|---|---|
| `recent_foul` | -0.0568 [-0.0718, -0.0401] | -0.0836 [-0.1114, -0.0549] | -0.1005 [-0.1302, -0.0625] |
| `foul_differential` (defense minus offense fouls so far) | -0.0087 [-0.0107, -0.0069] | -0.0074 [-0.0121, -0.0036] | -0.0022 [-0.0072, +0.0016] |

**(b) Lag model:**
- `lag_2` is the strongest lag: training -0.0739 [-0.0919, -0.0558]; 2024-25 -0.1137 [-0.1428, -0.0772]; 2025-26 -0.1169 [-0.1633, -0.0793].
- Other lags whose intervals exclude 0:
  - Training: lag_1, lag_4.
  - 2024-25: lag_4.
  - 2025-26: lag_1, lag_3, lag_8.
- `foul_differential` in the lag model: training -0.0076 [-0.0099, -0.0058]; 2024-25 -0.0053 [-0.0101, -0.0015]; 2025-26 -0.0010 [-0.0062, +0.0032].

**Context-adjusted test** (`history_lags` group added to main, paired vs main):
- 2024-25: -0.000121 [-0.000230, -0.0000064].
- 2025-26 †: -0.000231 [-0.000355, -0.000108].

The offset-model intercepts are positive in the test seasons (+0.058 and +0.128), consistent with the under-prediction seen in 2025-26.

**Reading L.** Only part of this pattern points the "evening out" way. Possessions mostly alternate, so an even lag (`lag_2`, `lag_4`, `lag_8`) is usually a call on the current defense and an odd lag (`lag_1`, `lag_3`) a call on the current offense. Evening out (the next call going to the team with fewer recent calls) predicts lower odds after a call on the current defense and higher odds after a call on the current offense.
- Compatible with evening out: the negative `foul_differential` and the negative even lags whose intervals exclude 0 (`lag_2` in every fit set, `lag_4` in training and 2024-25, `lag_8` in 2025-26).
- Not compatible with evening out alone: `lag_1` is negative in training (-0.0221 [-0.0396, -0.0053]) and 2025-26 (-0.0627 [-0.0965, -0.0171]), and `lag_3` in 2025-26 (-0.0479 [-0.0843, -0.0113]), where evening out predicts positive values.
- `recent_foul` (`lag_1` OR `lag_2`) mixes both directions: a recent call on either team goes with lower odds, which evening out alone does not predict.
- Other readings fit the same pattern, for example structure the offset model misses (its intercepts are positive in the test seasons, +0.058 and +0.128, above).

All of these are associations in recorded calls, conditional on the offset model. They do not show that officials balance calls on purpose, and they say nothing about whether any call was correct.

### M. Learning curve (descriptive)

**Asked:** how does skill change with training size? Skill is the mean over 3 seeds, by fraction 0.1 to 1.0 of the training possessions.

**Found:** skill rises with training size and flattens. The extrapolations are descriptive, not predictions.

| | 2024-25 | 2025-26 † |
|---|---|---|
| Skill at 10% → 100% | 0.0150 → 0.0164 → 0.0176 → 0.0182 → 0.0186 → 0.0190 | 0.0126 → 0.0139 → 0.0149 → 0.0152 → 0.0152 → 0.0154 |
| Power-law fit | a = 0.0228, c = 0.324 | a = 0.0160, c = 0.823 |
| Extrapolation 2× | 0.0198 [0.0193, 0.0203] | 0.0157 [0.0153, 0.0163] |
| Extrapolation 5× | 0.0206 [0.0197, 0.0218] | 0.0158 [0.0153, 0.0171] |

The intervals reflect training-subset variability only; all 200 fits converged.

Two 10%-subset models read the unknown-crew game's NaN crew values as 0 (1 game; 193 / 185 rows). This is recorded in `missing_value_handling`.

### N. Calibration

**Asked:** how well calibrated is the main model, overall and by part of the game? The full tables are in §2; the numbers are identical to `secondary_metrics`.

**Found:**
- 2024-25: slope 0.993, intercept +0.038. Near-calibrated.
- 2025-26 †: slope 0.933, intercept +0.103. Under-predicts.
- End game: slope 1.017 / 1.020.
- Other possessions: slope 0.988 / 0.891.
- The threshold of 0.1559 comes from training out-of-fold predictions only.

### O. 2025-26 playoffs alone (descriptive; not a bar test) †

**Asked:** how does the model do on the 31 archived 2025-26 playoff games alone (5,940 rows)? The bootstrap uses stream `[SEED, 2, 1008]`. The coverage note applies in full: 60 of 85 games archived, cut by date, 31 of the 60 included.

**Found (pre-registered, stored by the runner):**

| | Main | Reference |
|---|---|---|
| Skill | 0.0249 | 0.0080 |
| ROC AUC | 0.5928 | 0.5506 |
| PR AUC (prevalence 0.1916) | 0.2692 | 0.2226 |
| Brier skill | 0.0256 | 0.0076 |
| Calibration intercept / slope | +0.151 / 1.204 | +0.090 / 0.853 |

- Δ log loss -0.00828 [-0.01094, -0.00567].
- ΔAUC +0.0422 [+0.0266, +0.0569].
- Classification at t = 0.155934 (main): precision 0.217, recall 0.733, F1 0.335.
- Main model by part: end game 393 rows, skill 0.146; other possessions 5,547 rows, skill 0.0152.

The file carries `practical: true` / `statistical: true` flags inside its bar-rule values. They are `foul_eval.bar_test` output and **descriptive only**: O is not a bar test, and a date-cut 31-of-85-game subset has no bearing on the decision.

The stored O result omits two items that §9 lists for every metric set: the paired DeLong check, and the end-game vs other breakdown for the reference and for the paired difference (it stores the main model's breakdown only). They are completed below, post hoc.

For 2024-25, O is `not_applicable` in the receipt (declared for 2025-26 only). The empty directory `output/foul-study/stage5/2024-25/analysis_O/` is not a missing result.

#### O, post hoc completion. POST HOC, NOT PRE-REGISTERED.

Computed 2026-12-14, after every Stage 5 outcome had been seen, by `research/foul_predictors_2026_12_11/stage5/posthoc_O.py`; output `research/foul_predictors_2026_12_11/stage5/posthoc_O.json`. Descriptive only; not a bar test; no bearing on the decision. The script that ran has sha256 `f0fe0355...`; the committed script differs only by an output guard added afterwards (it refuses to overwrite an existing output, review fix C7), recorded in `records.json`.

- **Method.** The script calls the frozen `foul_eval` functions exactly as `foul_runner.step_secondary_metrics` does for a full season, on the stored predictions (`output/foul-study/stage5/2025-26/predictions.pkl`) and the targets read through `foul_lock.load_targets` under `foul_guard.install()`. Nothing frozen was modified, refit or rescored.
- **Post hoc choice.** The end-game and other parts use the §9 subset streams `[SEED, 2, 1000]` and `[SEED, 2, 1001]`, drawn over the playoff games of each part (2,000 whole-game resamples). No stream is declared for these parts.
- **Self-check.** Before computing anything new, the script recomputed the stored `secondary_metrics/result.json` and `analysis_O/result.json` of 2025-26 from the same inputs. Every number matched exactly (max |diff| = 0.0, no mismatch). Its inputs match the ledger's sha256.

**DeLong ΔAUC (sensitivity only; treats possessions as independent):** +0.04224, SE 0.00750, z 5.63, p 1.8e-08, 95% [0.02754, 0.05694]. The whole-game bootstrap interval above, [+0.0266, +0.0569], is the declared one.

**End game vs other on the 31 playoff games** (model / reference):

| | End game (393 rows, 31 games) | Other (5,547 rows, 31 games) |
|---|---|---|
| Foul rate | 0.2290 | 0.1889 |
| McFadden skill | 0.1460 / 0.0288 | 0.0152 / 0.0064 |
| Δ log loss (main − ref) [95%] | -0.06452 [-0.08786, -0.04178] | -0.00430 [-0.00633, -0.00237] |
| ROC AUC | 0.6937 / 0.5597 | 0.5834 / 0.5463 |
| ΔAUC [95%] | +0.1341 [0.0860, 0.1867] | +0.0371 [0.0218, 0.0528] |
| PR AUC (lift) | 0.4969 (2.17) / 0.2697 (1.18) | 0.2413 (1.28) / 0.2191 (1.16) |
| Brier skill | 0.1704 / 0.0268 | 0.0135 / 0.0060 |
| Calibration intercept / slope, main | +0.099 / 1.375 | +0.155 / 1.170 |
| Calibration intercept / slope, ref | -0.059 / 0.795 | +0.103 / 0.959 |
| Precision / recall / F1 at t = 0.155934, main | 0.276 / 0.911 / 0.424 | 0.212 / 0.718 / 0.328 |
| Precision / recall / F1 at t = 0.155934, ref | 0.229 / 1.000 / 0.373 (every row flagged) | 0.200 / 0.778 / 0.318 |

The end-game part has 393 possessions and 90 recorded fouls, so its intervals are wide. The bar-rule flags inside `posthoc_O.json` are descriptive only.

### P. Independent replay

**Asked:** does a separate script, with its own targets, features, models and bootstrap, reproduce the primary results?

**Found:** yes, in both seasons.
- Exact agreement: |Δ McFadden| = 0.0 and Δ interval endpoints = 0.0 (tolerances 0.002 and 0.0005).
- Category: `real_but_below_bar`. It was compared in the 2025-26 run and is the same as the runner's.
- Targets: 794,296 rows (2024-25) and 777,086 rows (2025-26; training + season), with 0 mismatches and 0 unmatched.
- Integrity: the import graph is clean, `guard_violations` is empty, and the frozen script hash is `8d90a4b1...`.
- The replay's own Platt estimate (alternative only) gives b = 1.057, inside [0.9, 1.1], so no recalibration; this matches the runner.
- Feature cross-check (§10P, a diagnostic declared on the development seasons). The final-split receipts carry none (`crosscheck: null`). The frozen script bytes (`8d90a4b1...`, recorded as the receipt's `module_sha256` of `replay.py`) ran it in the pre-freeze development dry run at candidate `55ac5da`: 65 of 65 feature columns equal the Stage 2 table on 302,831 rows, max |diff| 6.7e-16 (`output/foul-study/stage4/rehearsal/dev_55ac5da/dryrun_dev/replay_dev/replay_receipt.json`, sha256 pinned in `records.json`). `team_foul_states_check` is "not run" in every receipt because `foul_guard` refuses the Stage 1 team-foul-state file outside `foul_lock`; the replayed team-foul features are covered by the feature cross-check.

Sources: `output/foul-study/replay/2024-25/replay_receipt.json` (sha256 `594cfea6...`) and `output/foul-study/replay/2025-26/replay_receipt.json` (sha256 `9c8be6b4...`).

---

## 4. Top predictor groups per season (held-out, with intervals)

The ranking uses A (drop-group: the unique held-out contribution given all other groups). B is given in brackets (added alone over the context trees). The same four groups lead in both seasons. The top two keep their order; `possession_start` and `lineup_player_rates` swap 3rd and 4th, and their intervals overlap in both seasons.

**2024-25**
1. `game_clock_score`: A +0.001294 [+0.001078, +0.001501]. It is part of the context, so it has no B row.
2. `team_fouls_bonus`: A +0.000548 [+0.000397, +0.000693]. It is part of the context.
3. `possession_start`: A +0.000481 [+0.000323, +0.000641] (B -0.000268 [-0.000468, -0.000072]).
4. `lineup_player_rates`: A +0.000415 [+0.000257, +0.000561] (B -0.000738 [-0.000940, -0.000527], the largest B).
5. `lineup_profiles`: A includes 0, but B is -0.000361 [-0.000554, -0.000182]. This pattern is consistent with its information overlapping other groups.
- `referee_crew`: A includes 0; B -0.000066 [-0.000133, -0.000003], a very small gain alone (J(iii)).

**2025-26 †**
1. `game_clock_score`: A +0.001061 [+0.000852, +0.001276].
2. `team_fouls_bonus`: A +0.000523 [+0.000369, +0.000671].
3. `lineup_player_rates`: A +0.000325 [+0.000160, +0.000491] (B -0.000752 [-0.000994, -0.000504]).
4. `possession_start`: A +0.000272 [+0.000114, +0.000431].
5. `endgame_pressure`: A +0.000155 [+0.000022, +0.000279], but Holm p is 0.115.
6. `lineup_profiles`: B -0.000564 [-0.000804, -0.000332].
7. Groups that hurt: `schedule_setting` (A -0.000525; B +0.000783) and `referee_crew` (A -0.000170; B +0.000096).

C (permutation) and D (SHAP) both put game clock/score first, with lineup foul rates and game flow near the top. They differ on two groups. End-game pressure is 2nd in C, but its best feature in D (`deficit_vs_time`) ranks only 21st / 20th. Possession start is 6th in C, but `prev_end` is 2nd in D. Both are descriptive, and D ranks single features, not groups.

---

## 5. Verification

These checks are automated and AI-run (project rule). Passing them shows that the analysis code and arithmetic are consistent; it does not establish the reconstruction or the meaning of the results.

**Independent replay (P):** exact (Δ = 0) in both seasons, with the same category (§3 P).

**Rederivation** (`output/foul-study/stage5_review/rederive/`; independent code that imports none of the runner, eval or replay modules):
- It reproduces every primary and bar number and the category, with max |diff| = 0.0 against `primary/result.json`, `decision.json` and both replay receipts. The undeclared descriptive skill intervals agree to ≤ 2.2e-16.
- Secondary metrics agree to ≤ 4.2e-16. End-game/other subsets and O agree to ≤ 7.1e-16.
- Predictions pair 1:1 with the targets read through `foul_lock.load_targets` under `foul_guard`.
- Not independently re-derived: the threshold 0.15593 (it needs training out-of-fold predictions) and the model fits themselves (that is the replay's job).

**Analyses review** (`output/foul-study/stage5_review/analyses_review/`):
- A-O ran as declared. `src/`, the replay script and the spec are byte-unchanged since the tag.
- `failed_steps=[]` and `withheld_models={}` in both runner receipts.
- At least one number per analysis was recomputed. All match to ≤ 1e-14, or exactly for the permutation and lag rebuilds.

**Integrity audit** (`output/foul-study/stage5_review/integrity/audit_integrity.json`): 197 of 199 checks pass. Both failures are the by-design absence of `spec_sha256` on the decision record (§6, F1).
- One `scoring_started` / `scoring_completed` pair per season, plus one `decision_recorded` entry. All carry manifest `2eb17af6...` and tag commit `2fd449d`.
- Receipt hashes match the ledger: 2024-25 `c46ac659...`, 2025-26 `6cd94b4f...`, decision `9caf8b44...`.
- All output files match their listed sha256s.
- HEAD = origin/main = `dda8322` at the audit. No second attempt was found anywhere.
- A fresh `foul_runner --status` returned ok, with 15 of 15 checks true.

**Post hoc O self-check:** the stored 2025-26 `secondary_metrics` and `analysis_O` results were recomputed exactly (max |diff| = 0.0) before the post hoc numbers were added (§3 O).

**Records** (this directory):
- `records.json` pins the sha256 of both replay receipts, both runner receipts, both `primary/result.json`, `decision.json`, both `predictions.pkl`, the freeze and Stage 5 operator progress logs and the development dry-run replay receipt, with the ledger commit ids.
- `operator/` holds copies of the five operator scripts that ran the freeze and Stage 5, with their as-run sha256 (`operator/README.md`). The two Python helpers (`.py.txt`) are byte-identical. In the three shell scripts one line differs: `R=__OPERATOR_CHECKOUT__` replaces the operator's checkout path; restoring that line reproduces the as-run sha256 (`3d36909e...`, `19ac0d7b...`, `a3444178...`). `records.json` keeps both the as-run and the committed-copy sha256.

---

## 6. Limits and reporting notes

### Limits stated in advance (spec §15), and those recorded outside it

- **Reconstruction.** Reconstruction quality rests on automated Stage 1 evidence (parser and cross-feed agreement, v7/v8 equivalence, the team-foul cross-check, lineup audits) and on the Stage 2 leakage tests. The replay checks the analysis code, not the reconstruction.
- **Cohort.** Only whole games that pass `whole_game_quality_filter_v1` are included. The results describe that cohort.
- **Crews and team fouls.** Crews and team-foul states are reconstructed from corrected play-by-play and the assignment file, not from live officiating records.
  - 15 of 7,712 metadata games have an unknown crew. 2 are included in the test seasons: `0042400305` and `0042500122`.
  - All 2025-26 crews, and those of 18 late 2024-25 playoff games, come from play-by-play: they are measured from recorded calls (exact agreement 0.9931 with the assignments where both exist). Training crews are almost all pre-game assignments.
  - New official ids start from the league prior (22 of 1,230 2025-26 regular-season games).
- **2025-26 playoff coverage.** See the note at the top: 60 of 85 games archived, cut by date at 2026-05-09; 31 of the 60 pass the quality filter and are included.
- **Prior exposure.** Neither test season is untouched data; only 2026-27 is unseen. The recorded exposures:
  - **2024-25 regular season** (`docs/EXPOSURE_INVENTORY.md`): the expansion study, the hypothesis evaluation, the matched validation and the sequence forecasts. The matched validation published possession-level context-model log losses for it (`research/validation_2026_09_12/report.md`). The provisional exploratory run (`docs/DECISIONS.md` 2026-11-08) and `meeting-ab-v1` (2026-11-09) were fitted on it, and it was a `plan-stage5-v1` test fold (2026-11-09). These analyses used context and recent-foul history features, never this study's features, but they scored its possession outcomes.
  - **2024-25 playoffs**: all 84 games analysed in the hypothesis and matched-validation reports, with possession-level context-model log losses in the validation report; also a `plan-stage5-v1` test fold.
  - **2025-26 regular season**: a stored snapshot of 1,034 games in the expansion summary and game-level distribution artifacts (2026-06-20); a legacy WMI file holds those games.
  - **2022-23 to 2025-26 playoffs**: the Stage 2 lineup-audit file (`7724afb`) let one aggregate known-lineup foul count per playoff season and side be recovered, and so roughly each playoff foul rate (inventory addendum, 2026-12-11).
  - **Season-level foul rates of every cohort season**: the pre-spec guard gap (next item).
  - **Stage 2 console-log lines (finding LL-1)**: during the Stage 4 build (2026-12-11, phase 1 in force) a build agent ran `head -3` on first-generation Stage 2 console logs; the lock audit says that output included lines naming a test season with numbers. No model, selection or reported number used them (`output/foul-study/stage4/needs_amendment.md` item 1; `docs/DECISIONS.md`, Stage 4 audit findings).
  - **Freeze rehearsals (2026-12-13)**: all-season Stage 1 and Stage 2 files were hard-linked, hashed or loaded for identity fields, hashes and season codes only; no protected outcome was printed, summarized or modelled (`docs/DECISIONS.md`, "Rehearsal exposure, disclosed").

  The specification and the bar were frozen before this study scored the test seasons, but these exposures came first.
- **Pre-spec guard gap (2026-12-11).** Before the Stage 2 second-review fix, the guard allowed the Stage 1 cohort file, so a per-season `outcome.mean()` over it was possible and was printed under the guard of the time (`docs/DECISIONS.md`, Stage 2 second review). That exposes season-level base rates only. It was fixed before the spec was written, and no model, feature, threshold or bar used it. Recorded in `docs/DECISIONS.md` (2026-12-14).
- **Crowd data.** K covers only close games that have an L2M report. 2025-26 and the 2024-25 playoffs have no L2M attendance.
- **Heave attribution from 2025-26 (accepted at the freeze).** A normalised heave keeps `personId "0"`, following the league's 2025-26 scorekeeping rule. From 2025-26 a missed end-of-period heave therefore counts toward neither the shooter's usage nor the shooter's rim-share history, while earlier seasons count it as the shooter's three-point attempt: a small definition shift between training and 2025-26 player-profile features (`docs/DECISIONS.md` 2026-12-13, "Heave attribution, accepted").
- **Prospective season.** The 2026-27 completeness check uses the archive's own schedule structure, not an independent feed. The other prospective-protocol limits are in spec §15.

### Limits seen in the results (interpretation, not execution errors)

- **Base-rate shift in 2025-26.** The season's foul rate is 0.1716, against a training rate of 0.1678 and a post-Feb-2024 training rate of 0.1575. The main model under-predicts that season (calibration intercept +0.103), and `schedule_setting` hurts held-out log loss there. The lower 2025-26 skill coincides with this shift; no cause is claimed.
- **Constant era indicators.** `era_2021`, `era_2022` and `era_2024b` are constant on the test rows. Their high SHAP ranks (D, H) are level shifts learned from training rows, not information that separates test possessions; see the `era_2024b` caveat under D.
- **Crew features.** In 2024-25 they add nothing given the other groups (A includes 0) and a very small amount on their own (B -0.000066 [-0.000133, -0.000003], unadjusted). In 2025-26 they hurt held-out log loss in both A and B, and the refit with play-by-play crews everywhere (J(iv)) does better than the main model. The 2025-26 crews are play-by-play measurements, while training crews are pre-game assignments (§15).
- **Bootstrap intervals.** All bootstrap intervals are conditional on the fitted models. Refit noise is not included.
- **Multiplicity.** Only A has a declared multiplicity family (Holm over 11 groups per season). The many intervals in B-O are per-contrast and unadjusted, so a few will exclude 0 by chance. Single borderline intervals (for example B `referee_crew` 2024-25, B `game_flow` 2025-26, L `history_lags` 2024-25) should be read with that in mind.

### Auditability limits (no rerun is allowed)

- **F1: the decision record carries no `spec_sha256`.** `decision.json` and the ledger's `decision_recorded` entry bind the spec only through manifest `2eb17af6...`, whose `spec` block holds `spec_sha256` `520b5efd...`. Every scoring entry and both runner receipts carry `spec_sha256` directly. Recorded in `docs/DECISIONS.md` and `records.json`; a later runner version should write it. The ledger is not edited.
- **F3: each runner receipt keeps only its target-read record.** Each receipt's `target_access` holds one record (the season-and-training `load_targets` read), while its `lock` block counts 5 locked reads. The other 4 reads rest on the runner's in-process integrity check (`integrity_problems=[]`). A later runner should log the full `foul_lock.access_log()`.
- **P feature cross-check** is not in the final-split replay receipts. It rests on the pre-freeze development dry run of the same script bytes (§3 P), which is where §10P declares it.

### Reporting notes

- **I(ii) structural zero.** The intentional-fouling SHAP interaction is exactly 0 by construction; only the flat PDP is informative.
- **O's bar flags.** `practical` / `statistical` in O (and in the post hoc O parts and every subset file) are not a bar test; they are descriptive only.
- **O's missing §9 items.** O omitted the DeLong check and the reference and paired end-game/other breakdown that §9 lists. They are now computed post hoc and labelled **not pre-registered** (§3 O).
- **H additivity.** H records no SHAP additivity error for the shooting and non-shooting models; the evidence is the review recompute only (§3 H).
- **Undeclared descriptive extras.** The primary and O skill intervals (`undeclared_descriptive`), the primary 99.5% interval and p-value, B's unadjusted p-values, and G's training out-of-fold "all" row on stream `[SEED, 0]` are not part of any declared test.
- **L intervals.** L's declared intervals are the 200-refit game bootstrap, reported above. The files also hold cluster-robust Wald intervals, which differ slightly (for example `recent_foul` 2024-25: Wald [-0.1134, -0.0539], bootstrap [-0.1114, -0.0549]).
- **Empty directory.** `output/foul-study/stage5/2024-25/analysis_O/` is empty because O is declared for 2025-26 only; the 2024-25 receipt marks it `not_applicable`.
- **Commit timing (information).** Each `scoring_started` ledger commit was local when the targets were read and reached origin about 7-8 minutes later, with the season's completion; this is the procedure the runner and the operator script implement.

---

## 7. Changes from the review summary

This file is the verified review summary (`output/foul-study/stage5_review/RESULTS_SUMMARY.md`, which also lists the completeness critic's earlier corrections), re-checked against the Stage 5 outputs. Every decimal number here was matched by script to a value in the Stage 5, replay, review or post hoc files, except 45.3% and 0.9931 (from the spec) and H's 1.2e-14 (reported by the review's recompute). Changes:
- Paths are now repository-relative.
- J(iii): "In both cases the crew features hurt held-out log loss" could be read as covering 2024-25, where B shows a very small gain. It now states each season separately; B and §4 say the same.
- K: the pooled training `defense_home` (-0.0232) was labelled a pooled training home effect. In the model with the 2020-21 interaction it is the 2021-22 to 2023-24 coefficient. Added the per-season fits, the sign convention, and the width of the 2020-21 contrast interval.
- D, H and §6: added the `era_2024b` interpretation caveat.
- J(iv): added the direction of the play-by-play crew refit.
- O: added the post hoc completion (§3 O) and its label.
- P: the summary said the feature cross-check was "not recorded for the frozen replay script" and cited an earlier script (`e8819a54...`). The development dry run at `55ac5da` ran the frozen bytes (`8d90a4b1...`) with the cross-check (65 of 65 columns equal); §3 P now cites that receipt.
- §6: added the pre-spec guard-gap exposure, F1 and F3 as named auditability limits, and the reporting notes the summary listed as open items.

Changes after the Stage 5/6 review (2026-12-14 UTC):
- State: "not published: no paper, page or explorer carries them" was wrong once the branches were pushed to a public repository. It now says committed to the public repository, not released on the site, with the `_config.yml` exclusion.
- §6 prior exposure: the list was incomplete. It now carries every recorded exposure of the test seasons: the inventory rows for the 2024-25 regular season and playoffs and the 2025-26 snapshot, the November 2026 exploratory and `meeting-ab-v1` fits, the lineup audit, the guard gap, the LL-1 log reads and the freeze rehearsals.
- §6: added the heave-attribution limit.
- L: "compatible with evening out" covered every negative coefficient. It now covers only `foul_differential` and the same-defense (even) lags; the negative odd lags and the either-team `recent_foul` point the other way.
- E: the 0.016-0.051 range now excludes `era_2024b`, whose range is 0.

Changes on release (2026-12-14 UTC):
- State: the results are released on the project site by the owner's decision (`docs/DECISIONS.md`, "Release on the project site"); the `_config.yml` exclusion is removed. No number changed.
