# Foul-predictor study — Stage 2 features (2026-12-11)

Stage 2 of [docs/FOUL_PREDICTOR_PLAN.pdf](../../../docs/FOUL_PREDICTOR_PLAN.pdf): a leakage-safe possession-start
feature table for 2020-21 to 2025-26, targets stored under the outcome lock, a crowd subset and an event-history
store for the sequence model. The contract and data dictionary are
[docs/FOUL_FEATURES.md](../../../docs/FOUL_FEATURES.md).

**State: implemented and automated-verified; not frozen.** Outcome-lock phase 1 is in force: this folder holds no
target, foul count or foul-based rate for 2022-23 to 2025-26, only game and possession counts, lineup coverage and
agreement rates, and feature non-missing shares. The fouler/drawer agreement rates of 2022-23 to 2025-26 are given
to 0.1 percentage point (3 decimals in `lineup_audit.csv`), so their foul-count denominators cannot be solved for
(below). The development-season sanity fit (2020-21 and 2021-22 only) is the one model result here, and it is not
evidence.

These files were regenerated on 2026-12-11 for the Stage 3 pre-registration, from the builds in
`output/foul-study/stage2/` (`state_v3`, `sequences_v3`, `crowd_v3`, and the rebuilt `features_v5`, `report_v5`,
`dev_sanity_v5`; the `_v4` and `_v3` feature, report and sanity runs are superseded and refused by the guard).
`features_v5` holds the same `foul-features-v4` table as `features_v4` (identical content digest and manifests); it
was rebuilt so that its receipt and data dictionary match the reviewed modules. `report_v5`
(`foul-stage2-report-v4`) rounds the protected seasons' fouler/drawer rates (Stage 3 review, below). Two
definitions changed in `foul-features-v4`, both owner decisions recorded in `docs/DECISIONS.md` (Stage 3):

- **Crews.** The current game's crew is the Stage 1 metadata crew: the official pre-game assignment where
  `assignments.csv` has a row, otherwise the play-by-play `officialId` set with exactly three officials, else
  unknown (fewer than three is unknown by the owner's rule, more than three by the Stage 1 rule). Crew identity is
  game metadata (assigned before tip-off; the play-by-play set measures it from the game's recorded calls, with
  0.9931 exact agreement where both exist). The main crew features now cover 2025-26 and the 16 late 2024-25
  playoff games that `foul-features-v3` left missing.
- **`recent_foul`** moved from `game_flow` to the history group (`history_lags`), outside the main model.

Alignment counts are identical to the `_v3` report, and the lineup audit is identical apart from the rounding of
the protected seasons' fouler/drawer rates; in the coverage table only the four main crew columns of the 2024-25
playoffs and of 2025-26 changed. Earlier history: the `_v3` tables equalled the
`_v2` ones value for value, apart from withholding the play-by-play crew coverage for 2022-23 to 2025-26. The
second review's fixes: Stage
1's cohort files (which hold every season's targets) are refused by the guard and read only through `foul_lock`;
locked files are padded to a size fixed by their row count, so `ls -l` reveals no foul count; the prefix lineups
and the event store's event positions are locked too; superseded runs are refused whole; the lock fetches into a
fresh temporary repository; no L2M agreement figure pools a protected season; and coverage that depends on
recorded calls (the play-by-play sensitivity crews, event-history length) is reported for 2020-21 and 2021-22 only
(the main crew columns are the one exception, below). The first
review's fixes: every outcome-bearing table (features, state, tallies, crowd table, event history, not only the
targets) is stored per season behind the outcome lock; the lock runs git only from fixed system directories; the
crew home bias is signed toward the defense;
rest counts the NBA Cup finals and treats every season opener alike; `deficit_vs_time` uses the defense's own
possessions; the crowd table has no empty-arena variable and reports L2M counts for the development seasons only;
and the lineup audit adds a non-circular full-lineup check. See `docs/DECISIONS.md` (Stage 2 review) and
[docs/FOUL_FEATURES.md](../../../docs/FOUL_FEATURES.md).

## Files

- `alignment.json`: per season and game type, the cohort ledger's games and possessions and the row counts of the
  selected rows, feature table, target files and sequence index, plus the input receipt hashes.
- `lineup_audit.csv`: lineup coverage and agreement rates of the prefix lineups, with game, possession and
  possession-side counts. The four fouler/drawer rates divide by a count of fouls; for 2022-23 to 2025-26 they
  carry 3 decimals (`foul_stage2.PROTECTED_AUDIT_DECIMALS`), the development seasons 6.
- `feature_coverage.csv`: non-missing share per feature, season and game type (long format). `recent_foul` is
  left out: its missingness is a function of an earlier possession's outcome. The four `crew_*_pbp` sensitivity
  columns are left out for 2022-23 to 2025-26: a play-by-play crew is the set of officials who made a recorded
  call, so whether it is complete depends on the calls.

All three are written by `python -m whistle_research.foul_stage2 report`; the commands are in
[docs/FOUL_FEATURES.md](../../../docs/FOUL_FEATURES.md#reproduce).

## Alignment

Every one of the 943,418 selected possessions in the 4,758 included games has exactly one feature row, one target
row (in the file of its own season) and one sequence index entry, in `rows.selected.jsonl` order. Games and
possessions per season and game type equal the Stage 1 cohort ledger:

| Season | Regular season: games / possessions | Playoffs: games / possessions |
|---|---|---|
| 2020-21 | 703 / 140,142 | 48 / 9,299 |
| 2021-22 | 740 / 145,799 | 40 / 7,591 |
| 2022-23 | 727 / 144,842 | 49 / 9,508 |
| 2023-24 | 821 / 162,257 | 46 / 8,526 |
| 2024-25 | 799 / 158,810 | 39 / 7,522 |
| 2025-26 | 715 / 143,182 | 31 / 5,940 |

## Lineup audit

Percentages. "Known" is the share of possessions whose prefix lineup (events before the start event only) is
known. Both checks test the prefix lineups used as features against events at or after the start event, which
those lineups never use. The fouler and drawer shares of 2022-23 to 2025-26 are given to 0.1 point: their
denominator is a count of fouls, and the 6-decimal rates of the earlier report let that count be recovered by
integer search for a playoff row (Stage 3 review; `docs/EXPOSURE_INVENTORY.md`). At 0.1 point, at least 481
integer denominators spread over 94% of a narrow prior range fit every protected row
(`tests/v2/test_foul_stage2.py`).

- **Fouler / drawer**: among counted defensive fouls with a known lineup, the fouler in the defensive lineup and
  the drawer (when recorded) in the offensive lineup. "Explained" counts a miss as consistent when the player
  entered by substitution after the start event and before the foul.
- **Window**: for every possession side with a known lineup, each player with on-court evidence for that side from
  the start event up to the side's next substitution, and the player that substitution takes out (or brings in),
  must (or must not) be in the lineup. "Sides" counts the possession sides checked, "consistent" the share with
  every check passing, "confirmed" the share of lineup members seen on court in the window.

| Season | Type | Games | Possessions | Def known | Off known | Both known | Fouler in def | Drawer in off | Misses explained | Window sides | Window consistent | Members confirmed |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| 2020-21 | PO | 48 | 9,299 | 80.3 | 79.0 | 74.1 | 98.85 | 99.38 | all | 14,629 | 100 | 69.6 |
| 2020-21 | RS | 703 | 140,142 | 80.6 | 79.3 | 74.5 | 99.31 | 99.61 | all | 221,496 | 100 | 70.4 |
| 2021-22 | PO | 40 | 7,591 | 80.9 | 79.6 | 74.4 | 99.75 | 99.65 | all | 12,038 | 100 | 69.8 |
| 2021-22 | RS | 740 | 145,799 | 80.8 | 79.5 | 74.7 | 99.35 | 99.54 | all | 231,005 | 100 | 70.1 |
| 2022-23 | PO | 49 | 9,508 | 80.8 | 79.5 | 74.8 | 99.4 | 99.5 | all | 15,046 | 100 | 70.2 |
| 2022-23 | RS | 727 | 144,842 | 80.9 | 79.6 | 74.8 | 99.3 | 99.6 | all | 229,594 | 100 | 70.2 |
| 2023-24 | PO | 46 | 8,526 | 80.1 | 78.6 | 73.3 | 98.8 | 99.4 | all | 13,351 | 100 | 69.4 |
| 2023-24 | RS | 821 | 162,257 | 80.9 | 79.6 | 74.8 | 99.3 | 99.5 | all | 257,494 | 100 | 70.4 |
| 2024-25 | PO | 39 | 7,522 | 81.6 | 80.3 | 75.9 | 99.0 | 99.3 | all | 12,025 | 100 | 69.5 |
| 2024-25 | RS | 799 | 158,810 | 81.4 | 80.1 | 75.3 | 99.3 | 99.4 | all | 253,434 | 99.9976 | 70.4 |
| 2025-26 | PO | 31 | 5,940 | 81.1 | 79.8 | 74.7 | 98.9 | 99.2 | all | 9,418 | 100 | 67.8 |
| 2025-26 | RS | 715 | 143,182 | 82.0 | 80.8 | 76.1 | 99.2 | 99.4 | all | 229,658 | 100 | 69.6 |

- Stage 0's audit on 150 sampled 2021-22 games gave 99.3% (fouler) and 99.5% (drawer). On all 740 included
  2021-22 regular-season games the prefix lineups give 99.35% and 99.54%.
- The fouler/drawer check covers only 1–2 of the 10 players, and only in fouled possessions. Every fouler or drawer
  outside the start lineup entered by substitution during the possession.
- The window check covers every possession side with a known lineup and at least one check, and confirms about 70%
  of lineup members. Across all 1,499,188 possession sides checked it finds one inconsistency: in game 0022400061
  (2024-25), the feed records Boston's player 201143 leaving at 8:35 of the 4th quarter (an inserted correction)
  and again at 4:20 with no re-entry, so for 6 possession sides one member of Boston's lineup may be wrong. No
  rule that uses only earlier events can detect this; the retrospective lineups already treat the stretch as
  ambiguous.
- So among known prefix lineups, no fouler/drawer or full-lineup inconsistency was found apart from that one feed
  contradiction. The checks see only players who act or are substituted before the next substitution.
- The retrospective (whole-period) lineups feed only the tallies. Their coverage is 99.9–100% on both sides in every
  season. Their fouler/drawer agreement is not reported as evidence: the foul is itself evidence those lineups are
  built from, so it holds by construction (it stays in the B1 receipt as `retro_consistency_*`).

## Feature coverage

Non-missing share (%) for every feature that is ever missing; the 39 others are complete in every season and game
type (`feature_coverage.csv`, 81 features, 77 for 2022-23 to 2025-26: `recent_foul` is left out everywhere and the
`crew_*_pbp` columns outside the development seasons).

| Features | 20-21 RS | 20-21 PO | 21-22 RS | 21-22 PO | 22-23 RS | 22-23 PO | 23-24 RS | 23-24 PO | 24-25 RS | 24-25 PO | 25-26 RS | 25-26 PO |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `def_in_trouble`, `def_max_pf`, `def_sum_pf`, `def_lineup_commit_max`, `def_lineup_commit_sum` | 80.6 | 80.3 | 80.8 | 80.9 | 80.9 | 80.8 | 80.9 | 80.1 | 81.4 | 81.6 | 82.0 | 81.1 |
| `def_lineup_reb_share_max` | 80.3 | 80.3 | 80.8 | 80.9 | 80.9 | 80.8 | 80.9 | 80.1 | 81.4 | 81.6 | 82.0 | 81.1 |
| `def_star` | 56.3 | 80.3 | 80.8 | 80.9 | 80.9 | 80.8 | 80.9 | 80.1 | 81.4 | 81.6 | 82.0 | 81.1 |
| `off_in_trouble`, `off_max_pf`, `off_lineup_draw_max`, `off_lineup_draw_sum` | 79.3 | 79.0 | 79.5 | 79.6 | 79.6 | 79.5 | 79.6 | 78.6 | 80.1 | 80.3 | 80.8 | 79.8 |
| `off_lineup_ft_pct_mean`, `off_lineup_ft_pct_min`, `off_lineup_fta_rate_sum`, `off_lineup_reb_share_max`, `off_lineup_rim_share_max`, `off_lineup_rim_share_mean`, `off_lineup_usage_max` | 79.0 | 79.0 | 79.5 | 79.6 | 79.6 | 79.5 | 79.6 | 78.6 | 80.1 | 80.3 | 80.8 | 79.8 |
| `off_star` | 55.4 | 79.0 | 79.5 | 79.6 | 79.6 | 79.5 | 79.6 | 78.6 | 80.1 | 80.3 | 80.8 | 79.8 |
| `crew_rate_mean`, `crew_rate_max`, `crew_rate_min`, `crew_defense_bias` | 100.0 | 100.0 | 99.7 | 100.0 | 99.9 | 100.0 | 100.0 | 100.0 | 100.0 | 97.4 | 100.0 | 96.9 |
| `crew_*_pbp` (sensitivity only) | 98.9 | 100.0 | 99.5 | 100.0 | withheld | withheld | withheld | withheld | withheld | withheld | withheld | withheld |
| `playoff_game_number` | 0.0 | 100.0 | 0.0 | 100.0 | 0.0 | 100.0 | 0.0 | 100.0 | 0.0 | 100.0 | 0.0 | 100.0 |
| `prev_possession_seconds` | 98.0 | 97.9 | 97.9 | 97.9 | 98.0 | 97.9 | 98.0 | 97.8 | 98.0 | 97.9 | 98.0 | 97.9 |
| `game_foul_rate_so_far`, `lag_1` | 99.5 | 99.5 | 99.5 | 99.5 | 99.5 | 99.5 | 99.5 | 99.5 | 99.5 | 99.5 | 99.5 | 99.5 |
| `lag_2` … `lag_10` | 99.0 → 95.0 | 99.0 → 94.8 | 99.0 → 94.9 | 98.9 → 94.7 | 99.0 → 95.0 | 99.0 → 94.8 | 99.0 → 94.9 | 98.9 → 94.6 | 99.0 → 95.0 | 99.0 → 94.8 | 99.0 → 95.0 | 99.0 → 94.8 |
| `deficit_vs_time`, `possessions_left_est` | 6.8 | 6.7 | 6.6 | 6.3 | 6.7 | 6.5 | 6.6 | 6.4 | 6.6 | 6.9 | 6.5 | 6.6 |

Every missing pattern follows a declared rule; none is a defect:

- **Lineup features** are missing where the prefix lineup is unknown, mostly early in periods. Profile rates are
  also missing on the first study date (2020-12-22), hence 0.3 points lower in 2020-21.
- **Star indicators** are missing in early 2020-21 until 30 players have 1,000 prior offensive possessions.
- **Crew rates** use the metadata crew of the current game (owner crew rule). They are missing only in the 5
  included games with an unknown crew (2 in 2021-22, 1 in 2022-23, 1 each in the 2024-25 and 2025-26 playoffs;
  Stage 1 metadata). 15 of the 7,712 metadata games have an unknown crew: 8 whose assignments row has fewer than
  three officials, and 7 play-by-play playoff games (all of 2025-26 and 18 late 2024-25 playoff games take their
  crew from play-by-play) in which a fourth official, the alternate, has a recorded call. No play-by-play game has
  fewer than three officials. In play-by-play games this missingness therefore depends on recorded calls; it is
  published because the committed Stage 1 `game_metadata.csv` (`crew_known`) and the cohort ledger already give
  it, so it reveals nothing new. The play-by-play crew (sensitivity only) is not exactly three officials for 1.1%
  (2020-21) and 0.6% (2021-22) of regular-season possessions; later seasons are withheld.
- **Rest days** are complete: a season opener gets the cap (7) in every season, including 2020-21.
- **`playoff_game_number`** is missing in the regular season by definition. **Lags**, `game_foul_rate_so_far` and
  `prev_possession_seconds` are missing at the start of a game or period. **`deficit_vs_time`** and
  **`possessions_left_est`** exist only in the end-game window (last 3 minutes of the 4th quarter and overtime).

## Development-season sanity fit

PIPELINE SANITY CHECK ON DEVELOPMENT SEASONS ONLY; NOT EVIDENCE. Train on the 2020-21 regular season (703 games,
140,142 possessions), evaluate on the 2021-22 regular season (740 games, 145,799 possessions). The skill base is
the 2020-21 training rate. Trees use the Stage 0 parameters with `MAIN_TREE_FEATURES` (64 columns:
`playoff_game_number` is dropped because it is never observed in regular-season training rows; `recent_foul` is no
longer a main feature), and stop early on
70 whole held-out training games (Stage 0 used a random row split). The reference is the Stage 5 context
logistic (C = 0.1) refitted on the same rows.

| Model | McFadden skill | ROC AUC | PR AUC | Brier skill | Calibration slope |
|---|---:|---:|---:|---:|---:|
| Stage 5 context logistic (refit) | 0.0056 | 0.5540 | 0.2012 | 0.0051 | 0.81 |
| Stage 0 context logistic (for comparison) | 0.0056 | 0.554 | 0.201 | 0.0051 | 0.81 |
| Trees, `MAIN_TREE_FEATURES` (174 iterations) | 0.0189 | 0.5835 | 0.2347 | 0.0196 | 0.93 |
| Stage 0 best trees (for comparison) | 0.0202 | 0.5855 | 0.237 | 0.0208 | 0.99 |

- Trees minus reference: log loss −0.0061 per possession, whole-game 95% interval [−0.0068, −0.0055] (1,000
  resamples; Stage 0: −0.0067 [−0.0073, −0.0061]).
- End-game possessions (9,684): AUC 0.675 for the trees vs 0.585 for the reference. Other possessions: 0.575 vs
  0.549.
- With `recent_foul` still a main feature (`features_v3`) the fit gave 0.0193 and 0.5842 (152 iterations); the
  pre-review build gave 0.0190 and 0.5837 (209 iterations). The crew change does not touch 2020-21 or 2021-22
  (every crew there is an assignment or unknown). The feature rows come from `foul_lock.load_locked_frame` for
  2020-21 and 2021-22 only.
- The refit reference reproduces Stage 0's exactly, so the context columns, targets and rows agree. The trees land
  slightly below Stage 0's best, as expected from game-level early stopping and strictly available lineups.
- A univariate screen of every feature on the development seasons found no single feature with ROC AUC above
  0.57, which argues against a leak.
