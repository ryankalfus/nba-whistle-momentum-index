# Stage 4 tuning-fold preview (2023-24)

**Tuning fold, not held-out evidence.** Every number here is trained on 2020-21 to 2022-23 and evaluated on 2023-24 (regular season plus playoffs). 2023-24 is a training season of the final model. These results select the configuration under the declared rules and preview rankings. They cannot change the A–P list, the selection rules, the calibration rule or any constant (spec section 10, *Stage 4 tuning-fold previews*).

Spec `foul-predictor-v1` (`cf3a680e7c9e…`), lock phase 2, runs at commit `cdc2df2`. Independent recomputation: **ok** (see *Checks*). Machine-readable copy: `tuning_preview.json`.

## Fold

- Tuning-train: 2020-21, 2021-22, 2022-23; 457,181 possessions in 2,307 games. Pooled base rate 0.169438.
- Evaluation: 2023-24; 170,783 possessions in 867 games. Constant-at-base-rate log loss 0.445145 (the McFadden baseline).
- Early-stopping holdout: 231 tuning-train games, 45,696 rows (stream [20261211, 11]), the same for all 108 tree configurations and the five networks; 2,076 games, 411,485 rows outside it.

## Family comparison on 2023-24

Raw probabilities. Δ = mean[log loss(model) − log loss(reference)] over the 2023-24 possessions; negative favours the model. 95% interval: paired whole-game bootstrap, 2,000 resamples of the 867 games, stream `tuning_bootstrap` = [20261211, 0, 9000]. McFadden skill is against the 2020-21 to 2022-23 base rate.

| model | log loss | McFadden | ROC AUC | PR AUC | Δ log loss vs reference [95% CI] |
|---|---|---|---|---|---|
| reference (plan-stage5 Model A, C = 0.1) | 0.442123 | 0.00679 | 0.55881 | 0.19442 | 0 (reference) |
| main, raw (LightGBM lightgbm-024) | 0.436049 | 0.02043 | 0.58653 | 0.22639 | -0.006073 [-0.006618, -0.005495] |
| main, calibrated (calibration none: same as raw) | 0.436049 | 0.02043 | 0.58653 | 0.22639 | -0.006073 [-0.006618, -0.005495] |
| best HGB (hgb-013) | 0.436109 | 0.02030 | 0.58632 | 0.22667 | -0.006014 [-0.006555, -0.005445] |
| best LightGBM (lightgbm-024) | 0.436049 | 0.02043 | 0.58653 | 0.22639 | -0.006073 [-0.006618, -0.005495] |
| all-feature logistic, C = 0.01 | 0.440033 | 0.01148 | 0.57390 | 0.20829 | -0.002090 [-0.002472, -0.001710] |
| all-feature logistic, C = 0.1 | 0.440091 | 0.01135 | 0.57364 | 0.20817 | -0.002031 [-0.002419, -0.001647] |
| all-feature logistic, C = 1 | 0.440100 | 0.01133 | 0.57359 | 0.20815 | -0.002023 [-0.002410, -0.001639] |
| network seq_only_gru (gru_k200_l2_h64, e* 6) | 0.439614 | 0.01242 | 0.56785 | 0.20910 | -0.002508 [-0.002969, -0.002050] |
| network seq_only_transformer (transformer_k50_l1_h64, e* 10) | 0.439337 | 0.01305 | 0.56875 | 0.20986 | -0.002786 [-0.003291, -0.002302] |
| network nn_features (features_only, e* 5) | 0.438012 | 0.01602 | 0.57845 | 0.21820 | -0.004111 [-0.004584, -0.003660] |
| network nn_fused_gru (gru_k100_l1_h128, e* 5) | 0.436873 | 0.01858 | 0.58448 | 0.22588 | -0.005249 [-0.005912, -0.004617] |
| network nn_fused_transformer (transformer_k50_l2_h128, e* 6) | 0.437574 | 0.01701 | 0.58113 | 0.21978 | -0.004549 [-0.005031, -0.004101] |

2023-24 prevalence (the PR AUC baseline): 0.163242.

## Selection table (all 108 tree configurations)

Rule: lowest 2023-24 tuning score over all 108; exact ties to HGB, then grid order. Winner: **lightgbm-024** (lightgbm; ff 0.8, l2 0, lr 0.03, mcs 100, leaves 31; n* = 447). Each family's best (kept for analysis F): hgb `hgb-013` (n* 275, 0.436109), lightgbm `lightgbm-024` (n* 447, 0.436049). Withheld configurations: 0. Configurations that reached the 3,000-iteration cap: 0.

The winner sits at the lowest declared `learning_rate`, lowest declared `min_child_samples`, lowest declared `lambda_l2`, lowest declared `feature_fraction`. The rules add no grid points (added: 0).

All-feature logistic (analysis F): C = 0.01 has the lowest 2023-24 log loss of the declared grid [0.01, 0.1, 1.0] (the lowest grid value).

Tuning scores span 0.436049 to 0.436637 (range 0.000587). n* = 1 + index of the first minimum of the holdout log losses; the tuning score is the 2023-24 log loss of a refit on all tuning-train rows for exactly n* iterations.

| rank | config | family | grid index | params | n* | holdout log loss at n* | 2023-24 tuning score |
|---|---|---|---|---|---|---|---|
| 1 | lightgbm-024 | lightgbm | 24 | ff 0.8, l2 0, lr 0.03, mcs 100, leaves 31 | 447 | 0.447263 | 0.436049 |
| 2 | lightgbm-026 | lightgbm | 26 | ff 0.8, l2 1, lr 0.03, mcs 100, leaves 31 | 369 | 0.447304 | 0.436051 |
| 3 | lightgbm-050 | lightgbm | 50 | ff 0.8, l2 1, lr 0.03, mcs 100, leaves 63 | 225 | 0.447393 | 0.436061 |
| 4 | lightgbm-014 | lightgbm | 14 | ff 0.8, l2 1, lr 0.06, mcs 100, leaves 15 | 320 | 0.447349 | 0.436069 |
| 5 | lightgbm-002 | lightgbm | 2 | ff 0.8, l2 1, lr 0.03, mcs 100, leaves 15 | 634 | 0.447347 | 0.436070 |
| 6 | lightgbm-027 | lightgbm | 27 | ff 1, l2 1, lr 0.03, mcs 100, leaves 31 | 299 | 0.447309 | 0.436071 |
| 7 | lightgbm-048 | lightgbm | 48 | ff 0.8, l2 0, lr 0.03, mcs 100, leaves 63 | 161 | 0.447534 | 0.436080 |
| 8 | lightgbm-025 | lightgbm | 25 | ff 1, l2 0, lr 0.03, mcs 100, leaves 31 | 260 | 0.447548 | 0.436101 |
| 9 | lightgbm-000 | lightgbm | 0 | ff 0.8, l2 0, lr 0.03, mcs 100, leaves 15 | 614 | 0.447393 | 0.436106 |
| 10 | hgb-013 | hgb | 13 | l2 1, lr 0.03, leaves 63, msl 100 | 275 | 0.447365 | 0.436109 |
| 11 | lightgbm-012 | lightgbm | 12 | ff 0.8, l2 0, lr 0.06, mcs 100, leaves 15 | 224 | 0.447386 | 0.436117 |
| 12 | lightgbm-049 | lightgbm | 49 | ff 1, l2 0, lr 0.03, mcs 100, leaves 63 | 258 | 0.447436 | 0.436119 |
| 13 | lightgbm-052 | lightgbm | 52 | ff 0.8, l2 0, lr 0.03, mcs 400, leaves 63 | 232 | 0.447443 | 0.436121 |
| 14 | hgb-006 | hgb | 6 | l2 0, lr 0.03, leaves 31, msl 100 | 290 | 0.447430 | 0.436122 |
| 15 | lightgbm-028 | lightgbm | 28 | ff 0.8, l2 0, lr 0.03, mcs 400, leaves 31 | 348 | 0.447207 | 0.436129 |
| 16 | lightgbm-039 | lightgbm | 39 | ff 1, l2 1, lr 0.06, mcs 100, leaves 31 | 143 | 0.447328 | 0.436129 |
| 17 | lightgbm-013 | lightgbm | 13 | ff 1, l2 0, lr 0.06, mcs 100, leaves 15 | 259 | 0.447450 | 0.436129 |
| 18 | lightgbm-051 | lightgbm | 51 | ff 1, l2 1, lr 0.03, mcs 100, leaves 63 | 346 | 0.447379 | 0.436142 |
| 19 | lightgbm-038 | lightgbm | 38 | ff 0.8, l2 1, lr 0.06, mcs 100, leaves 31 | 154 | 0.447454 | 0.436143 |
| 20 | lightgbm-030 | lightgbm | 30 | ff 0.8, l2 1, lr 0.03, mcs 400, leaves 31 | 326 | 0.447337 | 0.436144 |
| 21 | lightgbm-003 | lightgbm | 3 | ff 1, l2 1, lr 0.03, mcs 100, leaves 15 | 700 | 0.447342 | 0.436148 |
| 22 | lightgbm-054 | lightgbm | 54 | ff 0.8, l2 1, lr 0.03, mcs 400, leaves 63 | 293 | 0.447270 | 0.436150 |
| 23 | lightgbm-031 | lightgbm | 31 | ff 1, l2 1, lr 0.03, mcs 400, leaves 31 | 373 | 0.447328 | 0.436157 |
| 24 | lightgbm-063 | lightgbm | 63 | ff 1, l2 1, lr 0.06, mcs 100, leaves 63 | 104 | 0.447282 | 0.436158 |
| 25 | lightgbm-015 | lightgbm | 15 | ff 1, l2 1, lr 0.06, mcs 100, leaves 15 | 315 | 0.447340 | 0.436159 |
| 26 | lightgbm-001 | lightgbm | 1 | ff 1, l2 0, lr 0.03, mcs 100, leaves 15 | 631 | 0.447254 | 0.436159 |
| 27 | lightgbm-037 | lightgbm | 37 | ff 1, l2 0, lr 0.06, mcs 100, leaves 31 | 172 | 0.447486 | 0.436159 |
| 28 | hgb-000 | hgb | 0 | l2 0, lr 0.03, leaves 15, msl 100 | 532 | 0.447436 | 0.436160 |
| 29 | lightgbm-041 | lightgbm | 41 | ff 1, l2 0, lr 0.06, mcs 400, leaves 31 | 176 | 0.447353 | 0.436163 |
| 30 | lightgbm-061 | lightgbm | 61 | ff 1, l2 0, lr 0.06, mcs 100, leaves 63 | 139 | 0.447600 | 0.436167 |
| 31 | lightgbm-006 | lightgbm | 6 | ff 0.8, l2 1, lr 0.03, mcs 400, leaves 15 | 591 | 0.447360 | 0.436168 |
| 32 | lightgbm-036 | lightgbm | 36 | ff 0.8, l2 0, lr 0.06, mcs 100, leaves 31 | 188 | 0.447282 | 0.436175 |
| 33 | lightgbm-029 | lightgbm | 29 | ff 1, l2 0, lr 0.03, mcs 400, leaves 31 | 386 | 0.447341 | 0.436178 |
| 34 | lightgbm-004 | lightgbm | 4 | ff 0.8, l2 0, lr 0.03, mcs 400, leaves 15 | 494 | 0.447381 | 0.436181 |
| 35 | lightgbm-060 | lightgbm | 60 | ff 0.8, l2 0, lr 0.06, mcs 100, leaves 63 | 146 | 0.447649 | 0.436183 |
| 36 | lightgbm-042 | lightgbm | 42 | ff 0.8, l2 1, lr 0.06, mcs 400, leaves 31 | 126 | 0.447392 | 0.436185 |
| 37 | hgb-007 | hgb | 7 | l2 1, lr 0.03, leaves 31, msl 100 | 412 | 0.447316 | 0.436188 |
| 38 | hgb-012 | hgb | 12 | l2 0, lr 0.03, leaves 63, msl 100 | 303 | 0.447557 | 0.436193 |
| 39 | hgb-001 | hgb | 1 | l2 1, lr 0.03, leaves 15, msl 100 | 596 | 0.447384 | 0.436194 |
| 40 | lightgbm-005 | lightgbm | 5 | ff 1, l2 0, lr 0.03, mcs 400, leaves 15 | 630 | 0.447410 | 0.436199 |
| 41 | hgb-025 | hgb | 25 | l2 1, lr 0.06, leaves 31, msl 100 | 169 | 0.447387 | 0.436201 |
| 42 | lightgbm-055 | lightgbm | 55 | ff 1, l2 1, lr 0.03, mcs 400, leaves 63 | 221 | 0.447405 | 0.436202 |
| 43 | lightgbm-040 | lightgbm | 40 | ff 0.8, l2 0, lr 0.06, mcs 400, leaves 31 | 151 | 0.447392 | 0.436206 |
| 44 | lightgbm-066 | lightgbm | 66 | ff 0.8, l2 1, lr 0.06, mcs 400, leaves 63 | 116 | 0.447417 | 0.436208 |
| 45 | hgb-009 | hgb | 9 | l2 1, lr 0.03, leaves 31, msl 400 | 340 | 0.447341 | 0.436213 |
| 46 | lightgbm-043 | lightgbm | 43 | ff 1, l2 1, lr 0.06, mcs 400, leaves 31 | 168 | 0.447320 | 0.436220 |
| 47 | lightgbm-062 | lightgbm | 62 | ff 0.8, l2 1, lr 0.06, mcs 100, leaves 63 | 121 | 0.447456 | 0.436226 |
| 48 | hgb-002 | hgb | 2 | l2 0, lr 0.03, leaves 15, msl 400 | 591 | 0.447370 | 0.436236 |
| 49 | lightgbm-053 | lightgbm | 53 | ff 1, l2 0, lr 0.03, mcs 400, leaves 63 | 210 | 0.447459 | 0.436238 |
| 50 | lightgbm-018 | lightgbm | 18 | ff 0.8, l2 1, lr 0.06, mcs 400, leaves 15 | 358 | 0.447382 | 0.436240 |
| 51 | lightgbm-007 | lightgbm | 7 | ff 1, l2 1, lr 0.03, mcs 400, leaves 15 | 636 | 0.447386 | 0.436243 |
| 52 | hgb-008 | hgb | 8 | l2 0, lr 0.03, leaves 31, msl 400 | 295 | 0.447407 | 0.436244 |
| 53 | lightgbm-016 | lightgbm | 16 | ff 0.8, l2 0, lr 0.06, mcs 400, leaves 15 | 270 | 0.447369 | 0.436246 |
| 54 | hgb-024 | hgb | 24 | l2 0, lr 0.06, leaves 31, msl 100 | 226 | 0.447298 | 0.436248 |
| 55 | hgb-014 | hgb | 14 | l2 0, lr 0.03, leaves 63, msl 400 | 194 | 0.447519 | 0.436256 |
| 56 | hgb-018 | hgb | 18 | l2 0, lr 0.06, leaves 15, msl 100 | 335 | 0.447441 | 0.436256 |
| 57 | hgb-019 | hgb | 19 | l2 1, lr 0.06, leaves 15, msl 100 | 394 | 0.447428 | 0.436258 |
| 58 | lightgbm-067 | lightgbm | 67 | ff 1, l2 1, lr 0.06, mcs 400, leaves 63 | 111 | 0.447364 | 0.436261 |
| 59 | lightgbm-017 | lightgbm | 17 | ff 1, l2 0, lr 0.06, mcs 400, leaves 15 | 235 | 0.447412 | 0.436264 |
| 60 | lightgbm-019 | lightgbm | 19 | ff 1, l2 1, lr 0.06, mcs 400, leaves 15 | 333 | 0.447364 | 0.436265 |
| 61 | hgb-003 | hgb | 3 | l2 1, lr 0.03, leaves 15, msl 400 | 570 | 0.447459 | 0.436271 |
| 62 | hgb-030 | hgb | 30 | l2 0, lr 0.06, leaves 63, msl 100 | 131 | 0.447514 | 0.436273 |
| 63 | hgb-033 | hgb | 33 | l2 1, lr 0.06, leaves 63, msl 400 | 114 | 0.447438 | 0.436275 |
| 64 | lightgbm-064 | lightgbm | 64 | ff 0.8, l2 0, lr 0.06, mcs 400, leaves 63 | 129 | 0.447259 | 0.436275 |
| 65 | hgb-015 | hgb | 15 | l2 1, lr 0.03, leaves 63, msl 400 | 255 | 0.447465 | 0.436290 |
| 66 | hgb-021 | hgb | 21 | l2 1, lr 0.06, leaves 15, msl 400 | 312 | 0.447407 | 0.436290 |
| 67 | lightgbm-065 | lightgbm | 65 | ff 1, l2 0, lr 0.06, mcs 400, leaves 63 | 106 | 0.447413 | 0.436315 |
| 68 | hgb-020 | hgb | 20 | l2 0, lr 0.06, leaves 15, msl 400 | 243 | 0.447403 | 0.436327 |
| 69 | hgb-031 | hgb | 31 | l2 1, lr 0.06, leaves 63, msl 100 | 145 | 0.447373 | 0.436329 |
| 70 | lightgbm-034 | lightgbm | 34 | ff 0.8, l2 1, lr 0.03, mcs 1600, leaves 31 | 326 | 0.447443 | 0.436336 |
| 71 | lightgbm-010 | lightgbm | 10 | ff 0.8, l2 1, lr 0.03, mcs 1600, leaves 15 | 443 | 0.447574 | 0.436340 |
| 72 | hgb-026 | hgb | 26 | l2 0, lr 0.06, leaves 31, msl 400 | 174 | 0.447440 | 0.436344 |
| 73 | hgb-032 | hgb | 32 | l2 0, lr 0.06, leaves 63, msl 400 | 98 | 0.447509 | 0.436351 |
| 74 | lightgbm-044 | lightgbm | 44 | ff 0.8, l2 0, lr 0.06, mcs 1600, leaves 31 | 169 | 0.447402 | 0.436363 |
| 75 | lightgbm-032 | lightgbm | 32 | ff 0.8, l2 0, lr 0.03, mcs 1600, leaves 31 | 379 | 0.447406 | 0.436372 |
| 76 | lightgbm-033 | lightgbm | 33 | ff 1, l2 0, lr 0.03, mcs 1600, leaves 31 | 514 | 0.447535 | 0.436391 |
| 77 | lightgbm-008 | lightgbm | 8 | ff 0.8, l2 0, lr 0.03, mcs 1600, leaves 15 | 688 | 0.447439 | 0.436394 |
| 78 | hgb-027 | hgb | 27 | l2 1, lr 0.06, leaves 31, msl 400 | 191 | 0.447335 | 0.436403 |
| 79 | lightgbm-020 | lightgbm | 20 | ff 0.8, l2 0, lr 0.06, mcs 1600, leaves 15 | 322 | 0.447510 | 0.436407 |
| 80 | lightgbm-035 | lightgbm | 35 | ff 1, l2 1, lr 0.03, mcs 1600, leaves 31 | 510 | 0.447520 | 0.436410 |
| 81 | lightgbm-059 | lightgbm | 59 | ff 1, l2 1, lr 0.03, mcs 1600, leaves 63 | 211 | 0.447615 | 0.436418 |
| 82 | lightgbm-022 | lightgbm | 22 | ff 0.8, l2 1, lr 0.06, mcs 1600, leaves 15 | 301 | 0.447499 | 0.436423 |
| 83 | lightgbm-056 | lightgbm | 56 | ff 0.8, l2 0, lr 0.03, mcs 1600, leaves 63 | 305 | 0.447482 | 0.436435 |
| 84 | hgb-022 | hgb | 22 | l2 0, lr 0.06, leaves 15, msl 1600 | 260 | 0.447606 | 0.436439 |
| 85 | lightgbm-046 | lightgbm | 46 | ff 0.8, l2 1, lr 0.06, mcs 1600, leaves 31 | 150 | 0.447527 | 0.436448 |
| 86 | hgb-010 | hgb | 10 | l2 0, lr 0.03, leaves 31, msl 1600 | 409 | 0.447598 | 0.436448 |
| 87 | lightgbm-011 | lightgbm | 11 | ff 1, l2 1, lr 0.03, mcs 1600, leaves 15 | 553 | 0.447578 | 0.436454 |
| 88 | lightgbm-047 | lightgbm | 47 | ff 1, l2 1, lr 0.06, mcs 1600, leaves 31 | 165 | 0.447625 | 0.436456 |
| 89 | hgb-011 | hgb | 11 | l2 1, lr 0.03, leaves 31, msl 1600 | 487 | 0.447577 | 0.436456 |
| 90 | lightgbm-009 | lightgbm | 9 | ff 1, l2 0, lr 0.03, mcs 1600, leaves 15 | 751 | 0.447525 | 0.436467 |
| 91 | hgb-005 | hgb | 5 | l2 1, lr 0.03, leaves 15, msl 1600 | 521 | 0.447566 | 0.436473 |
| 92 | lightgbm-023 | lightgbm | 23 | ff 1, l2 1, lr 0.06, mcs 1600, leaves 15 | 249 | 0.447548 | 0.436481 |
| 93 | lightgbm-057 | lightgbm | 57 | ff 1, l2 0, lr 0.03, mcs 1600, leaves 63 | 284 | 0.447600 | 0.436481 |
| 94 | lightgbm-058 | lightgbm | 58 | ff 0.8, l2 1, lr 0.03, mcs 1600, leaves 63 | 212 | 0.447569 | 0.436484 |
| 95 | hgb-016 | hgb | 16 | l2 0, lr 0.03, leaves 63, msl 1600 | 231 | 0.447753 | 0.436487 |
| 96 | hgb-028 | hgb | 28 | l2 0, lr 0.06, leaves 31, msl 1600 | 205 | 0.447592 | 0.436496 |
| 97 | lightgbm-045 | lightgbm | 45 | ff 1, l2 0, lr 0.06, mcs 1600, leaves 31 | 183 | 0.447482 | 0.436498 |
| 98 | lightgbm-068 | lightgbm | 68 | ff 0.8, l2 0, lr 0.06, mcs 1600, leaves 63 | 161 | 0.447591 | 0.436506 |
| 99 | hgb-023 | hgb | 23 | l2 1, lr 0.06, leaves 15, msl 1600 | 358 | 0.447508 | 0.436510 |
| 100 | hgb-004 | hgb | 4 | l2 0, lr 0.03, leaves 15, msl 1600 | 700 | 0.447511 | 0.436516 |
| 101 | lightgbm-070 | lightgbm | 70 | ff 0.8, l2 1, lr 0.06, mcs 1600, leaves 63 | 127 | 0.447440 | 0.436540 |
| 102 | lightgbm-071 | lightgbm | 71 | ff 1, l2 1, lr 0.06, mcs 1600, leaves 63 | 133 | 0.447583 | 0.436545 |
| 103 | hgb-029 | hgb | 29 | l2 1, lr 0.06, leaves 31, msl 1600 | 244 | 0.447656 | 0.436547 |
| 104 | hgb-017 | hgb | 17 | l2 1, lr 0.03, leaves 63, msl 1600 | 287 | 0.447586 | 0.436571 |
| 105 | lightgbm-021 | lightgbm | 21 | ff 1, l2 0, lr 0.06, mcs 1600, leaves 15 | 387 | 0.447463 | 0.436574 |
| 106 | lightgbm-069 | lightgbm | 69 | ff 1, l2 0, lr 0.06, mcs 1600, leaves 63 | 121 | 0.447675 | 0.436591 |
| 107 | hgb-034 | hgb | 34 | l2 0, lr 0.06, leaves 63, msl 1600 | 140 | 0.447593 | 0.436603 |
| 108 | hgb-035 | hgb | 35 | l2 1, lr 0.06, leaves 63, msl 1600 | 119 | 0.447895 | 0.436637 |

Abbreviations: lr learning rate; leaves `max_leaf_nodes` (HGB) or `num_leaves` (LightGBM); msl `min_samples_leaf`; mcs `min_child_samples`; l2 `l2_regularization` or `lambda_l2`; ff `feature_fraction`.

## Calibration decision

- foul_spec.calibration_fit(y, p, era_2024b) on 2023-24 of the chosen tuning refit (lightgbm-024, all tuning-fold training rows, n* = 447): a = 0.05812, c = -0.05864, b = 1.05660. `era_2024b` covers 45.3% of the 2023-24 rows.
- b is inside [0.9, 1.1]: Platt **no** (method `none`). (a, b) = (0.05812, 1.05660); with no recalibration they define no map.
- Reported only, deciding nothing: `plan_stage5` calibration slope 1.0590 (fit intercept 0.0358), calibration intercept -0.0557.

## Network searches

Step (a): every configuration on the 50% whole-game subsample of the non-holdout tuning-train games, at most 6 epochs. Step (b): the 2 best step-(a) configurations on all non-holdout tuning-train games, at most 15 epochs (`nn_features`: step (b) only). Early stopping on the main holdout, patience 2. The lowest step-(b) 2023-24 log loss fixes the configuration and e*. Configuration keys are `<arch>_k<K>_l<layers>_h<hidden>`.

**seq_only_gru**: chosen `gru_k200_l2_h64`, e* = 6.

| step | config | train games | epochs run | best epoch | holdout log loss | 2023-24 log loss | McFadden |
|---|---|---|---|---|---|---|---|
| a | gru_k50_l1_h64 | 1,038 | 6 | 6 | 0.452751 | 0.440795 | 0.00977 |
| a | gru_k50_l1_h128 | 1,038 | 3 | 1 | 0.454074 | 0.442717 | 0.00545 |
| a | gru_k50_l2_h64 | 1,038 | 6 | 6 | 0.452424 | 0.440356 | 0.01076 |
| a | gru_k50_l2_h128 | 1,038 | 3 | 1 | 0.454235 | 0.442907 | 0.00503 |
| a | gru_k100_l1_h64 | 1,038 | 6 | 6 | 0.452585 | 0.440702 | 0.00998 |
| a | gru_k100_l1_h128 | 1,038 | 3 | 1 | 0.454057 | 0.442693 | 0.00551 |
| a | gru_k100_l2_h64 | 1,038 | 3 | 1 | 0.454379 | 0.442960 | 0.00491 |
| a | gru_k100_l2_h128 | 1,038 | 3 | 1 | 0.454226 | 0.442919 | 0.00500 |
| a | gru_k200_l1_h64 | 1,038 | 6 | 6 | 0.452629 | 0.440730 | 0.00992 |
| a | gru_k200_l1_h128 | 1,038 | 3 | 1 | 0.454057 | 0.442693 | 0.00551 |
| a | gru_k200_l2_h64 | 1,038 | 6 | 6 | 0.452255 | 0.440083 | 0.01137 |
| a | gru_k200_l2_h128 | 1,038 | 3 | 1 | 0.454221 | 0.442886 | 0.00507 |
| b | gru_k50_l2_h64 | 2,076 | 8 | 6 | 0.451317 | 0.439725 | 0.01218 |
| b | gru_k200_l2_h64 (chosen) | 2,076 | 8 | 6 | 0.451433 | 0.439614 | 0.01242 |

**seq_only_transformer**: chosen `transformer_k50_l1_h64`, e* = 10.

| step | config | train games | epochs run | best epoch | holdout log loss | 2023-24 log loss | McFadden |
|---|---|---|---|---|---|---|---|
| a | transformer_k50_l1_h64 | 1,038 | 6 | 6 | 0.452972 | 0.440940 | 0.00945 |
| a | transformer_k50_l1_h128 | 1,038 | 3 | 1 | 0.455575 | 0.443440 | 0.00383 |
| a | transformer_k50_l2_h64 | 1,038 | 6 | 6 | 0.452989 | 0.441252 | 0.00875 |
| a | transformer_k50_l2_h128 | 1,038 | 6 | 6 | 0.453410 | 0.441382 | 0.00845 |
| a | transformer_k100_l1_h64 | 1,038 | 3 | 1 | 0.455278 | 0.442971 | 0.00488 |
| a | transformer_k100_l1_h128 | 1,038 | 6 | 5 | 0.453913 | 0.441730 | 0.00767 |
| a | transformer_k100_l2_h64 | 1,038 | 3 | 1 | 0.455315 | 0.443134 | 0.00452 |
| a | transformer_k100_l2_h128 | 1,038 | 3 | 1 | 0.455477 | 0.442486 | 0.00597 |
| a | transformer_k200_l1_h64 | 1,038 | 6 | 5 | 0.454667 | 0.441759 | 0.00761 |
| a | transformer_k200_l1_h128 | 1,038 | 4 | 2 | 0.455489 | 0.442376 | 0.00622 |
| a | transformer_k200_l2_h64 | 1,038 | 4 | 2 | 0.455415 | 0.443194 | 0.00438 |
| a | transformer_k200_l2_h128 | 1,038 | 3 | 1 | 0.455326 | 0.442860 | 0.00513 |
| b | transformer_k50_l1_h64 (chosen) | 2,076 | 12 | 10 | 0.451428 | 0.439337 | 0.01305 |
| b | transformer_k50_l2_h64 | 2,076 | 5 | 3 | 0.452710 | 0.441073 | 0.00915 |

**nn_features**: chosen `features_only`, e* = 5.

| step | config | train games | epochs run | best epoch | holdout log loss | 2023-24 log loss | McFadden |
|---|---|---|---|---|---|---|---|
| b | features_only (chosen) | 2,076 | 7 | 5 | 0.448918 | 0.438012 | 0.01602 |

**nn_fused_gru**: chosen `gru_k100_l1_h128`, e* = 5.

| step | config | train games | epochs run | best epoch | holdout log loss | 2023-24 log loss | McFadden |
|---|---|---|---|---|---|---|---|
| a | gru_k50_l1_h64 | 1,038 | 6 | 5 | 0.449030 | 0.438105 | 0.01581 |
| a | gru_k50_l1_h128 | 1,038 | 6 | 6 | 0.448984 | 0.437972 | 0.01611 |
| a | gru_k50_l2_h64 | 1,038 | 6 | 6 | 0.448903 | 0.438148 | 0.01572 |
| a | gru_k50_l2_h128 | 1,038 | 6 | 6 | 0.448966 | 0.438118 | 0.01579 |
| a | gru_k100_l1_h64 | 1,038 | 6 | 5 | 0.449031 | 0.438109 | 0.01581 |
| a | gru_k100_l1_h128 | 1,038 | 6 | 5 | 0.448993 | 0.437788 | 0.01653 |
| a | gru_k100_l2_h64 | 1,038 | 6 | 5 | 0.449008 | 0.438170 | 0.01567 |
| a | gru_k100_l2_h128 | 1,038 | 6 | 5 | 0.448995 | 0.437979 | 0.01610 |
| a | gru_k200_l1_h64 | 1,038 | 6 | 5 | 0.449031 | 0.438109 | 0.01581 |
| a | gru_k200_l1_h128 | 1,038 | 6 | 5 | 0.448972 | 0.437773 | 0.01656 |
| a | gru_k200_l2_h64 | 1,038 | 6 | 6 | 0.448805 | 0.437943 | 0.01618 |
| a | gru_k200_l2_h128 | 1,038 | 6 | 6 | 0.448940 | 0.438415 | 0.01512 |
| b | gru_k100_l1_h128 (chosen) | 2,076 | 7 | 5 | 0.447930 | 0.436873 | 0.01858 |
| b | gru_k200_l1_h128 | 2,076 | 7 | 5 | 0.448063 | 0.437022 | 0.01825 |

**nn_fused_transformer**: chosen `transformer_k50_l2_h128`, e* = 6.

| step | config | train games | epochs run | best epoch | holdout log loss | 2023-24 log loss | McFadden |
|---|---|---|---|---|---|---|---|
| a | transformer_k50_l1_h64 | 1,038 | 6 | 5 | 0.449426 | 0.438373 | 0.01521 |
| a | transformer_k50_l1_h128 | 1,038 | 6 | 5 | 0.449426 | 0.438189 | 0.01563 |
| a | transformer_k50_l2_h64 | 1,038 | 6 | 6 | 0.449259 | 0.438205 | 0.01559 |
| a | transformer_k50_l2_h128 | 1,038 | 6 | 5 | 0.449530 | 0.437999 | 0.01605 |
| a | transformer_k100_l1_h64 | 1,038 | 6 | 6 | 0.448894 | 0.438295 | 0.01539 |
| a | transformer_k100_l1_h128 | 1,038 | 6 | 6 | 0.449440 | 0.438561 | 0.01479 |
| a | transformer_k100_l2_h64 | 1,038 | 6 | 6 | 0.449107 | 0.438279 | 0.01542 |
| a | transformer_k100_l2_h128 | 1,038 | 6 | 5 | 0.449237 | 0.438216 | 0.01557 |
| a | transformer_k200_l1_h64 | 1,038 | 6 | 5 | 0.449358 | 0.438300 | 0.01538 |
| a | transformer_k200_l1_h128 | 1,038 | 6 | 6 | 0.449377 | 0.438389 | 0.01518 |
| a | transformer_k200_l2_h64 | 1,038 | 6 | 6 | 0.449191 | 0.438156 | 0.01570 |
| a | transformer_k200_l2_h128 | 1,038 | 6 | 5 | 0.449291 | 0.438080 | 0.01587 |
| b | transformer_k50_l2_h128 (chosen) | 2,076 | 8 | 6 | 0.449129 | 0.437574 | 0.01701 |
| b | transformer_k200_l2_h128 | 2,076 | 7 | 5 | 0.448843 | 0.437975 | 0.01611 |

## C. Grouped permutation importance on 2023-24

Chosen tuning refit, raw probabilities; each main group's columns permuted jointly, 5 repeats, stream `permutation_importance` k = 0 = [20261211, 0, 2000]. Mean log-loss increase over the unpermuted 0.436049. Descriptive: permuting correlated features creates unrealistic rows.

| group | columns | mean log-loss increase |
|---|---|---|
| game_clock_score | 8 | 0.006567 |
| endgame_pressure | 7 | 0.004326 |
| lineup_player_rates | 4 | 0.001547 |
| game_flow | 5 | 0.001356 |
| possession_start | 12 | 0.001172 |
| team_fouls_bonus | 6 | 0.000951 |
| lineup_profiles | 10 | 0.000573 |
| player_foul_trouble | 5 | 0.000234 |
| team_prior_rates | 2 | 0.000099 |
| referee_crew | 4 | 0.000034 |
| schedule_setting | 11 | 0.000025 |

## Precision-recall curves on 2023-24

Average precision: chosen tuning refit 0.22639, reference 0.19442; prevalence 0.16324. The full curves (101 quantile thresholds each, a fixed code choice) are in `tuning_preview.json`. Selected points:

| curve | quantile step | threshold | recall | precision |
|---|---|---|---|---|
| chosen tuning refit | 0 | 0.0093 | 1.0000 | 0.1632 |
| chosen tuning refit | 25 | 0.1449 | 0.8268 | 0.1800 |
| chosen tuning refit | 50 | 0.1697 | 0.6001 | 0.1959 |
| chosen tuning refit | 75 | 0.1942 | 0.3315 | 0.2164 |
| chosen tuning refit | 90 | 0.2162 | 0.1491 | 0.2434 |
| chosen tuning refit | 95 | 0.2302 | 0.0859 | 0.2804 |
| chosen tuning refit | 99 | 0.2751 | 0.0298 | 0.4857 |
| reference | 0 | 0.0881 | 1.0000 | 0.1632 |
| reference | 25 | 0.1482 | 0.8025 | 0.1747 |
| reference | 50 | 0.1652 | 0.5685 | 0.1856 |
| reference | 75 | 0.1853 | 0.3063 | 0.2000 |
| reference | 90 | 0.2071 | 0.1348 | 0.2201 |
| reference | 95 | 0.2227 | 0.0753 | 0.2459 |
| reference | 99 | 0.2860 | 0.0140 | 0.2276 |

## A. Drop-group refits on 2023-24

Tuning fold, not held-out evidence. For each main group, a refit on 2020-21 to 2022-23 without that group's columns (n* re-selected by the declared early-stopping rule) is scored on 2023-24 against the chosen tuning refit. Δ = mean[log loss(without group) − log loss(chosen tuning refit)]; positive means the group helps. Raw probabilities. Paired whole-game bootstrap, 2,000 resamples of the 867 games, stream `tuning_bootstrap` = [20261211, 0, 9000]; two-sided bootstrap p, Holm across the 11 groups. Intervals are conditional on each refit's iteration count.

| group | features | Δ log loss | 95% interval | 99.5% interval | p | Holm p |
|---|---|---|---|---|---|---|
| game_clock_score | 8 | +0.001266 | [+0.001055, +0.001472] | [+0.000964, +0.001537] | 0.0010 | 0.0110 |
| team_fouls_bonus | 6 | +0.000514 | [+0.000378, +0.000661] | [+0.000318, +0.000720] | 0.0010 | 0.0110 |
| lineup_player_rates | 4 | +0.000457 | [+0.000307, +0.000600] | [+0.000249, +0.000666] | 0.0010 | 0.0110 |
| possession_start | 3 | +0.000453 | [+0.000264, +0.000638] | [+0.000195, +0.000742] | 0.0010 | 0.0110 |
| schedule_setting | 11 | +0.000232 | [+0.000116, +0.000346] | [+0.000063, +0.000403] | 0.0010 | 0.0110 |
| endgame_pressure | 7 | +0.000181 | [+0.000043, +0.000313] | [-0.000005, +0.000362] | 0.0080 | 0.0480 |
| player_foul_trouble | 5 | +0.000057 | [-0.000053, +0.000166] | [-0.000093, +0.000213] | 0.3318 | 1.0000 |
| game_flow | 5 | +0.000049 | [-0.000064, +0.000164] | [-0.000124, +0.000213] | 0.4338 | 1.0000 |
| referee_crew | 4 | +0.000046 | [-0.000059, +0.000156] | [-0.000102, +0.000204] | 0.4298 | 1.0000 |
| lineup_profiles | 10 | +0.000006 | [-0.000118, +0.000130] | [-0.000179, +0.000185] | 0.9505 | 1.0000 |
| team_prior_rates | 2 | -0.000103 | [-0.000218, +0.000013] | [-0.000258, +0.000058] | 0.0870 | 0.4348 |

## M. Learning curve on the tuning fold

Tuning fold, not held-out evidence; descriptive. Nested subsets of the 2020-21 to 2022-23 games (fractions 0.1 to 1.0, 3 seeds each), n* re-selected inside each subset, refit on the subset and scored on 2023-24. Skill is McFadden against the pooled 2020-21 to 2022-23 base rate. At fraction 1.0 every seed draws all games, so the three fits coincide with the chosen tuning refit.

| fraction | mean possessions | mean skill | per-seed skill |
|---|---|---|---|
| 0.1 | 45,754 | 0.01509 | 0.01473, 0.01612, 0.01440 |
| 0.2 | 91,262 | 0.01706 | 0.01633, 0.01741, 0.01745 |
| 0.35 | 159,803 | 0.01853 | 0.01830, 0.01838, 0.01890 |
| 0.5 | 228,646 | 0.01940 | 0.01918, 0.01937, 0.01964 |
| 0.75 | 342,774 | 0.01999 | 0.02013, 0.01983, 0.02001 |
| 1 | 457,181 | 0.02043 | 0.02043, 0.02043, 0.02043 |

Descriptive summary: a power law skill = a − b (n / n_full)^−c fitted to the six fraction means extrapolates to 0.0214 at twice the tuning-train size (95% interval [0.0210, 0.0220]) and 0.0224 at five times (95% interval [0.0215, 0.0238]); intervals from resampling the seeds within each fraction (200 resamples, stream [20261211, 0, 6200]), training-subset variability only.

The asymptote a and the exponent c are not identified on these six points, which span one decade of n: a = 0.0249 with 95% interval [0.0221, 4.11] (skill above 1 is impossible) and c = 0.349 with interval [0.0005, 0.650]. With a held fixed, the fit RMSE moves from 6.7e-05 (a = 0.0249), 1.2e-04 (a = 0.03), 1.9e-04 (a = 0.05), 2.1e-04 (a = 0.1), 2.3e-04 (a = 1). So a is not a ceiling on attainable skill; only the extrapolations near the observed range are summarised.

## History of this preview

- First committed in 6dc8599 without A and M (fit-all had not run). A's drop-group refits and M's 2023-24 learning-curve points were added on 2026-12-12 from the Stage 4 fit-all run (provenance.fit_all_previews; Stage 4 review P2).

## Checks

- metrics recomputed with scikit-learn from the stored predictions and the 2023-24 targets (foul_lock loader); own whole-game bootstrap; selection and step-(b) rules re-applied to the logs; calibration refit with scikit-learn; C re-run with an own permutation loop on the LightGBM booster; A recomputed from the fit-all tuning-fold refits with the own bootstrap, p-values and Holm; M subsets redrawn, skills recomputed, power law and seed bootstrap refit with scipy.
- Result: ok, no problems.
- Calibration: scikit-learn unpenalized refit differs from `foul_spec.calibration_fit` by at most 4.7e-09.
- Inputs: tree tuning receipt `33ea14000304…`; network receipts seq_only_gru `1a7afeacc5ba…`, seq_only_transformer `728f6fd9ece8…`, nn_features `89b400b297d4…`, nn_fused_gru `7336692d1b92…`, nn_fused_transformer `81bd387d9758…`; previews run receipt `3586a7145f42…`; A and M from `output/foul-study/stage4/final_v4` (fit-all receipt `ae15339c885a…`, `stage4_previews.json` `9bccd53ba789…`).
- Seasons read (from the report process's `foul_lock` access log, 3 reads): 2020-21, 2021-22, 2022-23, 2023-24 only (2024-25 and 2025-26 stay locked).
- Regenerate: `research/foul_predictors_2026_12_11/stage4/make_tuning_preview.py compute output/foul-study/stage4/tuning_preview`, then `... report output/foul-study/stage4/tuning_preview output/foul-study/stage4/final_v4`.
