# Foul-predictor feature contract (Stage 2)

Study `foul-predictor-v1`, Stage 2 ("features") of `docs/FOUL_PREDICTOR_PLAN.html` (§7, §8 and §12). This file
defines the possession-start feature table, the targets and how they are locked, the crowd subset and the
event-history store that later stages read, and how to rebuild them. The Stage 1 inputs are defined in
`docs/FOUL_DATA.md`.

**State (2026-12-11): implemented and automated-verified for 2020-21 to 2025-26; not frozen.** The feature
list is pre-registered by Stage 3 in `docs/FOUL_PREDICTOR_SPEC.md` (`foul-predictor-v1`), which binds this
module and the committed Stage 2 report. No model has used these tables except the development-season sanity
fit described in `research/foul_predictors_2026_12_11/stage2/README.md`.

**Outcome lock, phase 1.** No target, foul count, foul-based rate, score or WMI is printed, summarized or
committed for 2022-23 to 2025-26. Feature tables for every season are written to gitignored `output/`; prior
rates are computed internally from earlier dates' outcomes. Every outcome-bearing table (targets, features,
prefix lineups, in-game state, per-game tallies, crowd table, event history with its event positions) is stored
one season per file behind the lock, padded to a size fixed by its row count, and read only through `foul_lock`
(see Targets and the outcome lock). Stage 1's cohort files, which hold every season's targets and foul counts,
are refused by name and read only through `foul_lock` too. Committed Stage 2 artifacts hold only game and
possession counts, lineup coverage and agreement rates, and feature non-missing shares. Quantities that depend on
outcomes are not reported:
- the missingness of `recent_foul`, for any season (it is missing at a game's second possession only when the
  first had no counted foul);
- the missingness of the play-by-play crew columns (`*_pbp`) outside 2020-21 and 2021-22 (a play-by-play crew is
  the set of officials who made a recorded call, so whether it is complete depends on the calls);
- history-length coverage of the event store outside 2020-21 and 2021-22 (a function of event counts);
- the byte size of any locked file: files are padded (pickled foul-identity lists and compressed events would
  otherwise grow with the foul count), and manifests and receipts never give a payload size;
- any L2M figure (count or rate) that includes a season outside the development seasons (L2M coverage depends on
  the score; see Crowd subset).

## Pipeline and outputs

| Step | Module (version) | Output (gitignored, `output/foul-study/stage2/`) |
|---|---|---|
| B1 in-game snapshot | `foul_state` (`foul-state-v3`) | `state_v3/`: `locked/{state,player_game,team_game,game}/<season>.pkl` + `manifest.json`, `targets/<season>.pkl` + `manifest.json`, `receipt.json` |
| B2 prior rates and assembly | `foul_features` (`foul-features-v4`) | `features_v5/`: `locked/{features,lineups}/<season>.pkl` + `manifest.json`, `targets/<season>.pkl` + `manifest.json`, `data_dictionary.json`, `receipt.json` |
| Event-history store | `foul_sequences` (`foul-sequences-v3`) | `sequences_v3/`: `locked/events/<season>.<archive>.npz` + `manifest.json`, `index.npz`, `vocabulary.json`, `receipt.json` |
| Crowd subset | `foul_crowd` (`foul-crowd-v3`) | `crowd_v3/`: `locked/crowd/<season>.pkl` + `manifest.json`, `crowd_report.json` |
| Integration report | `foul_stage2 report` (`foul-stage2-report-v4`) | `report_v5/`, copied to the committed `research/foul_predictors_2026_12_11/stage2/{alignment.json,lineup_audit.csv,feature_coverage.csv}` |
| Development sanity fit | `foul_stage2 dev-sanity` (`foul-stage2-dev-sanity-v3`) | `dev_sanity_v5/result.json` |

The authoritative runs are `state_v3`, `sequences_v3`, `crowd_v3`, `features_v5`, `report_v5` and
`dev_sanity_v5` (`foul_guard.CURRENT_STAGE2_RUNS`). `foul-features-v4` (Stage 3, 2026-12-11) applies the owner's
crew rule to the current game and moves `recent_foul` into the history group; its targets are byte-identical to
`features_v3`'s, and the report's alignment counts are unchanged. `features_v5` (Stage 3 review, 2026-12-11) is
the same `foul-features-v4` table as `features_v4` (identical content digest, feature, lineup and target
manifests), rebuilt so that its receipt binds the reviewed `foul_features`, `foul_lock` and `foul_guard` and its
data dictionary carries the corrected crew availability text. `report_v5` (`foul-stage2-report-v4`) rounds the
2022-23 to 2025-26 fouler/drawer rates of the lineup audit to 3 decimals: their denominators count fouls, and at
6 decimals a playoff row gave its known-lineup foul count back by integer search. `dev_sanity_v5` equals
`dev_sanity_v4` apart from its input hashes. The `_v3` tables equalled the
`_v2` ones value for value (only storage changed: padded locked files, locked lineups, event positions moved into
the locked event files). The earlier `state/`, `features/`, `sequences/`, `crowd/`, `crowd_v1/`,
`sequences_v1/`, `dev_sanity/`, all `_v2` runs and the `_v3` and `_v4` feature, report and sanity runs, with
their console logs, are superseded: `foul_guard` refuses every file in them (`SUPERSEDED_STAGE2_RUNS`) until the owner
deletes them, and the current code also refuses the older schema and manifest versions.

- **Keys.** Every table is keyed by `(game_id, possession_number)` and carries `season`, `game_type`, `date`
  (the actually-played date) and `archive`. Keys are never predictors.
- **Rows.** One row per selected possession of the Stage 1 cohort (`cohort_v8_r2`): 943,418 possessions in 4,758
  included games. `foul_stage2 report` fails closed unless every selected possession has exactly one feature
  row, one target row in the file of its own season and one sequence index entry (in `rows.selected.jsonl`
  order), and unless games and possessions per season and game type equal the cohort ledger.
- **Storage.** pandas pickles and NumPy `.npz` (pyarrow is not approved). The feature table is about 640 MB
  (943,418 rows by 88 columns, mostly float64), one pickle per season, padded on disk to 1.5 times the
  development seasons' bytes per row (about 1 GB; see Targets and the outcome lock).
- **Hash binding.** `foul_state` refuses a cohort whose receipt is not ok, was not built with
  `canonical_candidate_v8` by the current `foul_cohort.MODULES`, or whose rows, states, ledger, metadata or
  archives differ from the hashes it records. `foul_features` refuses a B1 directory whose receipt is not ok,
  has another schema, or does not list the sha256 of every table manifest and of the target manifest it reads;
  each manifest binds its per-season files' sha256, which `foul_lock` checks on every read. `foul_sequences`
  applies the cohort checks itself. `foul_stage2 report` checks that the features were built from the state
  manifests on disk, that the sequence store and the crowd table were built from the same cohort and metadata,
  and that every locked file matches its manifest and every manifest its receipt.

## Availability rule

Every feature is available strictly before the possession's start event. The start event itself (a defensive
rebound, steal, made basket, and so on) is not available, because it can be the counted foul or carry its
information.

- **In-game state** (`foul_state`) is a pure streaming pass over the parser-ordered events. Each possession is
  snapshotted before its start event is processed. Clock, score, team fouls, personal fouls, lineups and the
  previous possession's ending are all recomputed from the event stream. The team-foul state must equal the
  Stage 1 `team_foul_states.jsonl` and the selected row on every row, and the rebuilt rows must equal the
  selected rows field for field, or the game fails.
- **Prior rates** (`foul_features`) use only games whose actually-played date is strictly earlier. Games are
  processed one played date at a time; a date's counts are added to the history only after all its games are
  featurized, so same-date games never see each other. Postponed games count on the date they were played.
- **Pre-game metadata** (schedule, eras, crews) comes from the outcome-free `games.csv` of Stage 1. The current
  game's crew identity is game metadata, like the date and home/away (owner crew rule; see Crews).
- **Exclusions.** Game ids, dates and season labels are never predictors. Rule-era indicators are. Team identity
  (`team_identity`) is kept only for the logistic baseline and is refused in `MAIN_TREE_FEATURES`.
  `foul_guard.FORBIDDEN_PREDICTORS` and the `TARGET_LIKE` set refuse outcome columns, current-possession counts,
  call-derived crew sets and crew-status flags.
- **Tests.** Deleting the start event and everything after it (and mutating the start event or its counted-foul
  status) leaves every earlier possession's state unchanged, on a synthetic game and on a real 2020-21 game
  (`tests/v2/test_foul_state.py`). Deleting every game after a cut date leaves every earlier feature row
  bit-identical on synthetic data (`tests/v2/test_foul_features.py`); the test treats the current game's crew
  identity as game metadata held fixed (its synthetic world includes play-by-play-sourced crews) and is strict for
  every other feature. The sequence store is checked the same way
  for slices of 1, 5 and 200 events (`tests/v2/test_foul_sequences.py`). One-off checks during the build repeated
  the deletion test on 7,889 possessions of 40 sampled development games and the cut-date test at three dates of
  the real development seasons; a univariate screen on the development seasons found no single feature with ROC
  AUC above 0.57. The independent review (2026-12-11, development seasons only, on the pre-review build; the fixes
  since changed definitions (current crew, rest, end-game units) and storage, not the snapshot or prior-date
  logic) repeated the truncation test on 12,049 possessions of 60 games (including 10 overtime and 10 playoff
  games) with 0 mismatches, and a mutant that lets the start event in was caught; recomputed 20 prior-rate columns
  from the tallies with dates strictly earlier (maximum difference 3.9e-16); and recomputed the schedule features
  at 295 cut dates with 0 mismatches.

## Feature groups

`foul_features.FEATURE_GROUPS` has 14 groups and 82 columns. `MAIN_TREE_FEATURES` is the 65 columns of the
11 main groups.

| Group | Columns | Main trees | Basis (plan §8) |
|---|---|---|---|
| `game_clock_score` | 8 | yes | period, clock, game seconds left, overtime, margin and squares, home (Stage 5) |
| `endgame_pressure` | 7 | yes | late window, defense trailing late, deficit vs the defense's own possessions left, foul-up-3, late-close |
| `team_fouls_bonus` | 6 | yes | team fouls this period, penalty (Rule 12 B.V), fouls to give, late-foul flag |
| `possession_start` | 3 | yes | how the previous possession ended, timeout after it, its length |
| `lineup_player_rates` | 4 | yes | sum and max of defenders' prior foul-commit and attackers' foul-draw rates |
| `lineup_profiles` | 10 | yes | attackers' rim share, FT%, FTA rate, rebounding, usage; star indicators |
| `player_foul_trouble` | 5 | yes | defenders' and attackers' personal fouls, players at or above period-based trouble |
| `game_flow` | 5 | yes | possessions and counted fouls so far, foul differential |
| `referee_crew` | 4 | yes | mean, max, min prior foul rate of the game's 3 officials (owner crew rule); their home bias signed toward the defense |
| `team_prior_rates` | 2 | yes | defense's prior fouls per possession, offense's prior fouls drawn |
| `schedule_setting` | 11 | yes | rest days (capped at 7), season opener, back-to-back, playoff and game number, rule eras |
| `team_identity` | 2 | no | offense and defense team ids (logistic baseline only) |
| `history_lags` | 11 | no | the Stage 5 recent-foul flag and counted-foul indicators of the previous 1..10 possessions in the game |
| `crew_pbp_sensitivity` | 4 | no | crew rates with play-by-play crews everywhere (sensitivity analysis only) |

The Stage 5 reference context (`plan_stage5.NUMERIC` plus the two team ids) is contained in the table and is
checked row by row against `plan_stage5.context`. The single tolerated difference is `late_close`: the table
keeps plan_stage5's NaN where the margin is unknown, where `foul_state` writes 0 outside the late window.

`elimination_game` is not built: it needs earlier games' winners (scores), which phase 1 forbids for the
protected seasons, and the outcome-free metadata has none. Attendance is not a feature of the main table (see
Crowd subset).

## Prior rates and shrinkage

Every prior rate is shrunk toward the running league value: `(numerator + k * prior) / (denominator + k)`.

| Rate | Denominator | k | Prior before any history (first study date, 2020-12-22) |
|---|---|---|---|
| Player fouls committed / drawn | on-court defensive / offensive possessions | 300 | 0.17 / 5 = 0.034 |
| Team fouls committed / drawn | defensive / offensive possessions | 1,000 | 0.17 |
| Referee foul rate (per official, crew mean/max/min) | possessions of games worked | 2,000 | 0.17 |
| Referee home bias (home − away counted fouls; signed toward the current defense) | possessions of games worked | 2,000 | 0 |
| Rim share (FGA within 4 ft) | FGA with a recorded distance | 100 | none: missing on the first date |
| Free-throw percentage | FTA | 50 | none: missing on the first date |
| FTA rate, rebound share, usage | on-court possessions | 300 | none: missing on the first date |

- **Constants were declared before any data was examined.** 0.17 is the plan's base rate (§3). The pseudo-counts
  for players, teams and referees are the plan's (§7).
- **Star rule.** `off_star`/`def_star` is 1 if any on-court player is in the league's top 30 by shrunk prior usage
  ((FGA + 0.44 FTA + TOV) per offensive possession) among players with at least 1,000 prior on-court offensive
  possessions. It is missing while fewer than 30 players are eligible (early 2020-21), never 0.
- **Tallies are consistent.** A player's events count only in possessions where he is in that possession's
  reconstructed lineup on the matching side, so numerators and denominators come from the same possessions
  (Stage 0 bug #2). Tallies use the retrospective lineups (below), which is safe because tallies feed only later
  dates.
- **History comes from the 4,758 quality-included games only.** Games the Stage 1 quality filter excluded add no
  player, team or referee history. Rest days use every metadata game.

## Schedule, setting and rule eras

- **Rest.** Days since the team's previous game on actually-played dates, capped at 7. Previous games are every
  metadata game plus the three NBA Cup finals, which no archive or metadata holds: 2023-12-09 (LAL v IND),
  2024-12-17 (MIL v OKC) and 2025-12-16 (NYK v SAS), all in Las Vegas (`foul_features.CUP_FINALS`, sources in the
  receipt). Without them six team-games were overstated by 2–3 days (IND 2023-12-11, LAL 2023-12-12, OKC
  2024-12-19, MIL 2024-12-20, NYK and SAS 2025-12-18). A season opener gets the cap, 7, in every season: an
  off-season always exceeds it, and the build checks that wherever the previous season is in the data. So rest
  is never missing, and 2020-21 openers are encoded like later ones (`off/def_season_opener` flags them).
  Play-in games are still absent from every archive and the metadata, so rest is overstated after one.
- **Playoffs.** `playoff` (0/1) and `playoff_game_number` (order of the game among the same two teams' games in
  that postseason by played date and game id; checked against the game id's last digit in all 482 playoff
  games; missing in the regular season).
- **Eras.** Indicators, never season labels:

  | Column | Definition | Source |
  |---|---|---|
  | `era_2021` | season ≥ 2021-22 | NBA points of emphasis for 2021-22 on non-basketball moves to draw fouls (plan §8) |
  | `era_2022` | season ≥ 2022-23 | 2022-23 transition take-foul rule (plan §8) |
  | `era_2024b` | played date ≥ 2024-02-01 | Seth Partnow's measurement of 5.2 fewer free throws per game after 1 Feb 2024, reported by NBC Sports on 2024-03-14 (<https://www.nbcsports.com/nba/news/scoring-free-throw-rates-are-down-after-the-all-star-break-did-the-nba-tweak-its-rules>); NBC Sports on 2024-03-15 dates the drop "since Feb. 1" (<https://nbcsports.com/nba/news/nba-tells-teams-in-memo-it-did-not-tell-referees-to-reduce-scoring>). The NBA denied a directive, so there is no official date. The date was fixed from these reports before any data was examined; 2024-02-22 (the first game day after the All-Star break) is the pre-declared sensitivity alternative. |

## Crews

- **Owner crew rule (2026-12-11), current game and history.** The crew is the Stage 1 metadata crew: the official
  pre-game assignment from the hashed `assignments.csv` where it has a row for the game; only where it has no row
  (all of 2025-26 and 18 late 2024-25 playoff games), the play-by-play `officialId` set with exactly three
  officials; otherwise unknown, never partial (fewer than three: unknown by the owner's rule; more than three:
  unknown by the Stage 1 rule "crews have exactly three officials", applied with it). `box.csv` is never used. Crew identity is a pre-game fact
  (assignments are published before tip-off); the play-by-play set is a measurement of it, with exact agreement
  6,352 / 6,396 = 0.9931 where both exist. It is therefore treated as game metadata, like the date and home/away:
  the deletion-invariance test holds it fixed and stays strict for everything else. In play-by-play games the
  crew is measured from the whole game's recorded calls; the owner's rule accepts that measurement, and it is the
  only exemption from the deletion-invariance test. No feature says which source a
  game used (`crew_source`, `crew_known` are forbidden predictors). Coverage of the main crew features is complete
  except the 5 included games with an unknown crew (97.4% of 2024-25 and 96.9% of 2025-26 playoff possessions).
  In play-by-play games this missingness depends on recorded calls; the shares are published because they follow
  from the committed Stage 1 metadata (`crew_known`) and ledger. The remaining limit: 15 of the 7,712 metadata
  games have an unknown crew, 8 because their assignments row has fewer than three officials and 7 play-by-play
  playoff games because a fourth official (the alternate) has a recorded call (2 of them included, one per test
  season); no play-by-play game has fewer than three officials. Official ids are aliased only as
  `foul_metadata.OFFICIAL_ID_ALIASES` (`26672` → `1630886`); a play-by-play id never seen before starts from the
  league prior (22 of the 1,230 2025-26 regular-season games have such an id). `foul-features-v3` (superseded) left the current crew missing wherever it
  was not an assignment.
- **`crew_defense_bias`** is the officials' mean shrunk prior (home − away counted fouls) per possession, signed
  toward the current defense (× +1 when the defense is home, × −1 when it is away), so a positive value means the
  crew has called more fouls on the side the defense is on. It replaces the home-oriented `crew_home_bias`,
  whose effect on the defense's foul flips with `offense_home` and so was unusable in a linear model without an
  interaction.
- **Sensitivity only.** The `crew_pbp_sensitivity` group uses the play-by-play crew everywhere (exactly three
  distinct non-replay `officialId` values, else unknown). `foul_guard.assert_no_forbidden_predictors` refuses
  every column named with a `pbp` word unless the caller opts into this analysis (`allow_pbp_sensitivity=True`),
  so a design matrix built from `FEATURE_COLUMNS` cannot include them by accident.
- **Sensitivity analysis.** The pre-registered analysis J(iv) refits the main model with the
  `crew_pbp_sensitivity` columns in place of `referee_crew` (play-by-play crews everywhere).

## Lineups and the lineup audit

`foul_state` reconstructs two lineups per possession.

- **Prefix lineups** feed the features (`def_player_1..5`/`off_player_1..5` in the locked `lineups` table, foul
  trouble, lineup rates and profiles). They use only events before the start event. A player's status follows his latest evidence in the
  period (appearance, substitution in or out), so one inconsistency affects only the stretch it leaves
  ambiguous (Stage 0 bug #6). A side's lineup is known when exactly five players are on court, none fouled out,
  none with a team conflict and no unusable substitution record in the period. Early in each period a lineup
  stays unknown until every player on the floor has been recorded: the defense is known for 80–82% of
  possessions, the offense for 79–81%, both for 73–76%.
- **Retrospective lineups** use the whole period and feed only the per-game tallies (known for about 99.9%).

The audit (`research/foul_predictors_2026_12_11/stage2/lineup_audit.csv`) reports, per season and game type,
coverage and two checks of the prefix lineups, which are built only from events before the start event:

- **Fouler and drawer.** Among counted defensive fouls with a known lineup (81.7–83.1% of counted fouls in the
  development seasons), the share whose fouler is in the defensive lineup and whose drawer (when recorded) is in
  the offensive lineup: 98.84–99.75% and 99.19–99.65%. A miss is explained when the player has a substitution-in
  event after the start event and before the foul. With that explanation, agreement is 100% in every season and
  game type. This tests only 1–2 of the 10 players, and only in fouled possessions.
- **Full-lineup window check.** For every possession side with a known lineup, the lineup cannot change before
  that side's next substitution, so every player with on-court evidence for the side from the start event up to
  that substitution (shooters, assisters, rebounders, foulers, fouled players, stealers, blockers and so on), and
  the player that substitution takes out, must be in the lineup, and the player it brings in must not. About 70%
  of lineup members are confirmed this way. Agreement is 100% in every season and game type except one
  inconsistency in the 2024-25 regular season: in game 0022400061 the feed records Boston's player 201143 leaving
  at 8:35 of the 4th quarter (an inserted correction, action numbers 552–553) and again at 4:20 with no re-entry,
  so for 6 possession sides between those times the lineup holds 1628436 where the 4:20 record implies 201143.
  No rule that uses only earlier events can detect this, and the retrospective lineups already treat that stretch
  as ambiguous.
- **Retrospective lineups** are not evidence for this audit: the foul is itself "appear" evidence that the
  retrospective lineup is built from, so its fouler/drawer agreement holds by construction. Those rates stay in
  the B1 receipt as a consistency check (`retro_consistency_*`), not in the table.

## Targets and the outcome lock

- **Targets** (`foul_state.TARGET_COLUMNS`): `y_any` (at least one counted defensive foul; equals the cohort
  `outcome` on every row), `y_shooting`, `y_nonshooting`, `n_counted`, `fouler_ids`, `drawer_ids`. A counted foul
  is shooting when its subType or descriptor is `shooting`; every other counted foul must carry a known
  non-shooting descriptor or the game fails. Flagrant and punching fouls count as non-shooting, because the feed
  does not record whether the player was shooting.
- **Targets.** No target column enters the state or feature tables. Targets are written only by
  `foul_lock.write_targets` as `targets/<season>.pkl` plus a manifest (sha256, rows and the padding record, no file
  size). B2 re-stores B1's targets row-aligned to the feature rows with `foul_lock.copy_targets`, so no target value
  passes through `foul_features`.
- **The feature and state tables reproduce the targets.** On the rows of one game, the next possession's `lag_1`
  is `y_any`, and the change in `def_committed_so_far + off_committed_so_far` is `n_counted`;
  `game_foul_rate_so_far`, `recent_foul`, the team-foul and personal-foul columns, `offense_margin` (a score) and
  every prior rate are foul counts, foul-based rates or scores as well. So these tables are locked exactly like the
  targets: `foul_lock.write_locked_frame` stores them as `locked/<table>/<season>.pkl` plus a manifest (sha256,
  rows and the padding record only). The same holds for B1's per-game tallies (`player_game`, `team_game`, `game`),
  the prefix lineups (`locked/lineups/`: a lineup that changes or becomes known between consecutive possessions
  marks a dead ball or a player named on an event, such as a foul), the crowd table and the sequence store's events
  and event positions (`locked/events/<season>.<archive>.npz`, `foul_lock.write_locked_arrays`). Workers return
  their frames in memory; no per-archive part file is written.
- **Padding (second review).** The guard sees opens, not `stat`, and a payload's size is itself outcome-bearing (a
  pickled target file grows with its foul-identity lists, a compressed event file with its events). Every target
  and locked file is therefore stored as a magic header, the payload length, the payload and zeros, padded to
  exactly `base + per_row × rows` bytes: `rows` is the file's row count (possessions or games; for an event file
  the archive's selected possessions), `base` is 64 KiB and `per_row` is 1.5 times the largest payload per row
  among the development-season files of that write, so it never depends on a protected season. A payload over
  its budget fails the write with nothing written. Loaders refuse a file whose size, header or padding differs
  from the manifest. `ls -l` therefore shows only row counts, which are reported anyway.
- **Reading.** `foul_guard` refuses every open of a `targets/<season>.pkl` or `locked/<table>/<season>…` file
  outside `foul_lock.py` (by name anywhere, so a copy or symlink is refused too). It also refuses, with no
  allowance, the pre-review single-file tables (`features.pkl`, `state.pkl`, `player_game.pkl`, `team_game.pkl`,
  `game.pkl`, `crowd.pkl`, `events_cdnnba_*.npz`, `*.targets_raw.pkl`) and every file of the superseded runs
  (`foul_guard.SUPERSEDED_STAGE2_RUNS`: the pre-review runs, all `_v2` runs and their console logs, whose receipts,
  reports and logs hold per-season file sizes, protected L2M counts, a pooled L2M rate, call-dependent missingness
  or event positions) while they exist.
  `foul_lock.load_targets(dir, seasons, purpose)`, `load_locked_frame(dir, table, seasons, purpose)` and
  `load_locked_arrays(…)` check the lock for the requested seasons before touching any file, verify each file's
  sha256 and season, and record the purpose and lock state (`access_log`). `SequenceStore.load(dir, seasons,
  purpose)` loads events through `load_locked_arrays`. `foul_lock.target_keys` and `locked_keys` return key columns
  only (for alignment audits); they and `copy_targets` read every season because they return no outcome-bearing
  value. `load_locked_frame_for_build` returns every season but only to `foul_features.run`, which writes the
  feature table and never summarizes it (any other caller is refused and recorded as a guard violation). Feature
  coverage is computed by that builder, before storage.
- **Stage 1 cohort files (second review).** `rows.selected.jsonl`, `rows_<archive>.jsonl`, `team_foul_states.jsonl`
  and the cohort's per-archive parts hold every season's `outcome`, `defense_counted_fouls` and
  `counted_foul_events`. `foul_guard` refuses them by name anywhere (`COHORT_OUTCOME_PATTERNS`), so
  `pd.read_json("rows.selected.jsonl", lines=True)` raises under the guard. Stage 2 reads them only through
  `foul_lock`: `cohort_file_sha256` (hash only), `cohort_identity_rows(path, fields)` (only
  `COHORT_IDENTITY_FIELDS`: ids, season, game type, date, archive, period, clock, teams, home side, start type;
  never outcomes, foul counts or scores) and `open_cohort_file_for_build` (full rows, only for `foul_state`'s two
  per-archive readers, which hand them to the builder that locks them). Stage 1's own writer and report
  (`foul_cohort.process_archive`/`_merge_selected`, `foul_stage1.read_selected`/`_sha`; they keep identity fields
  and hashes only) are recognised on the call stack (`COHORT_FILE_USERS`), because editing them would change the
  Stage 1 receipts' module hashes. The name rule also covers the Stage 5 sub-study's `rows.selected.jsonl` and
  `team_foul_states.jsonl`.
- **Lock state** (`foul-outcome-lock-v1`) is derived from git on every check, never from a flag or variable.
  - Phase 1 (2022-23 to 2025-26 locked) lifts only when `main` fetched from the study repository has a
    `docs/FOUL_PREDICTOR_SPEC.md` with exactly one bare line `spec_sha256: <64 lowercase hex>` equal to
    `foul_spec.specification_sha256()` computed locally and every bound repository file is identical there
    (Stage 3), or when the freeze tag is verified (below).
  - The freeze tag `foul-spec-v1-freeze` is verified by `foul_lock` itself (Stage 3 review): its commit is cloned
    into a fresh repository and must be the commit `ls-remote` lists; its spec line must equal the local hash; and
    every bound file, the gatekeepers `foul_freeze.py`, `foul_lock.py`, `foul_guard.py` and the freeze manifest
    must be identical at the tag.
  - Phase 2 (2024-25 and 2025-26 locked) lifts only after phase 1, when the freeze tag is verified and
    `foul_freeze.verify()`, imported from this checkout's `foul_freeze.py`, returns exactly `True`.
  - A failed fetch, a missing module, a malformed spec line or any error keeps the lock on. `origin` must be
    `github.com/ryankalfus/nba-whistle-momentum-index`.
  - The fetch never runs in this checkout (second review): `main`'s tip is cloned bare (depth 1, no blobs but the
    spec's) into a fresh temporary directory, and `ls-remote` runs there, against a URL built from that name
    (`https://github.com/ryankalfus/nba-whistle-momentum-index.git`, or the `git@github.com:` form when
    `origin` uses SSH); the configured origin only
    picks the transport, so a `file://` or relative-path look-alike never reaches git. Repository discovery
    stops at the temporary directory. So the checkout's own configuration (a URL-scoped
    `http.<url>.sslVerify=false`, which `-c http.sslVerify=true` does not override, `http.curloptResolve`,
    `remote.origin.uploadpack`, a hand-moved ref) cannot stand in for a push; a test shows the uploadpack
    redirect working in the checkout and failing against the lock. User-level ssh configuration still applies
    to an SSH origin.
  - git is run by absolute path from `/usr/bin`, `/bin`, `/usr/local/bin` or `/opt/homebrew/bin`, never from the
    caller's `PATH` (a substitute `git` first on `PATH` could otherwise answer for origin); the path is recorded in
    the lock state. It runs with a fixed environment (no `GIT_*` or other caller variable; `PATH` = those
    directories; `HOME` from the user database; `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`) and with
    command-line settings that keep TLS verification on, drop proxies and disable hooks. On macOS the keychain
    credential helper is set explicitly, so a private HTTPS origin still authenticates. No trusted git: locked.
  - 2020-21 and 2021-22 are always readable, without git.
- **Still outside the lock.** The raw play-by-play archives hold everything and are read only by the builders.
  The Stage 1 cohort files are refused but not padded: `stat` still shows their sizes (JSON foul-event lists grow
  with the foul count), and `rows_<archive>.jsonl` is one file per archive, so its size tracks that season's
  fouls. Padding them would mean rewriting Stage 1's published cohort; this is a recorded limit. The superseded
  runs' unpadded locked files keep the same size channel until the owner deletes them. The guard covers opens by
  foul-study code that installs it; it does not stop a shell, another program or deliberate calls into the
  registered builder functions.

## Crowd subset

Attendance exists only in the two L2M files, which cover games with a Last Two Minute report (close finishes), so
its coverage depends on the score. It stays out of the main table and model (plan §8). `foul_crowd` builds the
crowd table for the stated-selection crowd analysis: one row per metadata game (game id, season, game type,
played date, `l2m_subset`, `in_box`, `in_bkref`, attendance, source, `attendance_zero_recorded`), stored per season
through the lock (`locked/crowd/<season>.pkl`), because `l2m_subset` is score-derived.

- Only id, date, home, away and attendance columns are read, through `foul_guard.allow_l2m_attendance`, after the
  files' sha256 match `source_manifest.json`. This narrows Stage 1's flat refusal of `attendance.csv` and
  `box.csv` to that one reader; every other open is still refused.
- The box file is joined on `GAME_ID`, the Basketball-Reference file on (date, home tricode), with BRK→BKN,
  CHO→CHA, PHO→PHX checked on every row; any date, home or away disagreement with the metadata fails the build.
  Box attendance is used first. In the development seasons the two files agree in 609 of 610 games where both
  record it (99.84%). No agreement figure includes a later season (second review: a rate pooled over every season
  next to that numerator and denominator gives back the number of protected-season games in both files).
- **No empty-arena variable.** Neither `NA` nor 0 says whether fans were present, so no empty-arena reading is
  derived from them and `NA` stays missing:
  - `NA` covers games with fans: Utah admitted fans all of 2020-21, yet UTA v MIN on 2021-04-24 is `NA` between
    home games with 5,546 and 6,506; Cleveland is `NA` on 2021-01-25 and 2021-02-01 between 1,944 and 2,720.
  - It also covers games without fans: Toronto played 2022-01-09 and 2022-01-11 with no spectators (Ontario's
    rules from 5 January 2022), and both are `NA`.
  - The only recorded 0 (0022100850, TOR v DEN, 2022-02-12) had about 300 fans (CBS Sports/AP game report), so a
    recorded 0 is set to missing; `attendance_zero_recorded` keeps the trace.
  - A correct crowd-restriction variable needs a dated, sourced list of fan-admission rules (2020-21 per-team
    reopening dates; Toronto from 2021-12-31 to 2022-02-28). Whether to build one is an owner decision.
- **Outcome lock.** Per-season L2M game, attendance, zero, source and unmatched counts and the source agreement are
  reported (console and `crowd_report.json`) only for 2020-21 and 2021-22; protected seasons show their metadata
  game count and a "withheld" marker, and no count or rate pools them.
- The L2M files end on 2025-04-09 (box) and 2023-11-06 (Basketball-Reference), so 2025-26 and the 2024-25
  playoffs have no attendance.

## Sequence store

`foul_sequences` stores every included game's parser-ordered events for the planned sequence model.

- **Per event:** `token` (`actionType|subType|descriptor`, lowercased; a key seen fewer than 20 times backs off to
  `actionType|subType|*`, then `<UNK>`; `<PAD>` = 0, `<UNK>` = 1), side, period, clock, game-clock seconds since
  the previous event, score margin before the event, `is_foul_counted`, shot result, distance and location,
  court side, 13 qualifier bits, `possession_start`, and `action_number` for tracing only.
- **Vocabulary.** 190 tokens, built only from included 2020-21 and 2021-22 events. Unknown-token rates are
  4.5e-5 to 7.1e-5 and backoff rates 7e-5 to 2.2e-4 in every season.
- **Slices** (`slice_history`, `slice_batch`) return the last *k* events strictly before the start event, within
  the same game, left-padded, offense-relative (side 0 offense, 1 defense, 2 none, 3 pad; margin from the
  offense's view) and rotated so the attacked basket is on the left. In 2020-21 and 2021-22 about 88% of
  possessions have at least 50 earlier events, 80% at least 100 and 62% at least 200. History length is a function
  of event counts (a fouled possession adds the foul and its free throws), so it is not reported for later seasons.
- `index.npz` is aligned to `rows.selected.jsonl` order and holds `game_id`, `possession_number`, `season`,
  `game_type`, the archive code and `offense_side` only. A rebuild is byte-identical.
- **Locked events and positions.** The events carry fouls (tokens, `is_foul_counted`) and scores, and the start
  positions of consecutive possessions give each possession's event count, which tracks its outcome. So each
  archive's events and its rows' positions (`index_rows`, `start_event_index`, `game_event_start`,
  `start_in_game`; the `_v2` store kept the positions in the unlocked index) are stored as
  `locked/events/<season>.<archive>.npz` through `foul_lock`. `SequenceStore.load(dir, seasons, purpose)` loads the
  index and the events and positions of `seasons` only after the lock check; `SequenceStore.load_index(dir)` loads
  the index alone. Slicing a row of a season that was not loaded is refused. The receipt gives file sizes only for
  the two unlocked files.

## Known limits

- **Lineup coverage.** About a quarter of possessions lack at least one prefix lineup, mostly early in periods,
  so every lineup feature is missing there. That is the price of strict availability.
- **Crews.** Owner crew rule (see Crews): 15 of the 7,712 metadata games have an unknown crew (8 incomplete
  assignment rows; 7 play-by-play playoff games where the alternate, a fourth official, has a recorded call). In
  play-by-play games (all of 2025-26 and 18 late 2024-25 playoff games) the crew is measured from recorded calls.
- **`deficit_vs_time`** counts both terms in the defense's own possessions: `deficit_possessions` (scoring
  possessions it needs, ceil(margin / 3)) minus `possessions_left_est` (clock / 28; about one possession every
  14 s for both teams together, alternating). Positive means the trailing defense cannot expect enough possessions
  of its own. Stage 0 divided by 14 (both teams' possessions), which mixed units.
- **One lineup inconsistency** (game 0022400061, 6 possession sides) cannot be resolved from events before the
  start; see the lineup audit.
- **History from included games only.** Excluded games add no rate history.
- **`after_timeout`** counts timeouts after the previous decisive event, so a timeout called immediately after a
  defensive rebound or steal (after the start event) is not seen. `jump_ball` is rare as a previous ending,
  because held-ball jumps are themselves start events.
- **Fouls to give.** `fouls_to_give_defense` = 0 in the penalty; 1 in the last 2 minutes of a period when not in
  the penalty (Rule 12 B.V.1.c); otherwise 4 − team fouls (3 − team fouls in overtime). The plan's
  "quota − 1 − fouls" is the same quantity when the quota is read as the penalized (5th, or 4th in overtime) foul.
- **scikit-learn 1.9.1** cannot bin a column with no observed value; `playoff_game_number` is entirely missing on
  regular-season-only training rows, so such fits must drop it (the dev sanity fit records this).
- **LightGBM** (`foul` extra) needs an OpenMP runtime on macOS. It uses scikit-learn's bundled `libomp` through
  `DYLD_FALLBACK_LIBRARY_PATH=<site-packages>/sklearn/.dylibs` (Stage 3 decision); nothing is downloaded or
  installed.

## Reproduce

From the repository root, with the Stage 1 outputs in `output/foul-study/stage1/` and the archives in their cache
directories:

```sh
S=output/foul-study/stage2
M=output/foul-study/stage1/metadata_v2/games.csv
.venv/bin/python -m whistle_research.foul_state --cohort output/foul-study/stage1/cohort_v8_r2 --metadata $M \
  --output $S/state_v3 --workers 12
.venv/bin/python -m whistle_research.foul_features --state $S/state_v3 --metadata $M \
  --pbp-officials output/foul-study/stage1/metadata_v2/pbp_officials_diagnostics.csv --output $S/features_v5
.venv/bin/python -m whistle_research.foul_sequences --cohort output/foul-study/stage1/cohort_v8_r2 --metadata $M \
  --output $S/sequences_v3 --workers 10
.venv/bin/python -m whistle_research.foul_crowd --metadata $M --output $S/crowd_v3
.venv/bin/python -m whistle_research.foul_stage2 report --cohort output/foul-study/stage1/cohort_v8_r2 \
  --state $S/state_v3 --features $S/features_v5 --sequences $S/sequences_v3 --crowd $S/crowd_v3 \
  --output $S/report_v5   # then copy its three files to research/foul_predictors_2026_12_11/stage2/
.venv/bin/python -m whistle_research.foul_stage2 dev-sanity --features $S/features_v5 --output $S/dev_sanity_v5
.venv/bin/python -m whistle_research.foul_stage2 dictionary   # the data dictionary below
```

- Every build, `report` included, refuses an existing output directory.
- Runtimes (Apple M5 Pro): state 46 s on 12 workers; features 15 s (`features_v5`); sequences (10 workers) and
  crowd run side by side in about 33 s; report and dev sanity a few seconds each.
- Sizes (padded): `state_v3/` 722 MB, `features_v5/` 1.1 GB, `sequences_v3/` 37 MB, `crowd_v3/` 1.2 MB.
- `.venv/bin/python -m whistle_research.foul_lock` prints the lock state (it clones `main`'s tip from GitHub).
- Optional extras: `.venv/bin/python -m pip install --only-binary=:all: -r requirements-foul.lock`
  (`lightgbm==4.7.0`, `shap==0.54.1`, `torch==2.15.0` and nine pinned new dependencies; core pins unchanged).

## Data dictionary

Generated from `foul_features.data_dictionary()` (also written to `features_v5/data_dictionary.json`); a test keeps
this section in step with the code.

<!-- data-dictionary:start (generated by `python -m whistle_research.foul_stage2 dictionary`) -->

#### `key`: keys (never predictors)

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `game_id` | key | NBA game id (key, never a predictor). | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `possession_number` | key | Possession number within the game (key). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | never missing |
| `season` | key | Season label (key, never a predictor). | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `game_type` | key | regular_season or playoffs (key; the predictor is `playoff`). | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `date` | key | Actually-played America/New_York date (key, never a predictor). | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `archive` | key | Source play-by-play archive (key). | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |

#### `game_clock_score`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `period` | numeric | Period of the start event (5+ = overtime). Equals the plan_stage5 context column (checked on every row). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `clock` | numeric | Seconds left in the period at the last event before the start event (period length at a period start). Equals the plan_stage5 context column (checked on every row). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `game_seconds_left` | numeric | Regulation basis: (4 - period) * 720 + clock in regulation; clock in overtime (5-minute periods). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `is_overtime` | numeric | 1 if period > 4. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `offense_margin` | numeric | Offense score minus defense score before the start event (= -score_difference). Equals the plan_stage5 context column (checked on every row). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `offense_home` | numeric | 1 if the offense is the home team. Equals the plan_stage5 context column (checked on every row). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `clock_squared` | numeric | clock squared (plan_stage5). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN when clock is NaN |
| `margin_squared` | numeric | offense_margin squared (plan_stage5). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN when offense_margin is NaN |

#### `endgame_pressure`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `endgame_window` | numeric | 1 if period >= 4 and clock <= 180 (last 3 minutes of Q4 and of each overtime). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `defense_trailing_late` | numeric | 1 if in the endgame window and the defense trails (offense_margin > 0); 0 outside it. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `deficit_possessions` | numeric | Defense deficit in possessions: ceil(max(offense_margin, 0) / 3). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `possessions_left_est` | numeric | The defense's own possessions left: clock / 28 inside the endgame window (about one possession every 14 s for both teams together, alternating); missing outside it. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `deficit_vs_time` | numeric | deficit_possessions - possessions_left_est inside the endgame window (both in the defense's own possessions; > 0: the defense needs more scoring possessions than it can expect); missing outside it. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `foul_up_3` | numeric | 1 if period >= 4, clock <= 24 and the defense leads by exactly 3. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `late_close` | numeric | 1 if period >= 4, clock <= 120 and \|offense_margin\| <= 10, exactly as plan_stage5 (verified per row against foul_state's late_close). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN when clock or offense_margin is NaN (plan_stage5 rule; foul_state writes 0 there outside the late window) |

#### `team_fouls_bonus`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `defense_team_fouls` | numeric | Defense team fouls this period before the start (team_fouls rules); missing if uncertain. Equals the plan_stage5 context column (checked on every row). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `offense_team_fouls` | numeric | Offense team fouls this period before the start; missing if uncertain. Equals the plan_stage5 context column (checked on every row). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `defense_in_penalty` | numeric | 1 if the defense's next common foul is penalized (Rule 12 B.V); missing if unknown. Equals the plan_stage5 context column (checked on every row). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `offense_in_penalty` | numeric | 1 if the offense's next common foul is penalized; missing if unknown. Equals the plan_stage5 context column (checked on every row). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `fouls_to_give_defense` | numeric | Defense team fouls left before a common foul is penalized: 0 in the penalty; 1 in the last 2 minutes (one free foul, B.V.1.c); else quota - team fouls (quota 4, 3 in OT). | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `defense_last2min_foul` | numeric | 1 if the defense already has a team foul in the last 2 minutes of this period. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |

#### `possession_start`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `prev_end` | categorical | Category of the last decisive event before the start event in this period; period_start if none. Decisive: field goals, non-technical free throws (last of a trip: *_ft_last; others: other), turnovers (live if the turnover names a stealer; 'offensive foul' turnovers: offensive_foul), offensive fouls, jump balls, steals and defensive rebounds (other). Offensive rebounds, violations (a possession they end is recorded as a turnover; a defensive goaltending or lane record leaves the basket or free throw as the end), other fouls, technical free throws and administrative events are not decisive. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `after_timeout` | numeric | 1 if a timeout was recorded after the last decisive event and before the start event. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `prev_possession_seconds` | numeric | Previous possession start clock minus this start clock, same period; missing at the first possession of a period. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |

#### `lineup_player_rates`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `def_lineup_commit_sum` | numeric | Sum over the 5 defenders of shrunk prior fouls committed per on-court defensive possession, k=300 toward the running league player rate. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). |
| `def_lineup_commit_max` | numeric | Max over the 5 defenders of the same shrunk commit rate. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). |
| `off_lineup_draw_sum` | numeric | Sum over the 5 offensive players of shrunk prior fouls drawn per on-court offensive possession, k=300. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). |
| `off_lineup_draw_max` | numeric | Max over the 5 offensive players of the same shrunk draw rate. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). |

#### `lineup_profiles`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `off_lineup_rim_share_mean` | numeric | Mean over the 5 offensive players of shrunk prior share of FGA within 4 ft, k=100 FGA toward the league share. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). NaN on the first study date (no league share yet). |
| `off_lineup_rim_share_max` | numeric | Max over the 5 offensive players of the same rim share. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). NaN on the first study date. |
| `off_lineup_ft_pct_mean` | numeric | Mean over the 5 offensive players of shrunk prior FT% (FTM/FTA), k=50 FTA toward the league FT%. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). NaN on the first study date. |
| `off_lineup_ft_pct_min` | numeric | Min over the 5 offensive players of the same FT% (hack-a-player proxy). | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). NaN on the first study date. |
| `off_lineup_fta_rate_sum` | numeric | Sum over the 5 offensive players of shrunk prior FTA per on-court offensive possession, k=300. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). NaN on the first study date. |
| `def_lineup_reb_share_max` | numeric | Max over the 5 defenders of shrunk prior rebounds (OREB+DREB) per on-court possession (offense + defense), k=300 ('bigs' proxy). | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). NaN on the first study date. |
| `off_lineup_reb_share_max` | numeric | Max over the 5 offensive players of the same rebound rate. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). NaN on the first study date. |
| `off_lineup_usage_max` | numeric | Max over the 5 offensive players of shrunk prior usage (FGA + 0.44 FTA + TOV) per on-court offensive possession, k=300. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). NaN on the first study date. |
| `off_star` | numeric | 1 if any offensive player is a 'star': shrunk prior usage in the league top 30 (ties included) among players with >= 1,000 prior on-court offensive possessions at that date. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). NaN while fewer than 30 players are eligible (early 2020-21). |
| `def_star` | numeric | 1 if any defender is a 'star' by the same usage rule. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | NaN when that side's reconstructed lineup is unknown (not exactly 5 known players). NaN while fewer than 30 players are eligible. |

#### `player_foul_trouble`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `def_max_pf` | numeric | Max personal fouls (running foulPersonalTotal) among the 5 prefix-lineup defenders. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `def_sum_pf` | numeric | Sum of the defenders' personal fouls. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `def_in_trouble` | numeric | Defenders with personal fouls >= 2/3/4/5 in Q1/Q2/Q3/Q4+OT. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `off_max_pf` | numeric | Max personal fouls among the 5 prefix-lineup offensive players. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `off_in_trouble` | numeric | Offensive players at or over the foul-trouble threshold. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |

#### `game_flow`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `game_possessions_so_far` | numeric | Possessions before this one in the game. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `game_foul_rate_so_far` | numeric | Counted defensive fouls (both teams) / possessions so far; missing at the first possession. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `def_committed_so_far` | numeric | Counted defensive fouls committed by the current defense so far this game. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `off_committed_so_far` | numeric | Counted defensive fouls committed by the current offense (while defending) so far. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `foul_differential` | numeric | def_committed_so_far - off_committed_so_far. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |

#### `referee_crew`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `crew_rate_mean` | numeric | Mean over the crew's 3 officials of shrunk prior game fouls per possession (counted fouls of games they worked / possessions), k=2000 toward the league rate; first-date prior 0.17. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. Crew identity (current game and history): the metadata crew, game metadata like the date and home/away (owner rule, 2026-12-11): the pre-game assignment where assignments.csv has a row, otherwise the play-by-play officialId set when it has exactly 3 officials (all of 2025-26 and 18 late 2024-25 playoff games; 0.9931 exact agreement where both exist). In those play-by-play games the crew is measured from the whole game's recorded calls; the owner's rule accepts that measurement of a pre-game fact, and it is the only exemption from the deletion-invariance test. | NaN for the 15 metadata games with an unknown crew, never partial: 8 whose assignments row has fewer than 3 officials (3 included) and 7 play-by-play playoff games in which a 4th official (the alternate) has a recorded call (2 included, one each in the 2024-25 and 2025-26 playoffs). In play-by-play games missingness therefore depends on calls; it is reported because the committed Stage 1 game_metadata.csv already records crew_known per game. |
| `crew_rate_max` | numeric | Max over the 3 officials of the same shrunk rate. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. Crew identity (current game and history): the metadata crew, game metadata like the date and home/away (owner rule, 2026-12-11): the pre-game assignment where assignments.csv has a row, otherwise the play-by-play officialId set when it has exactly 3 officials (all of 2025-26 and 18 late 2024-25 playoff games; 0.9931 exact agreement where both exist). In those play-by-play games the crew is measured from the whole game's recorded calls; the owner's rule accepts that measurement of a pre-game fact, and it is the only exemption from the deletion-invariance test. | NaN for the 15 metadata games with an unknown crew, never partial: 8 whose assignments row has fewer than 3 officials (3 included) and 7 play-by-play playoff games in which a 4th official (the alternate) has a recorded call (2 included, one each in the 2024-25 and 2025-26 playoffs). In play-by-play games missingness therefore depends on calls; it is reported because the committed Stage 1 game_metadata.csv already records crew_known per game. |
| `crew_rate_min` | numeric | Min over the 3 officials of the same shrunk rate. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. Crew identity (current game and history): the metadata crew, game metadata like the date and home/away (owner rule, 2026-12-11): the pre-game assignment where assignments.csv has a row, otherwise the play-by-play officialId set when it has exactly 3 officials (all of 2025-26 and 18 late 2024-25 playoff games; 0.9931 exact agreement where both exist). In those play-by-play games the crew is measured from the whole game's recorded calls; the owner's rule accepts that measurement of a pre-game fact, and it is the only exemption from the deletion-invariance test. | NaN for the 15 metadata games with an unknown crew, never partial: 8 whose assignments row has fewer than 3 officials (3 included) and 7 play-by-play playoff games in which a 4th official (the alternate) has a recorded call (2 included, one each in the 2024-25 and 2025-26 playoffs). In play-by-play games missingness therefore depends on calls; it is reported because the committed Stage 1 game_metadata.csv already records crew_known per game. |
| `crew_defense_bias` | numeric | Mean over the 3 officials of shrunk prior (home counted fouls - away counted fouls) per possession, k=2000 toward the league value (first-date prior 0), signed toward the current defense: x(+1) when the defense is home, x(-1) when it is away. Positive: the crew has called more fouls on the side the defense is on. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. Crew identity (current game and history): the metadata crew, game metadata like the date and home/away (owner rule, 2026-12-11): the pre-game assignment where assignments.csv has a row, otherwise the play-by-play officialId set when it has exactly 3 officials (all of 2025-26 and 18 late 2024-25 playoff games; 0.9931 exact agreement where both exist). In those play-by-play games the crew is measured from the whole game's recorded calls; the owner's rule accepts that measurement of a pre-game fact, and it is the only exemption from the deletion-invariance test. | NaN for the 15 metadata games with an unknown crew, never partial: 8 whose assignments row has fewer than 3 officials (3 included) and 7 play-by-play playoff games in which a 4th official (the alternate) has a recorded call (2 included, one each in the 2024-25 and 2025-26 playoffs). In play-by-play games missingness therefore depends on calls; it is reported because the committed Stage 1 game_metadata.csv already records crew_known per game. |

#### `team_prior_rates`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `def_team_commit_rate` | numeric | Defense team's shrunk prior fouls committed per defensive possession, k=1000 toward the league team rate; first-date prior 0.17. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | never missing |
| `off_team_draw_rate` | numeric | Offense team's shrunk prior fouls drawn per offensive possession, k=1000; first-date prior 0.17. | Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than this game's date; same-date games never see each other. | never missing |

#### `schedule_setting`: main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `off_rest_days` | numeric | Days since the offense team's previous game (metadata games and the three NBA Cup finals, played dates), capped at 7; 7 for a season opener (an off-season always exceeds the cap, in every season). Play-in games are absent from every archive and the metadata, so rest is overstated after a play-in game. | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `def_rest_days` | numeric | Days since the defense team's previous game (as off_rest_days), capped at 7; 7 for a season opener. | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `off_season_opener` | numeric | 1 if the offense team has no earlier metadata game in the same season. | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `def_season_opener` | numeric | 1 if the defense team has no earlier metadata game in the same season. | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `off_b2b` | numeric | 1 if off_rest_days == 1 (back-to-back). | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `def_b2b` | numeric | 1 if def_rest_days == 1. | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `playoff` | numeric | 1 for playoff games (plan_stage5: game_type == playoffs; equals metadata postseason). | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `playoff_game_number` | numeric | Game number within the playoff series: order of the game among the same two teams' games in that postseason by (played date, game_id). | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | NaN in the regular season |
| `era_2021` | numeric | 1 if season >= 2021-22 (non-basketball-move emphasis). | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `era_2022` | numeric | 1 if season >= 2022-23 (transition take-foul rule). | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `era_2024b` | numeric | 1 if the played date is on/after 2024-02-01 (2023-24 foul/free-throw drop). Source: Decided from published reports before any data was examined (2026-12-11). Seth Partnow (Dunc'd On Prime), reported by NBC Sports/ProBasketballTalk on 2024-03-14 ('Scoring, free throw rates are down after the All-Star break; did the NBA tweak its rules?'), measured 5.2 fewer free-throw attempts per game after Feb. 1, 2024 than before; NBC Sports, 2024-03-15 ('NBA tells teams in memo it did not tell referees to reduce scoring') dates the scoring drop 'since Feb. 1'. The NBA denied any directive, so there is no official date; the documented measurement start 2024-02-01 is used. The fallback named in the task, the first game day after the 2024 All-Star break (2024-02-22), is a natural sensitivity alternative. | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |

#### `team_identity`: not in the main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `offense_team_id` | categorical | Offense team id; logistic baseline / Stage 5 reference only, never in trees. | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |
| `defense_team_id` | categorical | Defense team id; logistic baseline / Stage 5 reference only, never in trees. | Pre-game: outcome-free metadata (played dates, home/away, postseason, season label). | never missing |

#### `history_lags`: not in the main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `recent_foul` | numeric | Stage 5 rule on lag_1/lag_2: 1 if either is 1, 0 if both are observed and 0, else missing. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `lag_1` | numeric | 1 if the 1-th previous possession of this game had a counted foul; missing if none. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `lag_2` | numeric | 1 if the 2-th previous possession of this game had a counted foul; missing if none. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `lag_3` | numeric | 1 if the 3-th previous possession of this game had a counted foul; missing if none. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `lag_4` | numeric | 1 if the 4-th previous possession of this game had a counted foul; missing if none. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `lag_5` | numeric | 1 if the 5-th previous possession of this game had a counted foul; missing if none. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `lag_6` | numeric | 1 if the 6-th previous possession of this game had a counted foul; missing if none. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `lag_7` | numeric | 1 if the 7-th previous possession of this game had a counted foul; missing if none. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `lag_8` | numeric | 1 if the 8-th previous possession of this game had a counted foul; missing if none. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `lag_9` | numeric | 1 if the 9-th previous possession of this game had a counted foul; missing if none. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |
| `lag_10` | numeric | 1 if the 10-th previous possession of this game had a counted foul; missing if none. | Possession start: state snapshotted by foul_state immediately before the start event (excluded). | NaN where foul_state records the value as unknown (see definition) |

#### `crew_pbp_sensitivity`: not in the main tree model

| Column | Type | Definition | Availability | Missing rule |
|---|---|---|---|---|
| `crew_rate_mean_pbp` | numeric | SENSITIVITY ONLY. crew_rate_mean with play-by-play crews everywhere (history and current game): exactly 3 distinct non-replay officialIds, else unknown. | Sensitivity only (analysis J(iv)): the play-by-play officialId set in every game, current game and history, including games with a pre-game assignment (where the main crew uses the assignment). The set is observed from the whole game's recorded calls, so whether it has exactly 3 officials depends on the calls: its coverage is reported for 2020-21 and 2021-22 only. foul_guard refuses these columns unless the caller opts into the sensitivity analysis. | NaN when the play-by-play crew is not exactly 3 (an in-game fact) |
| `crew_rate_max_pbp` | numeric | SENSITIVITY ONLY. crew_rate_max with play-by-play crews everywhere. | Sensitivity only (analysis J(iv)): the play-by-play officialId set in every game, current game and history, including games with a pre-game assignment (where the main crew uses the assignment). The set is observed from the whole game's recorded calls, so whether it has exactly 3 officials depends on the calls: its coverage is reported for 2020-21 and 2021-22 only. foul_guard refuses these columns unless the caller opts into the sensitivity analysis. | NaN when not exactly 3 |
| `crew_rate_min_pbp` | numeric | SENSITIVITY ONLY. crew_rate_min with play-by-play crews everywhere. | Sensitivity only (analysis J(iv)): the play-by-play officialId set in every game, current game and history, including games with a pre-game assignment (where the main crew uses the assignment). The set is observed from the whole game's recorded calls, so whether it has exactly 3 officials depends on the calls: its coverage is reported for 2020-21 and 2021-22 only. foul_guard refuses these columns unless the caller opts into the sensitivity analysis. | NaN when not exactly 3 |
| `crew_defense_bias_pbp` | numeric | SENSITIVITY ONLY. crew_defense_bias with play-by-play crews everywhere. | Sensitivity only (analysis J(iv)): the play-by-play officialId set in every game, current game and history, including games with a pre-game assignment (where the main crew uses the assignment). The set is observed from the whole game's recorded calls, so whether it has exactly 3 officials depends on the calls: its coverage is reported for 2020-21 and 2021-22 only. foul_guard refuses these columns unless the caller opts into the sensitivity analysis. | NaN when not exactly 3 |

<!-- data-dictionary:end -->
