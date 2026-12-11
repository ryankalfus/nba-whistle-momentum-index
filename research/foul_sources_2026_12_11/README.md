# Foul-predictor study sources (2026-12-11)

Inputs added for `foul-predictor-v1` (see `docs/FOUL_PREDICTOR_PLAN.html`, Stage 1). Bytes live in the
gitignored `cache/`; only hashes are committed.

## Play-by-play archives

`source_manifest.json` lists the six owner-approved archives from `shufinskiy/nba_data` at commit
`46488f0f8e1cab58fc1256511ea808166a443a15` (`foul_archives.APPROVED_DOWNLOADS`), each with
`file, url, commit, bytes, sha256`. Every size equals the approved size. Each tar.xz holds exactly one
CSV member, named after the archive (`cdnnba_2025.csv`, `cdnnba_po_2020.csv`, ...).

Fetch (fail on HTTP error), then verify:

```sh
mkdir -p research/foul_sources_2026_12_11/cache
for f in cdnnba_2025 cdnnba_po_2025 cdnnba_po_2020 cdnnba_po_2021 cdnnba_po_2022 cdnnba_po_2023; do
  curl -fsSL -o "research/foul_sources_2026_12_11/cache/$f.tar.xz" \
    "https://raw.githubusercontent.com/shufinskiy/nba_data/46488f0f8e1cab58fc1256511ea808166a443a15/datasets/$f.tar.xz"
done
.venv/bin/python -c "from pathlib import Path; from whistle_research.sources import verify_sources as v; \
d=Path('research/foul_sources_2026_12_11'); print(v(d/'source_manifest.json', d/'cache')['ok'])"
```

The archives from earlier commits stay in `research/hypotheses_2026_09_12/` and are not re-downloaded.

## ESPN schedules

The study reads two preserved ESPN snapshots. Their request manifests are committed here: URL, query, HTTP
status, byte count and SHA256 of each raw body, with no bodies.

| Manifest | Snapshot (gitignored bodies) | Cohorts read |
|---|---|---|
| `espn_legacy_manifest.json`, `espn_legacy_teams_manifest.json` | `output/v2/independent-schedule-2026-11-02/` (2026-11-02, manifest sha256 `7911aff9…9086`, the snapshot bound in `plan-stage5-v1`) | `schedule.LEGACY_COHORTS`: regular seasons 2020-21 to 2024-25, playoffs 2024-25 |
| `espn_manifest.json`, `espn_teams_manifest.json` | `output/foul-study/stage1/espn_raw/` (2026-12-11, manifest sha256 `8e1cf4b1…50c1`) | `schedule.STUDY_NEW_COHORTS`: regular season 2025-26, playoffs 2020-21 to 2023-24 and 2025-26 |

**Download deviation.** The 2026-12-11 snapshot holds 361 responses. Only `/teams` and the 180 new-cohort
requests were approved. The other 180 re-fetched the six legacy cohorts, because `acquire` then defaulted to all 12
cohorts. They are not read. `acquire` now accepts only the approved new cohorts:

```sh
# only if the 2026-12-11 snapshot is absent
.venv/bin/python -m whistle_research.schedule --raw output/foul-study/stage1/espn_raw --acquire
```

Both snapshots verify with no errors:
- 30 team responses per cohort, and every event corroborated by both teams;
- 72 (2020-21) or 82 games per team in each regular season, after the explicit Cup-championship exclusions
  (the 2023-24, 2024-25 and 2025-26 finals);
- 15 playoff series of 4-7 games in every playoff season, checked per season.

The cross-check against the study's outcome-free metadata reads only the columns `game_id, season, game_type,
date, home_team_id, away_team_id`, plus the optional `home_tricode, away_tricode`. It needs both snapshots:

```sh
.venv/bin/python -m whistle_research.schedule --raw output/foul-study/stage1/espn_raw \
  --legacy-raw output/v2/independent-schedule-2026-11-02 \
  --study-metadata <metadata.csv> --report <new report.json> [--schedule <new schedule.json>]
```

The legacy `--metadata` comparison reads `cdnnba_*_games.csv`, which carry outcomes. It is kept unchanged for
`plan-stage5-v1` only and must not be used for this study.

## Stage 1 artifacts (outcome-free)

Written by `python -m whistle_research.foul_stage1 --output output/foul-study/stage1/report_v3_r2 --publish
research/foul_sources_2026_12_11` from the metadata, ESPN comparison and cohort runs. The full contract,
counts and reproduction commands are in `docs/FOUL_DATA.md`.

| File | Content |
|---|---|
| `game_metadata.csv` | one row per archive game (7,712): ids, played date, home/away, 3-person crew, archive hash; no play-by-play (call-derived) officials |
| `crew_agreement.json` | crew rule, play-by-play vs assignments agreement, crew sources, unknown crews, ids never in assignments with one-for-one swap evidence |
| `completeness_report.json` / `.md` | archive vs metadata vs ESPN vs assignments per cohort; every missing or extra game; postponement links; Cup finals; label census (games containing a label, no event counts); cohort counts; Stage 5 comparison |
| `cohort_ledger.csv` | one row per metadata game: status, reasons, possessions reconstructed, blocking parser issue codes |
| `exclusion_table.csv` | games per exclusion reason, season and game type |
| `espn_*manifest.json` | request manifests of the two ESPN snapshots (above) |
| `stage1_receipt.json` | sha256 of every input, output and module; commands; environment |

For 2022-23 to 2025-26 these files hold only game, possession and exclusion counts, agreement rates, and ids,
dates, teams, crews and statuses. Rows and team-foul states carry outcomes. They stay in the gitignored
`output/foul-study/stage1/cohort_v8_r2/` (parser `canonical_candidate_v8`).
