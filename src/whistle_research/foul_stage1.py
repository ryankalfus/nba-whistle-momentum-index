"""Stage 1 completeness, crew and cohort report for `foul-predictor-v1` (outcome-free).

Joins the Stage 1 build outputs into the committed, outcome-free Stage 1 artifacts:

* `foul_metadata` (games.csv, crew_agreement.json, build_receipt.json),
* the ESPN study-metadata comparison written by `schedule --study-metadata` (re-derived
  here from the two preserved raw snapshots, legacy cohorts from the 2026-11-02 snapshot and
  the approved new cohorts from the 2026-12-11 one, and required to be identical),
* `foul_cohort` (cohort_ledger.csv, exclusion_table.csv, receipt.json, rows.selected.jsonl),
* the hash-verified `assignments.csv` (playoff and regular-season game lists, original
  dates of postponed games),
* a raw label census of every declared archive (games containing a label outside the v7 label
  tables, split into labels the cohort's parser rewrote and labels v7 still sees as unsupported,
  including any the parser refused to rewrite; timestamp bounds; no event counts),
* the Stage 5 selected rows (`plan-stage5-v1`), read for game ids, seasons, dates and
  possession numbers only.

Everything written holds ids, dates, teams, crews, statuses, labels, game, possession and
exclusion counts and agreement rates. No target, foul count, event count, score or WMI is read
into a report, and every output is checked for outcome keys, event-level foul labels and
machine-specific paths before it is written. The report also fails closed on its inputs
(`check_inputs`): ESPN snapshot errors, any ESPN disagreement or unexplained missing game, or a
cohort run that is not ok refuse the build instead of being published. A cohort receipt whose
parser block or module hashes differ from the registry or from the bytes on disk is refused too
(`check_cohort_parser`), so a cohort built by other parser code is never published under its name.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from datetime import date
import functools
import hashlib
import importlib.metadata
import io
import json
from pathlib import Path
import platform
import re
import shutil

from whistle_research import (
    foul_archives, foul_cohort, foul_guard, foul_metadata, foul_parser, possessions, reconcile, schedule,
)

# v3 (2026-12-11): cohort built with a named parser (default canonical_candidate_v8); the label census
# runs that parser's normalization per game and separates labels it rewrote (`normalized_label_games`)
# from labels v7 still sees as unsupported, refused rewrites included; the cohort section and the
# receipt carry the parser block (wrapped v7 hash, normalization table) and the heave game ids; the
# cohort receipt's parser and module hashes must equal the registry and the bytes on disk.
VERSION = "foul-stage1-report-v3"
# ESPN request manifests (URL, query, status, byte count, sha256; no bodies): the 2026-12-11 snapshot
# (its 180 legacy-cohort requests were outside the approved list and are not read) and the
# 2026-11-02 snapshot the legacy cohorts are read from.
ESPN_MANIFESTS = {"espn_manifest.json": ("raw", "manifest.json"),
                  "espn_teams_manifest.json": ("raw", "teams_manifest.json"),
                  "espn_legacy_manifest.json": ("legacy", "manifest.json"),
                  "espn_legacy_teams_manifest.json": ("legacy", "teams_manifest.json")}
PUBLISHED = ("game_metadata.csv", "crew_agreement.json", "completeness_report.json",
             "completeness_report.md", "cohort_ledger.csv", "exclusion_table.csv", *ESPN_MANIFESTS,
             "stage1_receipt.json")
# Parser-supported action types besides possessions.ADMIN (mirrors possessions.normalize).
SUPPORTED_KINDS = frozenset({"foul", "freethrow", "2pt", "3pt", "rebound", "turnover", "steal",
                             "jumpball", "violation"})
_V7_KINDS = possessions.ADMIN | SUPPORTED_KINDS
# Keys that would carry an outcome, a foul count or a score into a report.
OUTCOME_KEYS = frozenset({"outcome", "home_score", "away_score", "score", "scorehome", "scoreaway",
                          "score_margin", "score_difference", "foul_drawn_ids", "fouls", "foul_count",
                          "defense_counted_fouls", "previous_foul_1", "previous_foul_2", "wmi",
                          "counted_foul_events", "defense_team_fouls", "offense_team_fouls",
                          "defense_in_penalty", "offense_in_penalty", "shotresult", "pointstotal"})
MODULES = ("foul_archives", "foul_guard", "foul_metadata", "foul_parser", "foul_cohort", "foul_stage1", "schedule",
           "possessions", "features", "reconcile", "team_fouls", "exploratory_cohort", "sources",
           "audit", "release", "modeling")
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep",
                                      "oct", "nov", "dec"), 1)}
STAGE1 = Path("output/foul-study/stage1")
ESPN_RAW = STAGE1 / "espn_raw"  # the 2026-12-11 snapshot; only its STUDY_NEW_COHORTS are read
ESPN_LEGACY_RAW = Path("output/v2/independent-schedule-2026-11-02")  # LEGACY_COHORTS, never re-fetched
METADATA_DIR, COHORT_DIR = STAGE1 / "metadata_v2", STAGE1 / "cohort_v8_r2"
ESPN_REPORT = STAGE1 / "espn_comparison_v2" / "report.json"
COMMANDS = [
    "# only if the new-cohort snapshot is absent; acquire fetches STUDY_NEW_COHORTS only",
    f".venv/bin/python -m whistle_research.schedule --raw {ESPN_RAW.as_posix()} --acquire",
    f".venv/bin/python -m whistle_research.foul_metadata --output {METADATA_DIR.as_posix()} --workers 12",
    f".venv/bin/python -m whistle_research.schedule --raw {ESPN_RAW.as_posix()} --legacy-raw {ESPN_LEGACY_RAW.as_posix()} "
    f"--study-metadata {(METADATA_DIR / 'games.csv').as_posix()} --report {ESPN_REPORT.as_posix()}",
    f".venv/bin/python -m whistle_research.foul_cohort --metadata {(METADATA_DIR / 'games.csv').as_posix()} "
    f"--output {COHORT_DIR.as_posix()} --workers 12 --parser {foul_parser.PARSER_VERSION}",
    f".venv/bin/python -m whistle_research.foul_stage1 --output {(STAGE1 / 'report_v3_r2').as_posix()} "
    "--publish research/foul_sources_2026_12_11",
]
# The only ESPN completed games allowed to be absent from the metadata: the 2025-26 playoff games
# dated after the last game of cdnnba_po_2025 (the archive at the pinned commit was cut in round 2).
ESPN_MISSING_ALLOWED = {("2025-26", "playoffs"): "cdnnba_po_2025.tar.xz"}
# Keys a label-census entry may carry: games containing a label, never event counts.
CENSUS_KEYS = frozenset({"archive", "season", "game_type", "sha256", "games", "parser",
                         "unsupported_label_games", "normalized_label_games", "normalization_games",
                         "first_time_actual_utc", "last_time_actual_utc", "last_edited_utc"})
# The only container whose keys may be raw `foul/<subType>` labels: games (exclusion counts), not events.
FOUL_LABEL_CONTAINERS = frozenset({"unsupported_label_games"})


class Stage1Error(ValueError):
    """Fail-closed refusal: inputs are inconsistent or an output would carry outcomes."""


# ----------------------------------------------------------------------------- helpers

def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def cohort_key(season: str, game_type: str) -> str:
    return f"{season}|{game_type}"


def cohorts() -> list[tuple[str, str]]:
    return sorted({(e["season"], e["game_type"]) for e in foul_archives.ARCHIVES.values()})


def _cohort_archive() -> dict[tuple[str, str], str]:
    return {(e["season"], e["game_type"]): name for name, e in foul_archives.ARCHIVES.items()}


def assert_outcome_free(value, where: str = "report", _container: str | None = None) -> None:
    """Refuse any outcome-bearing key anywhere in a JSON-like value.

    Also refuses event-level counts (keys ending in `_events`) and any raw `foul/<subType>`
    label key outside `FOUL_LABEL_CONTAINERS` (games containing the label are exclusion
    counts; foul events are not).
    """
    if isinstance(value, dict):
        for key, item in value.items():
            low = str(key).lower()
            if low in OUTCOME_KEYS:
                raise Stage1Error(f"{where}: outcome-bearing key {key!r}")
            if low.endswith("_events") and isinstance(item, (dict, int)):
                raise Stage1Error(f"{where}: event-level count {key!r}")
            if low.startswith("foul/") and _container not in FOUL_LABEL_CONTAINERS:
                raise Stage1Error(f"{where}: foul label key {key!r} outside a games-count container")
            assert_outcome_free(item, where, low)
    elif isinstance(value, (list, tuple)):
        for item in value:
            assert_outcome_free(item, where, _container)


def check_label_census(census: list[dict]) -> None:
    """Label census entries carry games-with-label counts only (exclusion counts), never events."""
    for entry in census:
        extra = set(entry) - CENSUS_KEYS
        if extra:
            raise Stage1Error(f"label census {entry.get('archive')}: undeclared keys {sorted(extra)}")
        for key in ("unsupported_label_games", "normalized_label_games", "normalization_games"):
            if not all(isinstance(v, int) for v in entry.get(key, {}).values()):
                raise Stage1Error(f"label census {entry['archive']}: games-with-label counts must be integers")
    assert_outcome_free(census, "label_census")


def assert_portable(text: str, where: str) -> None:
    home = str(Path.home())
    if any(marker in text for marker in (home, "/Users/", "/home/", "/tmp/", "/private/")):
        raise Stage1Error(f"{where}: machine-specific path in output")


def read_csv(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _season_code(season: str, game_type: str) -> str:
    return foul_metadata.GAME_TYPE_DIGIT[game_type] + season[:4]


# ----------------------------------------------------------------------------- label census

def _unsupported_label(record) -> str | None:
    """`actionType/subType` (lowercase) when the label is outside the v7 label tables, else None."""
    kind = str(record.get("actionType") or "").lower()
    sub = str(record.get("subType") or "").lower()
    if kind not in _V7_KINDS or (kind == "foul" and sub not in possessions.FOULS):
        return f"{kind}/{sub}"
    return None


def scan_labels(root: str, name: str, parser: str = foul_parser.DEFAULT_PARSER) -> dict:
    """Games containing a label outside the v7 label tables, and timestamp bounds, of one archive.

    Each game goes through `parser`'s own normalization (`foul_parser.prepare`, the step the cohort
    runs). A source label on an action the parser rewrote counts in `normalized_label_games`; a label
    v7 still sees (no normalization for it, or a refused rewrite) counts in `unsupported_label_games`,
    which is what the cohort ledger blocks on. A game with both counts in both. Only games-with-label
    counts are kept (exclusion counts); events are never counted. `normalization_games` counts games
    by normalization code exactly as the cohort receipt does (`check_normalization_agreement`).
    """
    verified = foul_cohort.verify_archive(name, Path(root))
    games_with, games_normalized, codes = Counter(), Counter(), Counter()
    first = last = last_edit = None
    games = 0
    with reconcile.verified_snapshot(verified["path"], verified["bytes"], verified["sha256"]) as snapshot:
        for _gid, records, _rows, _member in reconcile.archive_games(snapshot):
            games += 1
            seen, issues = foul_parser.prepare(parser, records)
            codes.update({issue.code for issue in issues})
            # `prepare` returns every action it did not rewrite as the very same object.
            games_with.update({label for label in map(_unsupported_label, seen) if label})
            games_normalized.update({label for record, after in zip(records, seen, strict=True)
                                     if after is not record and (label := _unsupported_label(record))})
            for record in records:
                moment = foul_metadata.parse_utc(record.get("timeActual"))
                if moment is not None:
                    first = moment if first is None or moment < first else first
                    last = moment if last is None or moment > last else last
                edited = foul_metadata.parse_utc(record.get("edited"))
                if edited is not None and (last_edit is None or edited > last_edit):
                    last_edit = edited
    spec = foul_archives.ARCHIVES[name]
    return {"archive": name, "season": spec["season"], "game_type": spec["game_type"],
            "sha256": verified["sha256"], "games": games, "parser": parser,
            "unsupported_label_games": dict(sorted(games_with.items())),
            "normalized_label_games": dict(sorted(games_normalized.items())),
            "normalization_games": {code: codes.get(code, 0) for code in foul_cohort.NORMALIZATION_CODES},
            "first_time_actual_utc": first.isoformat() if first else None,
            "last_time_actual_utc": last.isoformat() if last else None,
            "last_edited_utc": last_edit.isoformat() if last_edit else None}


def label_census(root: Path, names: list[str], workers: int, parser: str = foul_parser.DEFAULT_PARSER) -> list[dict]:
    """`scan_labels` for every archive in guarded pool workers; checked before it is returned."""
    foul_parser.parser_spec(parser)
    with ProcessPoolExecutor(max_workers=max(1, min(workers, len(names))),
                             initializer=foul_guard.install) as pool:
        census = list(pool.map(functools.partial(foul_guard.call_guarded, scan_labels),
                               [str(root)] * len(names), names, [parser] * len(names)))
    check_label_census(census)
    return census


# ----------------------------------------------------------------------------- completeness

def assignment_index(assignments: dict[str, list[dict]]) -> dict[str, set[str]]:
    by_code: dict[str, set[str]] = defaultdict(set)
    for gid, rows in assignments.items():
        for row in rows:
            by_code[row["season_code"]].add(gid)
    return by_code


def assignments_completeness(assignments, meta_rows, espn_series) -> dict:
    """Per cohort: metadata game ids vs assignments.csv game ids of the same season code."""
    by_code = assignment_index(assignments)
    teams = schedule.NBA_TEAM_IDS
    out = {}
    for season, game_type in cohorts():
        code = _season_code(season, game_type)
        meta_ids = {r["game_id"] for r in meta_rows if (r["season"], r["game_type"]) == (season, game_type)}
        listed = by_code.get(code, set())
        extra = []
        for gid in sorted(listed - meta_ids):
            rows = [r for r in assignments[gid] if r["season_code"] == code]
            home, away = teams.get(rows[0]["home_team_id"]), teams.get(rows[0]["away_team_id"])
            pair = tuple(sorted((home or "", away or "")))
            extra.append({"game_id": gid, "assignment_dates": sorted(r["game_date"] for r in rows),
                          "home": home, "away": away,
                          "espn_completed_games_in_series": espn_series.get((season, pair))
                          if game_type == "playoffs" else None})
        missing = sorted(meta_ids - listed)
        dates = {r["game_id"]: r["date"] for r in meta_rows}
        out[cohort_key(season, game_type)] = {
            "assignments_season_code": code, "assignments_games": len(listed), "metadata_games": len(meta_ids),
            "in_both": len(listed & meta_ids),
            "assignments_only": extra,
            "metadata_only": [{"game_id": g, "date": dates[g]} for g in missing],
            "metadata_only_date_range": [min(dates[g] for g in missing), max(dates[g] for g in missing)]
            if missing else None,
            "last_assignment_date": max((r["game_date"] for g in listed for r in assignments[g]
                                         if r["season_code"] == code), default=None)}
    return out


def _makeup_date(notes, season: str) -> str | None:
    for note in notes or ():
        match = re.search(r"Makeup date ([A-Za-z]+)\.? (\d{1,2})", note)
        if match:
            month = MONTHS.get(match[1][:3].lower())
            if month is None:
                return None
            start = int(season[:4])
            return date(start if month >= 7 else start + 1, month, int(match[2])).isoformat()
    return None


ID_SEQUENCE_SLACK = 15  # NBA game ids follow the original schedule order; a postponed game keeps its id.


def _id_window(games_on_date: list[dict], slack: int = ID_SEQUENCE_SLACK) -> tuple[int, int] | None:
    ids = [int(g["game_id"]) for g in games_on_date]
    return (min(ids) - slack, max(ids) + slack) if ids else None


def link_postponements(report: dict, assignments: dict[str, list[dict]]) -> list[dict]:
    """Link each ESPN postponed event to the NBA game that was played later, with evidence.

    Methods, strongest first: an assignments.csv row for the same game id on the scheduled
    date; the ESPN makeup-date note; the only later same-matchup game whose NBA game id lies
    within `ID_SEQUENCE_SLACK` of the id range of games played on the scheduled date (ids follow
    the original schedule); the only later same-matchup game not already linked to another
    postponement. Every link reports whether its game id lies strictly inside the scheduled
    date's id range and whether it lies inside it widened by the slack.
    """
    team_ids = {code: tid for tid, code in schedule.NBA_TEAM_IDS.items()}
    matchups, on_date = defaultdict(list), defaultdict(list)
    for game in report["games"]:
        matchups[(game["season"], game["game_type"], game["home"], game["away"])].append(game)
        on_date[(game["season"], game["game_type"], game["date"])].append(game)
    by_gid = {g["game_id"]: g for g in report["games"]}
    original = defaultdict(set)
    for gid, rows in assignments.items():
        for row in rows:
            original[(row["season_code"], row["game_date"], row["home_team_id"], row["away_team_id"])].add(gid)
    postponed = sorted((e for e in report["noncompleted_or_excluded"] if e["disposition"] == "not_completed"),
                       key=lambda e: (e["season"], e["date"], e["espn_event_id"]))
    facts = []
    for event in postponed:
        code = _season_code(event["season"], event["game_type"])
        listed = sorted(original.get((code, event["date"], team_ids[event["home"]], team_ids[event["away"]]), ()))
        later = sorted((g for g in matchups[(event["season"], event["game_type"], event["home"], event["away"])]
                        if g["date"] > event["date"]), key=lambda g: (g["date"], g["game_id"]))
        window = _id_window(on_date[(event["season"], event["game_type"], event["date"])])
        strict = _id_window(on_date[(event["season"], event["game_type"], event["date"])], 0)
        facts.append((event, listed, _makeup_date(event.get("notes"), event["season"]), later, window, strict))
    links: dict[str, tuple[dict, str]] = {}
    for event, listed, note, later, window, _strict in facts:
        in_window = [g for g in later if window and window[0] <= int(g["game_id"]) <= window[1]]
        if len(listed) == 1 and listed[0] in by_gid and by_gid[listed[0]]["date"] > event["date"]:
            links[event["espn_event_id"]] = (by_gid[listed[0]], "assignments_row_on_original_date")
        elif note and len([g for g in later if g["date"] == note]) == 1:
            links[event["espn_event_id"]] = (next(g for g in later if g["date"] == note), "espn_makeup_note")
        elif len(in_window) == 1:
            links[event["espn_event_id"]] = (in_window[0], "game_id_sequence")
    taken = {link["game_id"] for link, _ in links.values()}
    for event, _listed, _note, later, _window, _strict in facts:
        remaining = [g for g in later if g["game_id"] not in taken]
        if event["espn_event_id"] not in links and len(remaining) == 1:
            links[event["espn_event_id"]] = (remaining[0], "only_remaining_later_same_matchup")
    out = []
    for event, listed, note, later, window, strict in facts:
        link, method = links.get(event["espn_event_id"], (None, "unlinked"))
        out.append({
            "espn_event_id": event["espn_event_id"], "season": event["season"], "game_type": event["game_type"],
            "scheduled_date": event["date"], "home": event["home"], "away": event["away"],
            "espn_status": event["source_status"].get("name"), "espn_notes": event.get("notes", []),
            "espn_makeup_note_date": note, "assignments_game_ids_on_scheduled_date": listed,
            "link_method": method, "game_id": link["game_id"] if link else None,
            "played_date": link["date"] if link else None,
            "played_espn_event_id": link["espn_event_id"] if link else None,
            "makeup_note_agrees": (link["date"] == note) if (link and note) else None,
            "game_id_in_scheduled_date_id_range": (strict[0] <= int(link["game_id"]) <= strict[1])
            if (link and strict) else None,
            "game_id_within_slack_of_scheduled_date_id_range": (window[0] <= int(link["game_id"]) <= window[1])
            if (link and window) else None,
            "later_same_matchup_candidates": [g["game_id"] for g in later]})
    linked = [o["game_id"] for o in out if o["game_id"]]
    if len(linked) != len(set(linked)):
        raise Stage1Error("one played game linked to two postponements")
    return out


def legacy_date_check(legacy_schedule: dict, meta_by_id: dict) -> dict:
    """Legacy schedule (plan-stage5-v1) dates vs the timeActual metadata date, per game."""
    corrected, historical = [], []
    for game in legacy_schedule["games"]:
        meta = meta_by_id.get(game["game_id"])
        if meta is None:
            continue
        if game["date"] != meta["date"]:
            corrected.append({"game_id": game["game_id"], "legacy_date": game["date"], "metadata_date": meta["date"]})
        if game["historical_date"] != meta["date"]:
            historical.append({"game_id": game["game_id"], "historical_date": game["historical_date"],
                               "legacy_corrected_date": game["date"], "metadata_date": meta["date"]})
    return {"legacy_games": len(legacy_schedule["games"]),
            "legacy_games_in_metadata": sum(g["game_id"] in meta_by_id for g in legacy_schedule["games"]),
            "corrected_date_differs": corrected, "historical_date_differs": historical}


def espn_section(report: dict, meta_rows: list[dict], archive_bounds: dict) -> dict:
    cup = [e for e in report["noncompleted_or_excluded"] if e["disposition"] == "excluded_cup_championship"]
    series = defaultdict(lambda: {"espn": 0, "metadata": 0, "dates_missing": []})
    meta_ids = {r["game_id"] for r in meta_rows}
    for game in report["games"]:
        if game["game_type"] == "playoffs":
            series[(game["season"], tuple(sorted((game["home"], game["away"]))))]["espn"] += 1
            series[(game["season"], tuple(sorted((game["home"], game["away"]))))]["metadata"] += game["game_id"] in meta_ids
    for game in report["missing_in_metadata"]:
        if game["game_type"] == "playoffs":
            entry = series[(game["season"], tuple(sorted((game["home"], game["away"]))))]
            entry["espn"] += 1
            entry["dates_missing"].append(game["date"])
    incomplete_series = [{"season": s, "teams": list(pair), "espn_completed_games": v["espn"],
                          "metadata_games": v["metadata"], "missing_dates": sorted(v["dates_missing"])}
                         for (s, pair), v in sorted(series.items()) if v["espn"] != v["metadata"]]
    missing = [{k: g[k] for k in ("espn_event_id", "season", "game_type", "date", "home", "away")}
               for g in report["missing_in_metadata"]]
    po_2025 = [r for r in meta_rows if (r["season"], r["game_type"]) == ("2025-26", "playoffs")]
    espn_po = [g for g in report["games"] if (g["season"], g["game_type"]) == ("2025-26", "playoffs")]
    espn_po += [g for g in report["missing_in_metadata"] if (g["season"], g["game_type"]) == ("2025-26", "playoffs")]
    last_present = max((r["date"] for r in po_2025), default=None)
    truncation = {
        "archive": "cdnnba_po_2025.tar.xz",
        "metadata_games": len(po_2025), "espn_completed_games": len(espn_po),
        "metadata_date_range": [min((r["date"] for r in po_2025), default=None), last_present],
        "espn_date_range": [min(g["date"] for g in espn_po), max(g["date"] for g in espn_po)] if espn_po else None,
        "espn_games_on_or_before_last_archive_date": sum(g["date"] <= last_present for g in espn_po) if last_present else 0,
        "espn_games_after_last_archive_date": sum(g["date"] > last_present for g in espn_po) if last_present else 0,
        "archive_time_bounds": archive_bounds.get("cdnnba_po_2025.tar.xz"),
        "regular_season_archive_time_bounds": archive_bounds.get("cdnnba_2025.tar.xz"),
        "pinned_commit": foul_archives.PINNED_COMMIT,
    }
    return {"status": report["status"], "errors": report["errors"],
            "schema_version": report["schema_version"], "raw_sources": report["raw_sources"],
            "request_count": report["request_count"], "completed_count": report["completed_count"],
            "matched_count": report["matched_count"], "cohort_counts": report["cohort_counts"],
            "missing_in_metadata": missing,
            "missing_in_espn": [{k: g[k] for k in ("game_id", "season", "game_type", "date", "home", "away")}
                                for g in report["missing_in_espn"]],
            "date_disagreements": report["date_disagreements"],
            "home_away_disagreements": report["home_away_disagreements"],
            "metadata_outside_cohorts": report["metadata_outside_cohorts"],
            "metadata_matching_excluded_espn": report["metadata_matching_excluded_espn"],
            "cup_championships": [{k: e[k] for k in ("espn_event_id", "season", "game_type", "date", "home",
                                                      "away", "notes")} for e in cup],
            "playoff_series_incomplete_in_metadata": incomplete_series,
            "po_2025_truncation": truncation}


# ----------------------------------------------------------------------------- crews and cohort

def crew_section(crew_report: dict, meta_rows: list[dict]) -> dict:
    """Crew rule, agreement, sources and unknown crews. No call-derived play-by-play crew per game."""
    sources = {}
    for season, game_type in cohorts():
        key = cohort_key(season, game_type)
        rows = [r for r in meta_rows if (r["season"], r["game_type"]) == (season, game_type)]
        counts = Counter(r["crew_source"] for r in rows)
        built = crew_report["crew_sources"].get(key, {})
        sources[key] = {
            "games": len(rows), "assignments": counts.get("assignments", 0), "pbp": counts.get("pbp", 0),
            "unknown": counts.get("unknown", 0),
            "unknown_reasons": {k.removeprefix("reason:"): v for k, v in sorted(built.items())
                                if k.startswith("reason:") and k not in ("reason:assignments", "reason:pbp")}}
        if sum(sources[key][k] for k in ("assignments", "pbp", "unknown")) != len(rows) or \
                sum(sources[key]["unknown_reasons"].values()) != sources[key]["unknown"]:
            raise Stage1Error(f"crew source counts do not add up for {key}")
    return {"rule": crew_report["rule"], "aliases": foul_metadata.OFFICIAL_ID_ALIASES,
            "crew_slots": list(foul_metadata.CREW_SLOTS), "crew_size": foul_metadata.CREW_SIZE,
            "pbp_ignored_action_types": crew_report["pbp_ignored_action_types"],
            "agreement_pbp_vs_assignments": crew_report["agreement"],
            "crew_source_counts": sources,
            "unknown_crew_games": crew_report["unknown_crew_games"],
            "pbp_official_ids_never_in_assignments": crew_report["pbp_official_ids_never_in_assignments"],
            "pbp_id_swap_evidence": crew_report["pbp_id_swap_evidence"],
            "never_model_features": sorted(foul_guard.FORBIDDEN_PREDICTORS - {"outcome", "foul_drawn_ids"})}


def cohort_section(receipt: dict, ledger: list[dict]) -> dict:
    status = {game["game_id"]: game["status"] for game in ledger}
    blocking = defaultdict(Counter)
    only_heave, failed = Counter(), []
    for game in ledger:
        key = cohort_key(game["season"], game["game_type"])
        codes = [c for c in game["blocking_issues"].split("|") if c]
        blocking[key].update(codes)
        if game["status"] == "excluded" and codes == ["unsupported_label:heave/"]:
            only_heave[key] += 1
        if game["status"] in ("failed", "missing_in_archive"):
            failed.append({k: game[k] for k in ("game_id", "season", "game_type", "status", "reason", "detail")})
    return {"ok": receipt["ok"], "failures": receipt["failures"], "parser_version": receipt["parser_version"],
            "parser": receipt["parser"], "normalization_games": receipt["normalization_games"],
            "normalization_game_ids": receipt["normalization_game_ids"],
            "normalized_games_included": {
                cohort: sum(status.get(gid) == "included" for gid in ids[foul_parser.NORMALIZED])
                for cohort, ids in receipt["normalization_game_ids"].items()},
            "quality_policy": receipt["quality_policy"], "counts": receipt["counts"],
            "rows_selected": receipt["rows_selected"],
            "team_foul_agreement": receipt["team_foul_agreement"],
            "archive_games_absent_from_metadata": receipt["archive_games_absent_from_metadata"],
            "metadata_games_absent_from_archive": receipt["metadata_games_absent_from_archive"],
            "games_with_blocking_issue_code": {k: dict(sorted(v.items())) for k, v in sorted(blocking.items())},
            "excluded_games_whose_only_blocking_issue_is_heave": dict(sorted(only_heave.items())),
            "failed_games": failed}


def read_selected(path: Path) -> dict[str, dict]:
    """Per game: season, game type, date and possession numbers. No other field is kept."""
    games: dict[str, dict] = {}
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            game = games.setdefault(row["game_id"], {"season": row["season"], "game_type": row["game_type"],
                                                     "dates": set(), "possessions": set()})
            if (game["season"], game["game_type"]) != (row["season"], row["game_type"]):
                raise Stage1Error(f"inconsistent cohort within game {row['game_id']}")
            if row["possession_number"] in game["possessions"]:
                raise Stage1Error(f"duplicate possession in {row['game_id']}")
            game["dates"].add(row["date"])
            game["possessions"].add(row["possession_number"])
    return games


def stage5_section(stage5: dict, new: dict, ledger_by_id: dict, legacy_ids: set[str], meta_by_id: dict) -> dict:
    per = []
    details = {}
    for season, game_type in sorted({(g["season"], g["game_type"]) for g in stage5.values()}):
        old_ids = {g for g, v in stage5.items() if (v["season"], v["game_type"]) == (season, game_type)}
        new_ids = {g for g, v in new.items() if (v["season"], v["game_type"]) == (season, game_type)}
        common = old_ids & new_ids
        count_diff = sorted(g for g in common if len(stage5[g]["possessions"]) != len(new[g]["possessions"]))
        number_diff = sorted(g for g in common if stage5[g]["possessions"] != new[g]["possessions"])
        date_diff = sorted(g for g in common if stage5[g]["dates"] != new[g]["dates"])
        key = cohort_key(season, game_type)
        per.append({"season": season, "game_type": game_type,
                    "stage5_games": len(old_ids), "stage1_included_games": len(new_ids), "common_games": len(common),
                    "stage5_only_games": len(old_ids - new_ids), "stage1_only_games": len(new_ids - old_ids),
                    "stage5_possessions": sum(len(stage5[g]["possessions"]) for g in old_ids),
                    "stage1_possessions": sum(len(new[g]["possessions"]) for g in new_ids),
                    "possessions_difference": sum(len(new[g]["possessions"]) for g in new_ids)
                    - sum(len(stage5[g]["possessions"]) for g in old_ids),
                    "common_games_possession_count_differs": len(count_diff),
                    "common_games_possession_numbers_differ": len(number_diff),
                    "common_games_row_date_differs": len(date_diff)})
        details[key] = {
            "stage5_only": [{"game_id": g, "stage1_status": ledger_by_id[g]["status"] if g in ledger_by_id else None,
                             "stage1_reason": ledger_by_id[g]["reason"] if g in ledger_by_id else None,
                             "stage1_blocking_issues": ledger_by_id[g]["blocking_issues"] if g in ledger_by_id else None}
                            for g in sorted(old_ids - new_ids)],
            "stage1_only": [{"game_id": g, "in_legacy_schedule": g in legacy_ids} for g in sorted(new_ids - old_ids)],
            "row_date_differs": [{"game_id": g, "stage5_date": sorted(stage5[g]["dates"]),
                                  "stage1_date": meta_by_id[g]["date"]} for g in date_diff],
            "possession_numbers_differ": number_diff}
    return {"per_cohort": per, "games": details}


# ----------------------------------------------------------------------------- report

def check_inputs(espn: dict, meta_rows: list[dict], cohort_receipt: dict) -> None:
    """Fail closed before anything is written: the inputs must be clean or explicitly explained."""
    problems = []
    if espn["errors"]:
        problems.append(f"ESPN snapshot has {len(espn['errors'])} verification errors")
    for key in ("date_disagreements", "home_away_disagreements", "missing_in_espn",
                "metadata_outside_cohorts", "metadata_matching_excluded_espn"):
        if espn[key]:
            problems.append(f"ESPN comparison has {len(espn[key])} {key}")
    last = {}
    for cohort in ESPN_MISSING_ALLOWED:
        dates = [r["date"] for r in meta_rows if (r["season"], r["game_type"]) == cohort and r["date"]]
        last[cohort] = max(dates) if dates else None
    unexplained = [g for g in espn["missing_in_metadata"]
                   if not ((g["season"], g["game_type"]) in last and last[(g["season"], g["game_type"])]
                           and g["date"] > last[(g["season"], g["game_type"])])]
    if unexplained:
        problems.append(f"{len(unexplained)} ESPN games missing from the metadata outside the truncated "
                        f"archive allowlist: {sorted(g['espn_event_id'] for g in unexplained)}")
    if cohort_receipt.get("ok") is not True or cohort_receipt.get("failures"):
        problems.append(f"cohort run is not ok: {len(cohort_receipt.get('failures') or [])} failures")
    if problems:
        raise Stage1Error("refusing to build the Stage 1 report: " + "; ".join(problems))


def check_cohort_parser(receipt: dict, here: Path | None = None) -> str:
    """Refuse a cohort receipt not built by the registered parser and the module bytes on disk.

    The parser block must equal the registry entry; the recorded module set and every module hash
    (`foul_cohort.MODULES`, which includes the parser and the wrapped v7 module) must equal the files
    in `here`; the parser's recorded hash must be its module's; a wrapped base must have its pinned
    hash, recorded and on disk. Any difference means the cohort is stale: re-run it.
    """
    here = Path(here) if here is not None else Path(__file__).parent
    parser = receipt.get("parser_version")
    try:
        spec = foul_parser.parser_spec(parser)
    except foul_parser.ParserError as exc:
        raise Stage1Error(f"cohort run used an unknown parser: {exc}") from None
    if receipt.get("schema_version") != foul_cohort.COHORT_VERSION:
        raise Stage1Error(f"cohort was built by {receipt.get('schema_version')}, not {foul_cohort.COHORT_VERSION}")
    block = receipt.get("parser") or {}
    if (block.get("version"), block.get("module"), block.get("wraps"), block.get("normalization")) != (
            parser, spec["module"], spec["wraps"], spec["normalization"]):
        raise Stage1Error("cohort receipt parser block differs from the parser registry")
    recorded = receipt.get("module_sha256") or {}
    if set(recorded) != set(foul_cohort.MODULES):
        raise Stage1Error("cohort receipt module set differs from foul_cohort.MODULES")
    current = {name: _sha(here / f"{name}.py") for name in foul_cohort.MODULES}
    stale = sorted(name for name in current if recorded[name] != current[name])
    if stale:
        raise Stage1Error(f"cohort was built by other bytes of {stale}; re-run the cohort")
    if not (block.get("module_sha256") == receipt.get("parser_sha256") == current[spec["module"]]):
        raise Stage1Error("cohort parser hash differs from the parser module on disk")
    if spec["wraps"] is not None:
        if recorded[spec["wraps"]["module"]] != spec["wraps"]["sha256"]:
            raise Stage1Error("cohort's wrapped base parser differs from the pinned hash")
        try:
            foul_parser.verify_base(here)
        except foul_parser.ParserError as exc:
            raise Stage1Error(str(exc)) from None
    return parser


def check_normalization_agreement(census: list[dict], receipt: dict) -> None:
    """The census and the cohort must count the same normalized / refused games per archive.

    Both run the same pure normalization step over every game. They may differ only by archive games
    the cohort does not ledger (absent from the metadata or declared in another archive); then the
    cohort count must not exceed the census count.
    """
    zero = dict.fromkeys(foul_cohort.NORMALIZATION_CODES, 0)
    for entry in census:
        name = entry["archive"]
        if name in receipt["archives_not_in_metadata"]:
            continue
        cohort = receipt["normalization_games"].get(cohort_key(entry["season"], entry["game_type"]), zero)
        unledgered = (receipt["archive_games_absent_from_metadata"].get(name)
                      or receipt["games_in_other_declared_archive"].get(name))
        for code in foul_cohort.NORMALIZATION_CODES:
            found, counted = entry["normalization_games"][code], cohort[code]
            if counted > found or (counted != found and not unledgered):
                raise Stage1Error(f"{name}: label census finds {found} {code} games, the cohort {counted}")


def build_report(*, root: Path, metadata_dir: Path, cohort_dir: Path, espn_raw: Path, espn_legacy_raw: Path,
                 espn_report: Path, stage5_rows: Path, legacy_schedule: Path,
                 workers: int = 12) -> tuple[dict, dict, dict]:
    games_csv = metadata_dir / "games.csv"
    meta_rows = read_csv(games_csv)
    foul_metadata.check_columns(list(meta_rows[0]) if meta_rows else [])
    meta_by_id = {r["game_id"]: r for r in meta_rows}
    saved = json.loads(Path(espn_report).read_text(encoding="utf-8"))
    recomputed = json.loads(json.dumps(schedule.compare_metadata(espn_raw, games_csv, legacy_raw=espn_legacy_raw)))
    if saved != recomputed:
        raise Stage1Error("saved ESPN comparison differs from the comparison re-derived from raw responses")
    if saved["metadata_source"]["sha256"] != _sha(games_csv):
        raise Stage1Error("ESPN comparison was not made against this metadata")
    cohort_receipt = json.loads((cohort_dir / "receipt.json").read_text(encoding="utf-8"))
    check_inputs(saved, meta_rows, cohort_receipt)
    parser = check_cohort_parser(cohort_receipt)
    assignments, assignment_provenance = foul_metadata.load_assignments(root)
    census = label_census(root, list(foul_archives.ARCHIVES), workers, parser)
    check_normalization_agreement(census, cohort_receipt)
    bounds = {c["archive"]: {k: c[k] for k in ("first_time_actual_utc", "last_time_actual_utc", "last_edited_utc")}
              for c in census}
    meta_receipt = json.loads((metadata_dir / "build_receipt.json").read_text(encoding="utf-8"))
    if meta_receipt.get("version") != foul_metadata.VERSION:
        raise Stage1Error(f"metadata was built by {meta_receipt.get('version')}, not {foul_metadata.VERSION}")
    if cohort_receipt["metadata_sha256"] != _sha(games_csv):
        raise Stage1Error("cohort run was not made from this metadata")
    ledger = read_csv(cohort_dir / "cohort_ledger.csv")
    ledger_by_id = {g["game_id"]: g for g in ledger}
    if set(ledger_by_id) != set(meta_by_id):
        raise Stage1Error("cohort ledger does not cover the metadata games exactly")
    legacy = json.loads(Path(legacy_schedule).read_text(encoding="utf-8"))
    stage5 = read_selected(stage5_rows)
    new = read_selected(cohort_dir / "rows.selected.jsonl")
    included = {g for g, v in ledger_by_id.items() if v["status"] == "included"}
    if set(new) != included:
        raise Stage1Error("selected rows do not match the ledger's included games")
    espn_series = {(p["season"], tuple(sorted(p["teams"]))): p["completed_games"] for p in saved["playoff_series"]}
    archive_counts = {(a["season"], a["game_type"]): a["games"] for a in meta_receipt["inputs"]["archives"]}
    by_code = assignment_index(assignments)
    espn_counts = {(c["season"], c["game_type"]): c for c in saved["cohort_counts"]}
    status = Counter((g["season"], g["game_type"], g["status"]) for g in ledger)
    counts = []
    for season, game_type in cohorts():
        cohort_rows = [c for c in cohort_receipt["counts"] if (c["season"], c["game_type"]) == (season, game_type)]
        counts.append({
            "season": season, "game_type": game_type, "archive": _cohort_archive()[(season, game_type)],
            "archive_games": archive_counts[(season, game_type)],
            "metadata_games": sum((r["season"], r["game_type"]) == (season, game_type) for r in meta_rows),
            "espn_completed_games": espn_counts[(season, game_type)]["completed"],
            "espn_exact_matched": espn_counts[(season, game_type)]["exact_matched"],
            "assignments_games": len(by_code.get(_season_code(season, game_type), ())),
            **{s: status[(season, game_type, s)] for s in foul_cohort.STATUSES},
            "possessions_reconstructed": cohort_rows[0]["possessions_reconstructed"],
            "possessions_selected": cohort_rows[0]["possessions_selected"]})
    report = {
        "schema_version": VERSION, "study": foul_archives.STUDY,
        "outcome_lock": ("phase 1: for 2022-23 to 2025-26 only game, possession and exclusion counts and agreement "
                         "rates, plus ids, dates, teams, crews and statuses; no event-level counts"),
        "game_counts": counts,
        "espn": espn_section(saved, meta_rows, bounds),
        "postponements": link_postponements(saved, assignments),
        "legacy_schedule_dates": legacy_date_check(legacy, meta_by_id),
        "assignments": assignments_completeness(assignments, meta_rows, espn_series),
        "metadata_diagnostics": {k: meta_receipt["diagnostics"][k] for k in
                                 ("date_unknown", "date_status_counts", "earliest_time_actual_before_period1_start",
                                  "earliest_time_actual_date_differs", "span_over_6h",
                                  "invalid_time_actual_games", "excluded")},
        "home_away_check": json.loads((metadata_dir / "home_away_check.json").read_text(encoding="utf-8"))["by_cohort"],
        "label_census": census,
        "cohort": cohort_section(cohort_receipt, ledger),
        "stage5_comparison": stage5_section(stage5, new, ledger_by_id, {g["game_id"] for g in legacy["games"]},
                                            meta_by_id),
    }
    crew = crew_section(json.loads((metadata_dir / "crew_agreement.json").read_text(encoding="utf-8")), meta_rows)
    provenance = {"assignments": assignment_provenance, "metadata_receipt": meta_receipt,
                  "cohort_receipt": cohort_receipt}
    assert_outcome_free(report, "completeness_report")
    assert_outcome_free(crew, "crew_agreement")
    return report, crew, provenance


def _table(header, rows) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join("" if v is None else str(v) for v in row) + " |" for row in rows]
    return lines + [""]


def render_markdown(report: dict, crew: dict) -> str:
    out = ["# Stage 1 data: completeness, crews and cohort (`foul-predictor-v1`)", "",
           "Generated by `whistle_research.foul_stage1` from the Stage 1 build outputs. Outcome lock phase 1: "
           "for 2022-23 to 2025-26 this report holds game, possession and exclusion counts and agreement rates, "
           "plus ids, dates, teams, crews and statuses; no event-level counts.", "",
           "## Games per cohort", ""]
    out += _table(["season", "type", "archive", "metadata", "ESPN", "ESPN exact", "assignments", "included",
                   "excluded", "failed", "possessions (all)", "possessions (included)"],
                  [[c["season"], c["game_type"], c["archive_games"], c["metadata_games"], c["espn_completed_games"],
                    c["espn_exact_matched"], c["assignments_games"], c["included"], c["excluded"], c["failed"],
                    c["possessions_reconstructed"], c["possessions_selected"]] for c in report["game_counts"]])
    espn = report["espn"]
    out += ["## ESPN cross-check", "",
            f"Status `{espn['status']}`; {espn['matched_count']} of {espn['completed_count']} completed ESPN games "
            f"matched exactly on season, type, America/New_York date and home/away; {len(espn['errors'])} snapshot "
            f"errors; {len(espn['date_disagreements'])} date and {len(espn['home_away_disagreements'])} home/away "
            f"disagreements; {len(espn['missing_in_espn'])} metadata games absent from ESPN; "
            f"{len(espn['metadata_outside_cohorts'])} metadata cohorts outside the 12 ESPN cohorts. Raw snapshots read: "
            + "; ".join(f"manifest `{r['manifest_sha256'][:12]}…` for {len(r['cohorts'])} cohorts "
                        f"({r['request_count']} team responses)" for r in espn["raw_sources"]) + ".", "",
            f"ESPN completed games missing from the metadata ({len(espn['missing_in_metadata'])}):", ""]
    out += _table(["ESPN event", "season", "type", "date", "away", "home"],
                  [[g["espn_event_id"], g["season"], g["game_type"], g["date"], g["away"], g["home"]]
                   for g in espn["missing_in_metadata"]])
    t = espn["po_2025_truncation"]
    out += ["### 2025-26 playoffs archive", "",
            f"`{t['archive']}` holds {t['metadata_games']} games dated {t['metadata_date_range'][0]} to "
            f"{t['metadata_date_range'][1]}; ESPN lists {t['espn_completed_games']} completed games "
            f"({t['espn_date_range'][0]} to {t['espn_date_range'][1]}). All "
            f"{t['espn_games_on_or_before_last_archive_date']} ESPN games on or before the archive's last date are "
            f"present; all {t['espn_games_after_last_archive_date']} later games are absent. Archive timestamps: "
            f"last timeActual {t['archive_time_bounds']['last_time_actual_utc']}, last edit "
            f"{t['archive_time_bounds']['last_edited_utc']}. The archive at the pinned commit was therefore cut "
            "during the second round; the missing games are unavailable, not dropped.", "",
            "Playoff series whose metadata game count differs from ESPN:", ""]
    out += _table(["season", "teams", "ESPN games", "metadata games", "missing dates"],
                  [[s["season"], "-".join(s["teams"]), s["espn_completed_games"], s["metadata_games"],
                    ", ".join(s["missing_dates"])] for s in espn["playoff_series_incomplete_in_metadata"]])
    out += ["### Cup championships", "",
            "Excluded by ESPN disposition (`excluded_cup_championship`); no archive holds their game ids "
            f"(0 non-regular ids excluded by the metadata builder); metadata rows matching them: "
            f"{len(espn['metadata_matching_excluded_espn'])}.", ""]
    out += _table(["ESPN event", "season", "date", "away", "home", "note"],
                  [[e["espn_event_id"], e["season"], e["date"], e["away"], e["home"], "; ".join(e["notes"])]
                   for e in espn["cup_championships"]])
    out += ["### Postponed games", "",
            "ESPN keeps each postponed game as a separate non-completed event on its scheduled date; the "
            "played game is a different, completed ESPN event whose date equals the metadata (timeActual) date. "
            "Each postponement is linked to the game later played:", ""]
    out += _table(["ESPN event", "season", "scheduled", "away", "home", "game_id", "played", "link", "note agrees",
                   "id in scheduled-date range", f"id within ±{ID_SEQUENCE_SLACK} of range"],
                  [[p["espn_event_id"], p["season"], p["scheduled_date"], p["away"], p["home"], p["game_id"],
                    p["played_date"], p["link_method"], p["makeup_note_agrees"],
                    p["game_id_in_scheduled_date_id_range"], p["game_id_within_slack_of_scheduled_date_id_range"]]
                   for p in report["postponements"]])
    legacy = report["legacy_schedule_dates"]
    out += ["### Legacy schedule dates", "",
            f"Of {legacy['legacy_games']} `plan-stage5-v1` schedule games, {legacy['legacy_games_in_metadata']} are in "
            f"the metadata. Corrected legacy dates that differ from the metadata date: "
            f"{len(legacy['corrected_date_differs'])}. Historical (uncorrected) dates that differ: "
            f"{len(legacy['historical_date_differs'])}.", ""]
    out += _table(["game_id", "historical date", "corrected date", "metadata date"],
                  [[g["game_id"], g["historical_date"], g["legacy_corrected_date"], g["metadata_date"]]
                   for g in legacy["historical_date_differs"]])
    out += ["## assignments.csv", ""]
    out += _table(["cohort", "assignments", "metadata", "both", "assignments only", "metadata only", "last assignment date"],
                  [[k, v["assignments_games"], v["metadata_games"], v["in_both"],
                    ", ".join(f"{g['game_id']} ({'/'.join(g['assignment_dates'])} {g['away']}@{g['home']}, "
                              f"ESPN series games {g['espn_completed_games_in_series']})" for g in v["assignments_only"]),
                    len(v["metadata_only"]), v["last_assignment_date"]] for k, v in report["assignments"].items()])
    for key, value in report["assignments"].items():
        if value["metadata_only"]:
            out += [f"Metadata games absent from assignments.csv in {key}: "
                    + ", ".join(f"{g['game_id']} ({g['date']})" for g in value["metadata_only"][:30])
                    + (" ..." if len(value["metadata_only"]) > 30 else "")
                    + f" ({len(value['metadata_only'])} games, {value['metadata_only_date_range'][0]} to "
                      f"{value['metadata_only_date_range'][1]}).", ""]
    out += ["## Crews", "", f"Rule: {crew['rule']}", "",
            "Play-by-play officials vs assignments official1-3 (exact set equality, games with both):", ""]
    out += _table(["cohort", "compared", "exact", "rate", "rate (pbp >= 3)", "pbp < 3", "pbp > 3", "alternate in pbp"],
                  [[k, v.get("compared"), v.get("exact_equal"), v.get("exact_agreement_rate"),
                    v.get("exact_agreement_rate_pbp_ge_3"), v.get("pbp_fewer_than_3"), v.get("pbp_more_than_3"),
                    v.get("alternate_in_pbp")] for k, v in crew["agreement_pbp_vs_assignments"].items()])
    out += _table(["cohort", "games", "assignments", "pbp", "unknown", "unknown reasons"],
                  [[k, v["games"], v["assignments"], v["pbp"], v["unknown"],
                    ", ".join(f"{r}: {n}" for r, n in v["unknown_reasons"].items())]
                   for k, v in crew["crew_source_counts"].items()])
    out += ["Unknown crews: " + "; ".join(f"{k}: " + ", ".join(f"{g['game_id']} ({g['reason']})" for g in v)
                                          for k, v in crew["unknown_crew_games"].items()), "",
            "Play-by-play official ids never listed in assignments.csv: "
            + "; ".join(f"{s}: {', '.join(v)}" for s, v in crew["pbp_official_ids_never_in_assignments"].items()), "",
            "One-for-one swaps against an assignment crew whose play-by-play id is never listed in assignments.csv "
            "(evidence for an id alias; none is applied without an owner decision):", ""]
    out += _table(["game_id", "season", "type", "assignments id", "play-by-play id"],
                  [[w["game_id"], w["season"], w["game_type"], w["assignment_id"], w["pbp_id"]]
                   for w in crew["pbp_id_swap_evidence"]])
    out += ["Never model features: " + ", ".join(f"`{c}`" for c in crew["never_model_features"]) + ".", ""]
    cohort = report["cohort"]
    parser = cohort["parser"]
    out += ["## Cohort (`whole_game_quality_filter_v1`, parser `" + cohort["parser_version"] + "`)", "",
            f"Run ok: {cohort['ok']}. Selected possessions: {cohort['rows_selected']}. Team-foul state check: "
            f"{cohort['team_foul_agreement']['games_checked']} included games checked, "
            f"{cohort['team_foul_agreement']['games_withheld_count_mismatch']} withheld.", ""]
    if parser["wraps"]:
        out += [f"Parser `{parser['version']}` (module `{parser['module']}`, sha256 `{parser['module_sha256']}`) runs "
                f"the unmodified `{parser['wraps']['version']}` (`{parser['wraps']['module']}`, sha256 "
                f"`{parser['wraps']['sha256']}`) after this normalization:", ""]
        for row in parser["normalization"]:
            out += [f"- `{row['label']}`: " + "; ".join(f"{field} {' or '.join(repr(v) for v in sources)} -> {target!r}"
                                                       for field, sources, target in row["fields"])
                    + ". Requires: " + "; ".join(row["requires"]) + f". Kept: {row['kept']}. Reason: {row['reason']}."]
        out += ["", "Games containing a heave the parser normalized / left unsupported, counted whether or not "
                "the game then reconstructs (ids in the JSON report), with the included games among the normalized: "
                + "; ".join(f"{k}: {v['heave_normalized']} / {v['heave_not_normalized']} "
                            f"({cohort['normalized_games_included'][k]} included)"
                            for k, v in cohort["normalization_games"].items() if any(v.values())), ""]
    out += ["Raw labels outside the v7 label tables (games containing the label; a label the parser refuses to "
            "rewrite counts as unsupported):", ""]
    out += _table(["archive", "games", "rewritten by the parser (games)", "unsupported (games)"],
                  [[c["archive"], c["games"], ", ".join(f"{k}: {v}" for k, v in c["normalized_label_games"].items()),
                    ", ".join(f"{k}: {v}" for k, v in c["unsupported_label_games"].items())]
                   for c in report["label_census"]])
    heave_only = cohort["excluded_games_whose_only_blocking_issue_is_heave"]
    out += ["Excluded games whose only blocking parser issue is the `heave` label: "
            + (", ".join(f"{k}: {v}" for k, v in heave_only.items()) or "none"), "",
            "Failed games (reconstruction errors):", ""]
    out += _table(["game_id", "season", "type", "reason", "detail"],
                  [[g["game_id"], g["season"], g["game_type"], g["reason"], g["detail"]] for g in cohort["failed_games"]])
    out += ["## Stage 5 cohort comparison (`plan-stage5-v1`, counts only)", ""]
    out += _table(["season", "type", "Stage 5 games", "Stage 1 games", "common", "Stage 5 only", "Stage 1 only",
                   "Stage 5 possessions", "Stage 1 possessions", "difference", "common games: count differs",
                   "common games: possession numbers differ", "common games: date differs"],
                  [[c["season"], c["game_type"], c["stage5_games"], c["stage1_included_games"], c["common_games"],
                    c["stage5_only_games"], c["stage1_only_games"], c["stage5_possessions"], c["stage1_possessions"],
                    c["possessions_difference"], c["common_games_possession_count_differs"],
                    c["common_games_possession_numbers_differ"], c["common_games_row_date_differs"]] for c in report["stage5_comparison"]["per_cohort"]])
    return "\n".join(out).rstrip() + "\n"


# ----------------------------------------------------------------------------- write and publish

def _write_text(path: Path, text: str) -> None:
    assert_portable(text, path.name)
    with path.open("x", encoding="utf-8", newline="") as stream:
        stream.write(text)


def _json_text(value) -> str:
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def environment() -> dict:
    try:
        package = importlib.metadata.version("whistle-research")
    except importlib.metadata.PackageNotFoundError:
        package = None
    return {"python": platform.python_version(), "implementation": platform.python_implementation(),
            "system": platform.system(), "machine": platform.machine(), "whistle_research": package}


def write(output: Path, *, root: Path, metadata_dir: Path, cohort_dir: Path, espn_raw: Path, espn_legacy_raw: Path,
          espn_report: Path, stage5_rows: Path, legacy_schedule: Path, workers: int = 12) -> dict:
    output = Path(output)
    if output.exists():
        raise FileExistsError(f"output already exists; choose a new directory: {output}")
    here = Path(__file__).parent
    modules_before = {name: _sha(here / f"{name}.py") for name in MODULES}
    report, crew, provenance = build_report(root=root, metadata_dir=metadata_dir, cohort_dir=cohort_dir,
                                            espn_raw=espn_raw, espn_legacy_raw=espn_legacy_raw,
                                            espn_report=espn_report, stage5_rows=stage5_rows,
                                            legacy_schedule=legacy_schedule, workers=workers)
    if {name: _sha(here / f"{name}.py") for name in MODULES} != modules_before:
        raise Stage1Error("implementation changed during the run")
    output.mkdir(parents=True)
    for source, name in ((metadata_dir / "games.csv", "game_metadata.csv"),
                         (cohort_dir / "cohort_ledger.csv", "cohort_ledger.csv"),
                         (cohort_dir / "exclusion_table.csv", "exclusion_table.csv")):
        text = source.read_text(encoding="utf-8")
        header = next(csv.reader(io.StringIO(text)))
        if {h.lower() for h in header} & OUTCOME_KEYS:
            raise Stage1Error(f"{name}: outcome-bearing column")
        _write_text(output / name, text)
    _write_text(output / "crew_agreement.json", _json_text(crew))
    _write_text(output / "completeness_report.json", _json_text(report))
    _write_text(output / "completeness_report.md", render_markdown(report, crew))
    for name, (which, source) in ESPN_MANIFESTS.items():
        _write_text(output / name, ((Path(espn_raw) if which == "raw" else Path(espn_legacy_raw)) / source)
                    .read_text(encoding="utf-8"))
    archives = {a["archive"]: {k: a[k] for k in ("sha256", "bytes", "manifest", "manifest_sha256", "url", "games")}
                for a in provenance["metadata_receipt"]["inputs"]["archives"]}
    espn_dir, legacy_dir = Path(espn_raw), Path(espn_legacy_raw)
    receipt = {
        "schema_version": VERSION, "study": foul_archives.STUDY, "pinned_commit": foul_archives.PINNED_COMMIT,
        "commands": COMMANDS, "environment": environment(), "module_sha256": modules_before,
        "parser_version": provenance["cohort_receipt"]["parser_version"],
        "parser": provenance["cohort_receipt"]["parser"],
        "inputs": {
            "archives": archives, "assignments": provenance["assignments"],
            "espn_raw_manifest_sha256": _sha(espn_dir / "manifest.json"),
            "espn_teams_manifest_sha256": _sha(espn_dir / "teams_manifest.json"),
            "espn_raw_cohorts_read": [list(c) for c in schedule.STUDY_NEW_COHORTS],
            "espn_legacy_raw_manifest_sha256": _sha(legacy_dir / "manifest.json"),
            "espn_legacy_teams_manifest_sha256": _sha(legacy_dir / "teams_manifest.json"),
            "espn_legacy_raw_cohorts_read": [list(c) for c in schedule.LEGACY_COHORTS],
            "espn_comparison_sha256": _sha(espn_report),
            "metadata_games_csv_sha256": _sha(metadata_dir / "games.csv"),
            "metadata_build_receipt_sha256": _sha(metadata_dir / "build_receipt.json"),
            "metadata_crew_agreement_sha256": _sha(metadata_dir / "crew_agreement.json"),
            "cohort_receipt_sha256": _sha(cohort_dir / "receipt.json"),
            "cohort_rows_selected_file_sha256": provenance["cohort_receipt"]["rows_selected_file_sha256"],
            "cohort_selected_rows_sha256": provenance["cohort_receipt"]["selected_rows_sha256"],
            "cohort_team_foul_states_file_sha256": provenance["cohort_receipt"]["team_foul_states_file_sha256"],
            "stage5_rows_selected_sha256": _sha(stage5_rows),
            "legacy_schedule_sha256": _sha(legacy_schedule)},
        "outputs": {name: _sha(output / name) for name in PUBLISHED if name != "stage1_receipt.json"},
    }
    assert_outcome_free(receipt, "stage1_receipt")
    _write_text(output / "stage1_receipt.json", _json_text(receipt))
    return {"report": report, "crew": crew, "receipt": receipt}


def publish(output: Path, destination: Path) -> list[str]:
    """Copy the outcome-free artifacts into the committed source directory; never overwrite."""
    destination = Path(destination)
    clashes = [name for name in PUBLISHED if (destination / name).exists()]
    if clashes:
        raise FileExistsError(f"refusing to overwrite published artifacts: {clashes}")
    destination.mkdir(parents=True, exist_ok=True)
    for name in PUBLISHED:
        with (Path(output) / name).open("rb") as source, (destination / name).open("xb") as target:
            shutil.copyfileobj(source, target)
    return list(PUBLISHED)


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True, help="new directory for the report")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--metadata-dir", type=Path, default=METADATA_DIR)
    parser.add_argument("--cohort-dir", type=Path, default=COHORT_DIR)
    parser.add_argument("--espn-raw", type=Path, default=ESPN_RAW, help="snapshot holding STUDY_NEW_COHORTS")
    parser.add_argument("--espn-legacy-raw", type=Path, default=ESPN_LEGACY_RAW, help="snapshot holding LEGACY_COHORTS")
    parser.add_argument("--espn-report", type=Path, default=ESPN_REPORT)
    parser.add_argument("--stage5-rows", type=Path,
                        default=Path("output/v2/plan-stage5-2026-11-09/analysis/rows.selected.jsonl"))
    parser.add_argument("--legacy-schedule", type=Path,
                        default=Path("research/rewrite_completion_2026_11_02/schedule_expected.json"))
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--publish", type=Path, default=None, help="also copy the artifacts here (no overwrite)")
    args = parser.parse_args(argv)
    result = write(args.output, root=args.root, metadata_dir=args.metadata_dir, cohort_dir=args.cohort_dir,
                   espn_raw=args.espn_raw, espn_legacy_raw=args.espn_legacy_raw, espn_report=args.espn_report,
                   stage5_rows=args.stage5_rows, legacy_schedule=args.legacy_schedule, workers=args.workers)
    published = publish(args.output, args.publish) if args.publish else []
    # Counts only.
    print(json.dumps({"game_counts": result["report"]["game_counts"], "espn_status": result["report"]["espn"]["status"],
                      "published": published}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
