# Foul-predictor study data contract (Stage 1)

Study `foul-predictor-v1`, Stage 1 ("data") of `docs/FOUL_PREDICTOR_PLAN.html`. This file defines the game
metadata, crews, completeness checks and cohort that later stages read, and how to rebuild them.

**State (2026-12-11): implemented and automated-verified for 2020-21 to 2025-26.** The cohort is built with
`canonical_candidate_v8`, which is the audited `canonical_candidate_v7` plus a documented normalization of the
2025-26 `heave` label (see Cohort and exclusions). For 2020-21 to 2024-25 it is byte-identical to the v7 cohort.
One part is not finished:
- **The ESPN cross-check is `unverified`.** 25 games from the 2025-26 playoffs are not available at the approved
  commit.

No film or manual audit is part of this project. Stage 1 covers data only; no model has used these files.

**Outcome lock, phase 1.** No target, foul count, event count, score or WMI is printed, summarized or committed
for 2022-23 to 2025-26. For those seasons the committed Stage 1 artifacts hold only:
- game, possession and exclusion counts;
- agreement rates;
- ids, dates, teams, crews and statuses as metadata.

The label census counts games that contain a label, never events.

**Forbidden files.** These are never opened:
- `wmi_*.csv`, `site-data/` and `research/hypotheses_2026_09_12/cdnnba_*_games.csv` (legacy outcomes);
- the L2M `box.csv`, which is never used for crews;
- the L2M `attendance.csv`, until the crowd-subset stage lifts that rule explicitly.

Every `foul_*` command runs `foul_guard.install()` first. Every process pool installs the guard in its workers
(`initializer=foul_guard.install`), and every task runs through `foul_guard.call_guarded`. On macOS, workers are
started with `spawn` and do not inherit the parent's guard. A refusal inside a worker fails the run, even if the
task swallowed it. The guard tests check all of this:
- `tests/v2/test_foul_study_guards.py` checks string literals statically, and checks that every process pool
  installs the guard;
- it runs `foul_metadata` and `foul_cohort` end to end on a fixture root seeded with decoy files, and
  `foul_stage1` through its label-census workers and up to its fail-closed input check;
- it checks that a decoy reached inside a worker is refused and reported to the parent.

## Sources

| Source | Identity | Use |
|---|---|---|
| 12 play-by-play archives, `shufinskiy/nba_data` | registry `foul_archives.ARCHIVES`: `cdnnba_2020..2024` and `cdnnba_po_2024` (commit `e829d46`, `research/hypotheses_2026_09_12/source_manifest.json`); `cdnnba_2025`, `cdnnba_po_2020..2023` and `cdnnba_po_2025` (commit `46488f0f8e1cab58fc1256511ea808166a443a15`, `research/foul_sources_2026_12_11/source_manifest.json`, sizes equal to `APPROVED_DOWNLOADS`) | events, dates, home/away, play-by-play officials |
| `assignments.csv` (official NBA referee assignments, `atlhawksfanatic/L2M@330ab64`) | sha256 `1c09dbb3…7c72`, legacy manifest | pre-game crews; second game list for 2020-21 to 2024-25 |
| ESPN team schedules, legacy cohorts (2020-21 to 2024-25 regular seasons, 2024-25 playoffs) | snapshot of 2026-11-02 (`output/v2/independent-schedule-2026-11-02/`, manifest sha256 `7911aff9…9086`, the one bound in `plan-stage5-v1`); committed as `espn_legacy_manifest.json` | independent schedule cross-check |
| ESPN team schedules, new cohorts (2025-26 regular season and playoffs; 2020-21 to 2023-24 playoffs) | snapshot of 2026-12-11 (`output/foul-study/stage1/espn_raw/`, manifest sha256 `8e1cf4b1…50c1`); committed as `espn_manifest.json` | independent schedule cross-check |

The archive bytes stay in gitignored `cache/` directories. Every reader verifies the size and sha256 of the
bytes it parses (`reconcile.verified_snapshot`).

**ESPN download deviation (2026-12-11).** The approved ESPN requests were `/teams` plus 30 team schedules for each
of season 2026 types 2 and 3 and seasons 2021-2024 type 3: 181 requests. The 2026-12-11 snapshot holds 361.
- The extra 180 are the six legacy cohorts: seasons 2021-2025 type 2 and season 2025 type 3. They were fetched
  again because `schedule.acquire` then defaulted to all 12 cohorts.
- They cannot be un-fetched. They stay in gitignored `output/`, and nothing reads them: the comparison takes
  the legacy cohorts from the 2026-11-02 snapshot.
- `acquire` now accepts only `schedule.STUDY_NEW_COHORTS`, so a rerun cannot repeat this.

## Game metadata (`research/foul_sources_2026_12_11/game_metadata.csv`)

Built by `whistle_research.foul_metadata` (`foul-metadata-v2`) directly from the archives and `assignments.csv`.
One row per archive game, 7,712 rows. Columns, exactly:

| Column | Meaning |
|---|---|
| `game_id` | 10-digit NBA game id |
| `season`, `game_type`, `postseason` | from the archive registry (never inferred from the id); `postseason` = 1 for playoffs |
| `date` | America/New_York date of the period-1 start marker (the played date) |
| `home_team_id`, `away_team_id`, `home_tricode`, `away_tricode` | home/away rule below |
| `crew` | the 3-person crew: official ids, ascending, joined by `\|`; empty when unknown |
| `crew_known`, `crew_source` | 1/0; `assignments`, `pbp` or `unknown` |
| `crew_assignments` | `assignments.csv` official1-3, when a row matched |
| `archive`, `archive_sha256` | source archive and its verified hash |

There are no score, foul, event-count or WMI columns. A forbidden-column guard runs on every write and read.

**Never model features** (`foul_guard.FORBIDDEN_PREDICTORS`, enforced by `assert_no_forbidden_predictors` in the
Stage 2 leakage guard):
- `crew_pbp`, `n_pbp_officials` and any play-by-play crew. Play-by-play `officialId` appears only on events an
  official called: fouls, turnovers, violations, ejections and replays. These are whole-game, call-derived
  quantities, so they are not in `game_metadata.csv`. They are kept only in the gitignored build diagnostics
  `pbp_officials_diagnostics.csv`.
- `crew_known` and `crew_source`. They may only mark the crew feature as missing.
- `outcome` and `foul_drawn_ids`.

### Date rule

The date is the America/New_York date of the game's period-1 start marker. The rule fails closed: the date is
unknown if there is no marker, if markers fall on different dates, or if the median `timeActual` of the game's
period-1 events falls on another date.

The earliest `timeActual` is not used, because some games carry mis-stamped events:
- `0022100042`: an event stamped 17.8 hours before the tip;
- `0022100404`: 16.9 hours before;
- `0022200745`: 13.0 hours before.

In all three games the stray stamp happens to fall on the tip's ET date, so the old earliest-timestamp rule gave
the same date. All 7,712 games are dated by the rule, and none is unknown. No game's date differs from the old
rule's.

22 games span more than six hours. 19 of them because of late edits after the game, 3 because of the early stamps
above.

### Home/away rule

The archive has no home/visitor column. The team whose own scoring events move the `scoreHome` column (with
`scoreAway` unchanged) is home. It must be unanimous with two distinct teams. Only the identity of the column that
changes is used; no score value is kept.
- All 7,712 games resolved.
- All 6,404 games with an assignments row agree with its home/away ids.
- All 7,712 agree with ESPN.

### Crew rule

The plan's crew feature is the mean prior foul rate of the 3 officials, so the crew has exactly three officials.
1. Use `official1-3_code` from the `assignments.csv` row whose `game_date` equals the played date, if it lists at
   least 3 officials.
   - `official4` is the playoff alternate. It is filled only in playoff rows.
   - The alternate appears in the play-by-play in 18 of 6,396 games.
2. Only if `assignments.csv` has no row for the game, use the distinct play-by-play `officialId` values.
   - `instantreplay` events are ignored, because a replay review is not a call on the floor. In `0042000101`
     the alternate's only event was a replay review.
   - Exactly three ids give the crew.
   - Four ids mean the alternate entered mid-game, so the starting three cannot be told apart. The crew is then
     `unknown`.
3. Otherwise the crew is `unknown`, never partial. Ambiguous or date-mismatched assignment rows also give
   `unknown`. None occurred.

One id alias is applied: `26672` → `1630886`. `assignments.csv` itself lists the same official under `26672`
until 2023-12-20 and under `1630886` from 2023-12-23, and the play-by-play uses `1630886` throughout.

## Completeness

Games per cohort. Archive = games in the archive; ESPN = completed ESPN games; included/excluded/failed come
from the whole-game quality filter.

| season | type | archive | metadata | ESPN | assignments | included | excluded | failed | possessions (all) | possessions (included) |
|---|---|---|---|---|---|---|---|---|---|---|
| 2020-21 | playoffs | 85 | 85 | 85 | 85 | 48 | 35 | 2 | 16,032 | 9,299 |
| 2020-21 | regular season | 1080 | 1080 | 1080 | 1080 | 703 | 362 | 15 | 212,533 | 140,142 |
| 2021-22 | playoffs | 87 | 87 | 87 | 88 | 40 | 45 | 2 | 16,216 | 7,591 |
| 2021-22 | regular season | 1230 | 1230 | 1230 | 1230 | 740 | 467 | 23 | 238,382 | 145,799 |
| 2022-23 | playoffs | 84 | 84 | 84 | 84 | 49 | 35 | 0 | 16,256 | 9,508 |
| 2022-23 | regular season | 1230 | 1230 | 1230 | 1230 | 727 | 501 | 2 | 245,378 | 144,842 |
| 2023-24 | playoffs | 82 | 82 | 82 | 82 | 46 | 36 | 0 | 15,294 | 8,526 |
| 2023-24 | regular season | 1230 | 1230 | 1230 | 1230 | 821 | 403 | 6 | 242,588 | 162,257 |
| 2024-25 | playoffs | 84 | 84 | 84 | 66 | 39 | 45 | 0 | 16,192 | 7,522 |
| 2024-25 | regular season | 1230 | 1230 | 1230 | 1230 | 799 | 429 | 2 | 244,463 | 158,810 |
| 2025-26 | playoffs | 60 | 60 | 85 | 0 | 31 | 29 | 0 | 11,521 | 5,940 |
| 2025-26 | regular season | 1230 | 1230 | 1230 | 0 | 715 | 513 | 2 | 246,306 | 143,182 |
| **total** | | **7,712** | **7,712** | **7,737** | **6,405** | **4,758** | **2,900** | **54** | **1,521,161** | **943,418** |

- **ESPN.** Both snapshots verify with no errors. 7,712 of 7,737 completed ESPN games match a metadata game
  exactly on season, type, America/New_York date and home/away. There are 0 date and 0 home/away disagreements,
  and no metadata game is absent from ESPN. The comparison is `unverified` only because 25 games are missing. The
  report builder fails closed on anything else (`foul_stage1.check_inputs`).
- **The 25 missing games are all 2025-26 playoffs.** `cdnnba_po_2025` holds the 60 games dated 2026-04-18 to
  2026-05-09. ESPN lists 85, from 2026-04-18 to 2026-06-13.
  - Every ESPN game on or before 2026-05-09 is present; every later game is absent.
  - The archive's last `timeActual` is 2026-05-10T02:59Z and its last edit 2026-05-10T03:06Z, so the file at the
    pinned commit was cut during the second round.
  - The missing games are 4 unfinished second-round series (CLE–DET, LAL–OKC, MIN–SAS, NYK–PHI; 9 games), both
    conference finals (OKC–SAS 7, CLE–NYK 4) and the Finals (NYK–SAS, 5). They are listed per game in
    `completeness_report.json`.
  - They are unavailable at the approved commit, not dropped. The 2025-26 playoff test cohort is therefore
    truncated. `cdnnba_po_2024` (84 games) is complete.
- **assignments.csv.**
  - 2020-21 to 2023-24 (both game types) and the 2024-25 regular season list exactly the metadata games, with one
    exception. `0042100166` (DEN vs GSW, 2022-04-29) appears only in `assignments.csv`: it was an if-necessary
    game 6, and ESPN shows that series ended in 5 games.
  - The file stops on 2025-05-18. It lacks the 18 conference-final and Finals games of 2024-25 (`0042400301-306`,
    `0042400311-315`, `0042400401-407`) and all of 2025-26.
- **Cup championships** (2023-12-09 IND@LAL, 2024-12-17 MIL@OKC, 2025-12-16 SAS@NYK) are excluded by ESPN
  disposition. No archive holds their game ids: the metadata builder found 0 non-regular ids, and no metadata row
  matches them. No play-in game appears in any archive or ESPN cohort.
- **Postponements.** ESPN keeps each of the 55 postponed games as a separate non-completed event on its scheduled
  date. The game actually played is a different, completed event dated on its real date. All 55 are linked to the
  game played:
  - 30 by an `assignments.csv` row with the same game id on the scheduled date;
  - 15 by ESPN's makeup-date note, which agrees in all 15 cases;
  - 9 by the only later same-matchup game whose id lies within ±15 of the id range of games played on the
    scheduled date;
  - 1 by elimination.

  NBA ids follow the original schedule. 41 of the 55 linked ids lie strictly inside the scheduled date's id range,
  and all 55 lie within ±15 of it (`ID_SEQUENCE_SLACK`). Ranges can be wide, because makeup games share dates:
  2021-02-17 spans `22000436`–`22000564`.
- **Legacy dates.** All 6,084 `plan-stage5-v1` schedule games are in the metadata, and their corrected dates equal
  the metadata dates for every game. 30 historical (uncorrected) dates differ: 24 in 2020-21, 1 in 2022-23
  (`0022200769`) and 5 in 2024-25 (`0022400524`, `0022400532`, `0022400537`, `0022400538`, `0022400617`). All 30
  are linked postponed games, and Stage 5 already used the corrected dates.

## Crews

Play-by-play officials (replay reviews ignored) vs `assignments.csv` official1-3, by exact set equality, on every
game with both:

| cohort | compared | exact | rate | pbp < 3 officials | pbp > 3 (alternate in) |
|---|---|---|---|---|---|
| 2020-21 regular / playoffs | 1080 / 85 | 1070 / 84 | 0.991 / 0.988 | 10 / 0 | 0 / 1 |
| 2021-22 regular / playoffs | 1225 / 87 | 1221 / 83 | 0.997 / 0.954 | 3 / 0 | 0 / 3 |
| 2022-23 regular / playoffs | 1227 / 84 | 1221 / 81 | 0.995 / 0.964 | 0 / 0 | 0 / 3 |
| 2023-24 regular / playoffs | 1230 / 82 | 1228 / 78 | 0.998 / 0.951 | 1 / 0 | 0 / 4 |
| 2024-25 regular / playoffs | 1230 / 66 | 1226 / 60 | 0.997 / 0.909 | 1 / 0 | 0 / 6 |
| **overall** | **6,396** | **6,352** | **0.9931** | **15** | **17** |

- With at least 3 play-by-play officials, exact agreement is 0.9955 (6,352 / 6,381). Most playoff disagreements
  are the alternate stepping in.
- **Crew sources.**
  - From `assignments.csv`: every game of 2020-21 to 2024-25 except the 8 unknown crews below and the 18 late
    2024-25 playoff games.
  - From the play-by-play: 16 of those 18 games, 55 of the 60 2025-26 playoff games and all 1,230 2025-26
    regular-season games.
- **Unknown crews: 15 games.**
  - 8 list only two officials in `assignments.csv`:
    - 2021-22: `0022100456`, `0022100462`, `0022100498`, `0022100522`, `0022100574`;
    - 2022-23: `0022200357`, `0022200504`, `0022200815`.
  - 7 have four play-by-play officials and no assignments row:
    - 2024-25 playoffs: `0042400305`, `0042400401`;
    - 2025-26 playoffs: `0042500122`, `0042500155`, `0042500165`, `0042500173`, `0042500176`.
- **The crew is measured differently in training and test seasons.**
  - 2020-21 to 2024-25 use the pre-game assignment. An assigned official who never made a call stays in the crew,
    and an alternate who worked is not added.
  - All of 2025-26 and 18 late 2024-25 playoff games use the three officials who made a recorded call. An assigned
    official with no call would make the crew unknown.
  - The two methods agree on 99.6% of regular-season games but only 91–99% of playoff games.
  - Crew-feature results on the test seasons therefore mix in this measurement change. The owner's crew rule
    (assignment where it has a row, else the play-by-play set) is the v1 definition; the refit with play-by-play
    crews everywhere is the declared sensitivity (spec analysis J, `docs/DECISIONS.md` Stage 3 entry).
- **Play-by-play ids never listed in `assignments.csv`.**
  - 2022-23: `29012`, `29031`, `29032`. 2023-24: `1630929`. 2024-25: `11629177`, `196295108`. 2025-26: `623127`,
    `1629176`, `1630887`, `1641518`, `11629177`.
  - In 2025-26 they fill nine slots of primary crews: `1630887` (3 games), `1641518` (3), `11629177` (1),
    `1629176` (1) and `623127` (1).
  - Some games have cross-source evidence: the play-by-play swaps exactly one assigned official for one of these
    ids and keeps the other two. These swaps are listed in `crew_agreement.json` (`pbp_id_swap_evidence`):

    | game | assignments id | play-by-play id |
    |---|---|---|
    | `0022200030`, `0022200293` | `1629175` | `29012` |
    | `0022200078` | `1630886` | `29031` |
    | `0022200343`, `0022200398` | `1630886` | `29032` |
    | `0022300337` | `1630886` | `1630929` |
    | `0022400087` | `1629171` | `196295108` |
    | `0022400280` | `1629177` | `11629177` |

  - `11629177` is the strongest case. It reads as `1629177` with an extra leading `1`, and it swaps one-for-one
    with `1629177` in `0022400280`. `1629177` also works 36 other 2025-26 games, but not on the date of the one
    game where `11629177` appears. The other swaps could be malformed ids or substitutes.
  - No alias beyond `26672` is applied until the owner decides. An unaliased id has no prior history, so its slot
    contributes no prior rate.

## Cohort and exclusions

Built by `whistle_research.foul_cohort` (`foul-cohort-v2`).
- **Pipeline.** The parser named by `--parser` (default `canonical_candidate_v8`, recorded in the receipt) runs
  through the same primitives as Stage 5, then `whole_game_quality_filter_v1`: one incomplete or flagged
  possession excludes the whole game. Team-foul states must agree with the parser's defense counts; all 4,758
  included games were checked and 0 were withheld.
- **Consistency failures.** Stage 5 aborts on a reconciliation or team-foul accounting mismatch. Such a game is
  withheld here, and the run is marked failed (`ok=false`, exit 1). The report then refuses to build. None
  occurred.
- **Ledger.** `cohort_ledger.csv` has one row per metadata game: status, reasons, possessions reconstructed and
  blocking parser issue codes. `exclusion_table.csv` gives games per reason, season and type.
- **Primary reasons:** `critical_unresolved` 2,897; `reconstruction_error` 54 (all "clock/period regression");
  `game_incomplete` 3.
- **Stage 5 equivalence.** For 2020-21 to 2024-25 the rebuilt cohort is identical to `plan-stage5-v1` in every
  season and type it covered:
  - the same game sets: 703, 740, 727, 821 and 799 regular-season games, and 39 2024-25 playoff games;
  - the same possession counts and possession numbers per game;
  - the same row dates.

  The legacy metadata had dropped no game, and Stage 5 already used corrected dates, so nothing differs. The
  `foul-metadata-v2` rebuild changed only crews, not dates, so the cohort files are byte-identical to the
  `foul-metadata-v1` run.

### Parser `canonical_candidate_v8` (the `heave` label)

`whistle_research.foul_parser` defines `canonical_candidate_v8`. It rewrites the 2025-26 `heave` label into the
representation v7 already supports, then runs the unmodified v7 `possessions.reconstruct`. `possessions.py` is
hash-bound and not edited. Every v8 entry point (`foul_parser.reconstruct`, `foul_parser.reconstruct_game` and
the cohort CLI) refuses to run unless `possessions.py` has the pinned sha256 `9ee7d5e8…d991f`. `foul_stage1`
refuses a cohort whose recorded parser and module hashes differ from the registry or from the files on disk
(`check_cohort_parser`).

**What a heave is.** From 2025-26 the NBA records an unsuccessful end-of-period heave as a missed field-goal attempt
of the team, not the player: the last three seconds of a period, from beyond about 36 feet, play started in the
backcourt. Facts from the archives (structural fields only; `cdnnba_2025` and `cdnnba_po_2025`):
- `heave` is the only new label. It is the only action type, subType, descriptor or qualifier value present in
  2025-26 and absent from all of 2020-21 to 2024-25, and no column is new. Games containing it: 779 regular season,
  28 playoffs.
- Every heave has a blank subType, descriptor and shotResult, `personId = "0"` (no player; the archive reader
  keeps it as the string `"0"`, not a blank), `isFieldGoal = 0`, no x/y, the team as both `teamId` and
  `possession`, and a clock of at most 3 s. `shotDistance` is 24 ft or more (about 95% at 40 ft
  or more). About 5% fall in the fourth period or overtime, beyond the rule as reported; their structure is the
  same.
- No heave changes the score: on every heave, `scoreHome`/`scoreAway` equal the preceding scored action. A heave
  that goes in stays an ordinary `3pt` make.
- The next action is an offensive rebound (96%; almost all team rebounds), a block (3%; description
  "Heave - blocked") or a defensive rebound (1%). Every following rebound links back through `shotActionNumber`.
- In 2024-25 the same plays (3pt attempts of 36 ft or more with at most 3 s left) are all `3pt / Jump Shot`, with
  a person and `isFieldGoal = 1`, and they are followed the same way (offensive rebound 97%, block 2%, defensive
  rebound under 1%). In 2025-26 about 97% of such misses are a `heave` instead. The few that remain `3pt`
  presumably fall outside the rule (for example, play not started in the backcourt); v8 does not touch them.

**The normalization** (`foul_parser.NORMALIZATION`, recorded in the cohort receipt):

| field | heave value | v8 value |
|---|---|---|
| `actionType` | `heave` | `3pt` |
| `subType` | blank | `Jump Shot` (the only 3pt subType in 2024-25 and 2025-26) |
| `shotResult` | blank or `Missed` | `Missed` |

- Every other field is kept: clock, period, team, possession, `personId` (`"0"`), qualifiers, descriptor,
  `isFieldGoal`, scores, action and order numbers. v7 does not read the subType, person or `isFieldGoal` of a shot.
- A heave is rewritten only if it has a team and its scores are present and unchanged from the preceding scored
  action. Otherwise it is left as is and stays a blocking `unsupported_label:heave/`; it is never guessed. Every
  heave in all 807 heave games (779 regular season, 28 playoffs) met the requirements (`heave_not_normalized`:
  0). 806 of those games are reconstructed; `0022501031` then fails on a v7 clock regression (below).
- **Accounting.** The normalization is a pure step (`foul_parser.prepare`). The cohort records it for every game
  before and independent of reconstruction, so the receipt's `normalization_games` (779 and 28 games) includes
  a heave game v7 then fails. The receipt and the completeness report also list the game ids
  (`normalization_game_ids`) and count the included games among them (442 regular season, 16 playoffs).
- **Label census.** The census runs the same normalization per game. A label on an action the parser rewrote
  counts under "rewritten by the parser"; a label v7 still sees, including a heave the parser refused, counts
  as unsupported, as in the cohort ledger. `foul_stage1` refuses to build when the census and the cohort count
  different normalized or refused games for an archive (`check_normalization_agreement`).
- The source rows are not mutated. Each rewritten heave adds a non-blocking `heave_normalized` issue; actions
  without a heave reach v7 as the same objects, so v8 equals v7 on them (`tests/v2/test_foul_parser.py`).

**Equivalence with v7 on earlier seasons.** The first v8 run (`output/foul-study/stage1/cohort_v8/`) was compared
with the v7 run (`cohort_v2/`) per cohort (`output/foul-study/stage1/cohort_v8_equivalence/`). For every 2020-21 to
2024-25 cohort, regular season and playoffs, these are byte-identical: the full per-archive rows file, the selected
rows, the team-foul states, the ledger rows, the exclusion-table rows and the receipt counts. Only the receipt's
parser fields and module hashes differ.

**Current run (`cohort_v8_r2/`).** The review fixes changed `foul_parser.py` (the pin check in every entry point,
the `prepare` step, the docstring) and `foul_cohort.py` (normalization recorded before reconstruction, game ids in
the receipt), not the reconstruction. The cohort was re-run into `output/foul-study/stage1/cohort_v8_r2/` and
compared with `cohort_v8/` (`output/foul-study/stage1/cohort_v8_r2_equivalence/equivalence.json`): all 15 data
files (12 per-archive rows files, selected rows, team-foul states, ledger, exclusion table) are byte-identical, and
so are the receipt counts, per-archive hashes and team-foul agreement. The receipt differs only in the
`foul_parser` and `foul_cohort` hashes, the added `normalization_game_ids`, and the 2025-26 regular-season
`heave_normalized` count (778 → 779, the failed `0022501031`).

**2025-26 under v8.**
- Regular season: 715 of 1,230 games included (v7: 273), 513 excluded, 2 failed; 143,182 of 246,306 possessions
  selected.
- Playoffs: 31 of 60 included (v7: 15), 29 excluded, 0 failed; 5,940 of 11,521 possessions selected.
- The 458 newly included games (442 regular season, 16 playoffs) are exactly the games whose only v7 blocking
  issue was the heave. No game was dropped. In every 2025-26 game the possession count is unchanged and the v8
  blocking codes equal the v7 codes minus the heave. The 450 regular-season and 32 playoff reconstructed games
  without a heave have byte-identical rows under both parsers.
- Remaining blocking codes in excluded regular-season games (games): `retained_ball_requires_audit` 289,
  `special_descriptor_requires_audit` 107, `unexplained_control_transfer` 80, `foul_defense_unresolved` 68,
  `jump_loss_timing_requires_audit` 52, `violation_requires_audit` 45, `double_foul_requires_audit` 28,
  `offensive_foul_owner_conflict` 4, `unknown_ownership` 4, `partial_start` 1. Playoffs: 15, 8, 6, 7, 5, 1, 2, 2,
  0, 0 respectively. These are the same v7 rules that exclude 33–41% of earlier regular seasons.
- The two failed games are v7 clock regressions. In `0022501031` the period-2 end marker is stamped 0.3 s after a
  heave and its rebound at 0.0 s; this is the general clock-regression class (54 games over all seasons), not a
  heave problem, so 778 of the 779 regular-season heave games are reconstructed.

## Known limits

- **2025-26 playoffs.** 25 games are unavailable at the approved commit, so the playoff test cohort covers rounds
  1–2 only.
- **2025-26 inclusion.** With the heave normalized, 2025-26 includes 58% of regular-season games (715 of 1,230),
  against 59–67% in 2020-21 to 2024-25.
- **Crews in the test seasons.**
  - They come from the officials who made a recorded call, not from the pre-game assignment (see Crews).
  - Seven playoff crews are unknown because a fourth official appears.
  - Nine 2025-26 crew slots use ids never seen in `assignments.csv`.
- **Recorded calls only.** These are recorded calls from final play-by-play. The cohort is a data-quality
  selection, not a random sample of possessions.

## Reproduce

From the repository root, with the archives in their cache directories (`research/foul_sources_2026_12_11/README.md`):

```sh
# only if the 2026-12-11 snapshot is absent; acquire fetches the approved new cohorts only
.venv/bin/python -m whistle_research.schedule --raw output/foul-study/stage1/espn_raw --acquire
.venv/bin/python -m whistle_research.foul_metadata --output output/foul-study/stage1/metadata_v2 --workers 12
mkdir output/foul-study/stage1/espn_comparison_v2
.venv/bin/python -m whistle_research.schedule --raw output/foul-study/stage1/espn_raw \
  --legacy-raw output/v2/independent-schedule-2026-11-02 \
  --study-metadata output/foul-study/stage1/metadata_v2/games.csv \
  --report output/foul-study/stage1/espn_comparison_v2/report.json
.venv/bin/python -m whistle_research.foul_cohort --metadata output/foul-study/stage1/metadata_v2/games.csv \
  --output output/foul-study/stage1/cohort_v8_r2 --workers 12 --parser canonical_candidate_v8
.venv/bin/python -m whistle_research.foul_stage1 --output output/foul-study/stage1/report_v3_r2 \
  --publish research/foul_sources_2026_12_11
```

- **Exit status.** The ESPN comparison exits 1 while the 25 games are missing (status `unverified`). The other
  commands exit 0.
- **Refusals.**
  - Every command refuses an existing output directory, and `--publish` refuses to overwrite an artifact.
  - `--study-metadata` refuses to run without `--legacy-raw`.
  - `foul_stage1` re-derives the ESPN comparison from both raw snapshots and refuses a saved report that differs.
    It also refuses a cohort run that was not built from the same `games.csv`, or that is not ok.
  - `foul_stage1` refuses a cohort receipt whose parser block differs from `foul_parser.PARSERS`, or whose
    recorded module hashes (`foul_cohort.MODULES`, parser and wrapped v7 included) differ from the files on
    disk: a cohort built by other code must be re-run. It also refuses a label census and a cohort that count
    different normalized or refused heave games.
  - `foul_stage1` refuses any ESPN error, disagreement or missing game outside the truncated `cdnnba_po_2025`.
- **Runtime.** About 8 s (metadata), 32 s (cohort) and 14 s (report) on 12 workers.

Committed artifacts in `research/foul_sources_2026_12_11/`:
- `game_metadata.csv`, `crew_agreement.json`;
- `completeness_report.json` and `.md`;
- `cohort_ledger.csv`, `exclusion_table.csv`;
- `espn_manifest.json`, `espn_teams_manifest.json`, `espn_legacy_manifest.json`, `espn_legacy_teams_manifest.json`;
- `stage1_receipt.json`: input, output and module sha256s, commands, environment;
- `source_manifest.json` for the archives.

The selected rows and team-foul states (`rows.selected.jsonl`, `team_foul_states.jsonl`) carry outcomes. They stay
in gitignored `output/foul-study/stage1/cohort_v8_r2/`, bound by sha256 in the receipt. Superseded published
artifacts are kept in gitignored `output/foul-study/stage1/`: `superseded_published_v1/` (metadata v1),
`superseded_published_v2/` (the `canonical_candidate_v7` cohort, built from `cohort_v2/`) and
`superseded_published_v3/` (the first v8 publication from `cohort_v8/` and `report_v3/`, before the review
fixes; its 2025-26 regular-season heave count was 778).
