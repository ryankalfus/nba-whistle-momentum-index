"""Outcome-free game metadata for the foul-predictor study (`foul-metadata-v1`).

Builds one row per game for every archive in `foul_archives.ARCHIVES` straight
from the hash-verified play-by-play archives and the hash-verified official
referee assignments. It never reads legacy `*_games.csv`, box scores or WMI
artifacts, and it emits no scores, foul counts, foul drawers, WMI or event
counts.

Rules (documented here and copied into every build receipt):

* date: the America/New_York calendar date of the game's period-1 start marker
  (`actionType=period`, `subType=start`, period 1), i.e. the date the game was
  actually played, not a scheduled date. The earliest `timeActual` is not used:
  some games carry mis-stamped events (a period-3 or period-4 event stamped hours
  before the tip). Fail closed: no period-1 start marker, period-1 start markers
  on different dates, or a marker date that differs from the date of the median
  `timeActual` of the game's period-1 events leaves the date unknown.
* home/away: the archive has no home/visitor column and its court coordinates
  are not oriented by home team. The team whose own scoring events move the
  `scoreHome` column (with `scoreAway` unchanged) is home; the team whose events
  move `scoreAway` is away. Only the identity of the column that changes is
  used; no score value, total, margin or winner is kept or written. The rule
  must be unanimous (one team per side, two distinct teams), otherwise home/away
  is left empty and the game is listed as unresolved. It is cross-checked
  against `assignments.csv` home/away team ids.
* crew: the 3-person crew of the plan. (1) The official pre-game assignment
  (`official{1-3}_code`) from the verified `assignments.csv`, using the row
  whose `game_date` equals the played date. A game with no date-matching row (a
  postponed game listed only on its original date), more than one date-matching
  row, or fewer than three listed officials is `unknown`, never guessed. (2)
  Only when assignments has no row for the game, the set of distinct non-null
  `officialId` values in the game's play-by-play, ignoring `instantreplay`
  events (a replay review is not a call on the floor); exactly three is the
  crew, anything else is `unknown` (never partial, and a fourth official, the
  alternate, entered mid-game so the starting three cannot be told apart).
  Ids are pipe-joined in ascending numeric order.

  `officialId` appears only on events an official called (fouls, turnovers,
  violations, ejections, replays), so the play-by-play officials are a
  whole-game, call-derived quantity. They are never written to `games.csv`
  (only to the gitignored `pbp_officials_diagnostics.csv` of the build) and,
  like `crew_known` and `crew_source`, are never model features
  (`foul_guard.FORBIDDEN_PREDICTORS`).

  `official4` is the playoff alternate, not a working official: it is filled
  only in playoff rows, and the play-by-play officials equal official1-3 in
  about 95% of playoff games. The crew therefore uses slots 1-3; the crew report
  also measures slots 1-4. One official id changed inside assignments.csv itself
  (Intae Hwang: 26672 to 2023-12-20, 1630886 from 2023-12-23; play-by-play uses
  1630886 throughout), so 26672 is canonicalized to 1630886
  (`OFFICIAL_ID_ALIASES`). Play-by-play ids never listed in assignments.csv are
  reported with every one-for-one swap against an assignment crew
  (`pbp_id_swap_evidence`); none is aliased without an owner decision.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
import functools
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import platform
import sys
from zoneinfo import ZoneInfo

from whistle_research import foul_archives, foul_guard
from whistle_research.reconcile import archive_games, verified_snapshot
from whistle_research.sources import canonical_game_id, safe_path

VERSION = "foul-metadata-v2"
COLUMNS = [
    "game_id", "season", "game_type", "postseason", "date",
    "home_team_id", "away_team_id", "home_tricode", "away_tricode",
    "crew", "crew_known", "crew_source", "crew_assignments", "archive", "archive_sha256",
]
# Call-derived play-by-play officials: gitignored build diagnostics only, never in games.csv.
PBP_DIAGNOSTIC_COLUMNS = ["game_id", "season", "game_type", "crew_pbp", "n_pbp_officials"]
PBP_DIAGNOSTICS_FILE = "pbp_officials_diagnostics.csv"
# Any of these in an output would be an outcome or outcome-derived field.
FORBIDDEN_COLUMNS = {
    "outcome", "home_score", "away_score", "score", "scorehome", "scoreaway",
    "foul_drawn_ids", "fouls", "foul_count", "wmi", "raw_events", "possessions",
    "period_splits", "n_events", "crew_pbp", "n_pbp_officials", "crew_pbp_everywhere",
}
ASSIGNMENTS_FILE = "assignments.csv"
ASSIGNMENTS_DIR = foul_archives.LEGACY_SOURCE_DIR
EASTERN = ZoneInfo("America/New_York")
MISSING = {"", "NA", "NaN", "nan", "None"}
GAME_TYPE_DIGIT = {"regular_season": "2", "playoffs": "4"}
MIN_CREW = 3
CREW_SIZE = 3  # the plan's 3-person crew; a play-by-play crew must have exactly this many ids
CREW_SLOTS = (1, 2, 3)  # official4 is the playoff alternate (see module docstring)
# officialId on these events does not mark a working floor official (a replay review).
PBP_CREW_IGNORED_ACTIONS = frozenset({"instantreplay"})
# A first timeActual this many hours before the period-1 start marker is a mis-stamped event.
EARLY_STAMP_HOURS = 1
# Evidence-backed id changes only: same official name, consecutive date ranges, in assignments.csv.
OFFICIAL_ID_ALIASES = {"26672": "1630886"}
DATE_RULE = ("America/New_York date of the period-1 start marker's timeActual (UTC); unknown if "
             "there is no marker, markers fall on different dates, or the median period-1 event "
             "timeActual falls on another date (earliest timeActual not used: mis-stamped events)")
HOME_AWAY_RULE = ("team whose own scoring events increment scoreHome (scoreAway unchanged) "
                  "is home; scoreAway likewise away; must be unanimous with two distinct "
                  "teams; only the identity of the changing column is used, no values kept")
CREW_RULE = ("assignments.csv official{1-3}_code (official4 = playoff alternate; ids aliased by "
             "OFFICIAL_ID_ALIASES) on the unique row whose game_date equals the "
             "played date (>=3 ids); no assignments row for the game -> distinct play-by-play "
             "officialId values, ignoring instantreplay events, if exactly 3; otherwise unknown; "
             "ambiguous or date-mismatched assignment rows -> unknown, never guessed")


# ---------------------------------------------------------------- primitives

def official_id(value) -> str | None:
    """Normalize an official id to a canonical integer string, or None if missing."""
    if value is None:
        return None
    text = str(value).strip()
    if text in MISSING:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"invalid official id: {text!r}") from None
    if number != number.to_integral_value() or number <= 0:
        raise ValueError(f"invalid official id: {text!r}")
    canonical = str(int(number))
    return OFFICIAL_ID_ALIASES.get(canonical, canonical)


def join_ids(ids) -> str:
    return "|".join(sorted(set(ids), key=int))


def parse_utc(value) -> datetime | None:
    if value is None or str(value).strip() in MISSING:
        return None
    try:
        moment = datetime.fromisoformat(str(value).strip())
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(timezone.utc)


def _is_period1(record) -> bool:
    return str(record.get("period")).strip() in ("1", "1.0")


def played_date(records) -> tuple[str | None, dict]:
    """ET date of the period-1 start marker, checked against the period-1 event times.

    Returns the date (None when unknown) and a diagnostic with the status, the span of
    all timestamps and how far the earliest timestamp precedes the period-1 start.
    """
    stamped = [(r, parse_utc(r.get("timeActual"))) for r in records]
    moments = [m for _r, m in stamped if m is not None]
    invalid = sum(1 for r, m in stamped if m is None and r.get("timeActual") not in (None, ""))
    diag = {"invalid_time_actual": invalid, "span_hours": None, "period1_start_date": None,
            "earliest_before_period1_start_hours": None, "date_status": "no_time_actual"}
    if not moments:
        return None, diag
    first, last = min(moments), max(moments)
    diag["span_hours"] = round((last - first).total_seconds() / 3600, 3)
    starts = sorted(m for r, m in stamped if m is not None and _is_period1(r)
                    and r.get("actionType") == "period" and r.get("subType") == "start")
    if not starts:
        diag["date_status"] = "no_period1_start_marker"
        return None, diag
    start_dates = {m.astimezone(EASTERN).date().isoformat() for m in starts}
    date = min(starts).astimezone(EASTERN).date().isoformat()
    diag["period1_start_date"] = date
    if first < min(starts):
        diag["earliest_before_period1_start_hours"] = round((min(starts) - first).total_seconds() / 3600, 3)
    period1 = sorted(m for r, m in stamped if m is not None and _is_period1(r))
    median = period1[len(period1) // 2].astimezone(EASTERN).date().isoformat()
    if len(start_dates) > 1:
        diag["date_status"] = "period1_start_markers_disagree"
        return None, diag
    if median != date:
        diag["date_status"] = "period1_events_disagree"
        return None, diag
    diag["date_status"] = "period1_start"
    diag["earliest_time_actual_date"] = first.astimezone(EASTERN).date().isoformat()
    return date, diag


def _int_or_none(value):
    if value is None or str(value).strip() in MISSING:
        return None
    number = Decimal(str(value).strip())
    if number != number.to_integral_value():
        raise ValueError("noninteger value")
    return int(number)


def team_map(records) -> dict[int, str]:
    teams: dict[int, str] = {}
    for record in records:
        tid, code = _int_or_none(record.get("teamId")), record.get("teamTricode")
        if not tid or not code:
            continue
        if teams.get(tid, code) != code:
            raise ValueError("conflicting source team metadata")
        teams[tid] = code
    return teams


def home_away(records) -> tuple[int | None, int | None, str]:
    """Return (home, away, status) from which score column each team's events move."""
    teams = team_map(records)
    if len(teams) != 2:
        return None, None, "not_two_teams"
    votes: dict[str, set[int]] = {"home": set(), "away": set()}
    previous = None
    for record in records:
        home_col, away_col = _int_or_none(record.get("scoreHome")), _int_or_none(record.get("scoreAway"))
        if home_col is None or away_col is None:
            continue
        tid = _int_or_none(record.get("teamId"))
        if previous is not None and tid in teams:
            if home_col > previous[0] and away_col == previous[1]:
                votes["home"].add(tid)
            elif away_col > previous[1] and home_col == previous[0]:
                votes["away"].add(tid)
        previous = (home_col, away_col)
    if len(votes["home"]) != 1 or len(votes["away"]) != 1:
        return None, None, "no_unanimous_side"
    (home,), (away,) = votes["home"], votes["away"]
    if home == away:
        return None, None, "same_team_both_sides"
    return home, away, "resolved"


def pbp_officials(records) -> tuple[str, ...]:
    """Distinct officialId values, ignoring `PBP_CREW_IGNORED_ACTIONS` events."""
    ids = {official_id(r.get("officialId")) for r in records
           if str(r.get("actionType") or "").lower() not in PBP_CREW_IGNORED_ACTIONS}
    ids.discard(None)
    return tuple(sorted(ids, key=int))


def resolve_assignment(rows: list[dict], date: str | None) -> tuple[dict | None, str]:
    """Pick the assignment row for the played date; never guess."""
    if not rows:
        return None, "none"
    matches = [r for r in rows if date is not None and r["game_date"] == date]
    if len(matches) == 1:
        return matches[0], "matched"
    if len(matches) > 1:
        return None, "ambiguous"
    return None, "date_mismatch" if len(rows) == 1 else "ambiguous"


def choose_crew(assignment_rows: list[dict], date: str | None, pbp: tuple[str, ...]) -> dict:
    """Apply the crew rule; returns crew fields plus a status for reporting."""
    row, status = resolve_assignment(assignment_rows, date)
    assigned = row["officials"] if row else ()
    if status == "matched":
        if len(assigned) >= MIN_CREW:
            crew, source, reason = assigned, "assignments", "assignments"
        else:
            crew, source, reason = (), "unknown", "assignments_incomplete"
    elif status == "none":
        if len(pbp) == CREW_SIZE:
            crew, source, reason = pbp, "pbp", "pbp"
        elif len(pbp) < CREW_SIZE:
            crew, source, reason = (), "unknown", "pbp_fewer_than_3"
        else:
            crew, source, reason = (), "unknown", "pbp_more_than_3"
    else:
        crew, source, reason = (), "unknown", f"assignments_{status}"
    return {"crew": crew, "crew_source": source, "reason": reason,
            "assignment_status": status, "assignment_row": row,
            "crew_assignments": tuple(assigned)}


# ---------------------------------------------------------------- inputs

def manifest_entry(manifest: Path, name: str) -> dict:
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise ValueError("source manifest must be a list")
    found = [e for e in entries if isinstance(e, dict) and e.get("file") == name]
    if len(found) != 1:
        raise ValueError(f"{name}: expected exactly one manifest entry, found {len(found)}")
    entry = found[0]
    if not isinstance(entry.get("bytes"), int) or not isinstance(entry.get("sha256"), str):
        raise ValueError(f"{name}: manifest entry lacks bytes/sha256")
    approved = foul_archives.APPROVED_DOWNLOADS.get(name)
    if approved is not None and entry["bytes"] != approved:
        raise ValueError(f"{name}: manifest size {entry['bytes']} differs from approved {approved}")
    if approved is not None and entry.get("url") != foul_archives.archive_url(name):
        raise ValueError(f"{name}: manifest url is not the approved pinned-commit url")
    return entry


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_assignments(root: Path) -> tuple[dict[str, list[dict]], dict]:
    manifest = root / ASSIGNMENTS_DIR / "source_manifest.json"
    entry = manifest_entry(manifest, ASSIGNMENTS_FILE)
    path = safe_path(root / ASSIGNMENTS_DIR / "cache", ASSIGNMENTS_FILE)
    with verified_snapshot(path, entry["bytes"], entry["sha256"]) as snapshot:
        text = snapshot.read().decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    need = {"game_id", "game_date", "season", "home_team_id", "away_team_id",
            *(f"official{i}_code" for i in range(1, 5))}
    if not reader.fieldnames or not need <= set(reader.fieldnames):
        raise ValueError("assignments.csv lacks required columns")
    table: dict[str, list[dict]] = defaultdict(list)
    for raw in reader:
        if None in raw:
            raise ValueError("malformed assignments row")
        month, day, year = raw["game_date"].split("/")
        officials = {i: official_id(raw[f"official{i}_code"]) for i in range(1, 5)}
        table[canonical_game_id(raw["game_id"])].append({
            "game_date": f"{int(year):04d}-{int(month):02d}-{int(day):02d}",
            "season_code": raw["season"].strip(),
            "home_team_id": _int_or_none(raw["home_team_id"]),
            "away_team_id": _int_or_none(raw["away_team_id"]),
            "officials": tuple(sorted({officials[i] for i in CREW_SLOTS if officials[i]}, key=int)),
            "officials_all": tuple(sorted({o for o in officials.values() if o}, key=int)),
        })
    provenance = {"file": ASSIGNMENTS_FILE, "manifest": manifest.relative_to(root).as_posix(),
                  "manifest_sha256": _digest(manifest), "bytes": entry["bytes"],
                  "sha256": entry["sha256"], "url": entry.get("url")}
    return dict(table), provenance


def scan_archive(root: str, name: str) -> dict:
    """Stream one verified archive and return outcome-free per-game summaries."""
    root_path = Path(root)
    spec = foul_archives.ARCHIVES[name]
    manifest = root_path / spec["manifest"]
    entry = manifest_entry(manifest, name)
    path = safe_path(root_path / spec["cache"], name)
    digit = GAME_TYPE_DIGIT[spec["game_type"]]
    games, excluded = [], []
    with verified_snapshot(path, entry["bytes"], entry["sha256"]) as snapshot:
        for gid, records, _rows, _member in archive_games(snapshot):
            if gid[2] != digit or gid[3:5] != spec["season"][2:4]:
                excluded.append({"game_id": gid, "reason": "game_id_type_or_season_mismatch"})
                continue
            date, span = played_date(records)
            home, away, side_status = home_away(records)
            teams = team_map(records)
            games.append({"game_id": gid, "date": date, "span": span,
                          "home": home, "away": away, "side_status": side_status,
                          "tricodes": {str(k): v for k, v in teams.items()},
                          "pbp": pbp_officials(records)})
    return {"archive": name, "season": spec["season"], "game_type": spec["game_type"],
            "manifest": spec["manifest"].as_posix(), "manifest_sha256": _digest(manifest),
            "bytes": entry["bytes"], "sha256": entry["sha256"], "url": entry.get("url"),
            "games": games, "excluded": excluded}


# ---------------------------------------------------------------- assembly

def swap_evidence(assigned: tuple[str, ...], pbp: tuple[str, ...], listed: set[str]) -> tuple[str, str] | None:
    """(assignment id, pbp id) when the sets differ by exactly one id on each side and the pbp id
    is never listed in assignments.csv (a malformed or unknown id, not another known official)."""
    a, p = set(assigned), set(pbp)
    if len(a) != CREW_SIZE or len(p) != CREW_SIZE or len(a - p) != 1 or len(p - a) != 1:
        return None
    (aid,), (pid,) = a - p, p - a
    return (aid, pid) if pid not in listed else None


def assemble(scans: list[dict], assignments: dict[str, list[dict]]) -> tuple[list[dict], dict, dict, dict]:
    """Rows for games.csv plus the crew, home/away and diagnostic reports (and pbp diagnostics).

    The call-derived play-by-play officials go to `diagnostics["pbp_officials"]` only.
    """
    listed = {o for rows in assignments.values() for r in rows for o in r["officials_all"]}
    swaps, unseen, pbp_rows = [], defaultdict(set), []
    rows, seen = [], set()
    agreement = defaultdict(Counter)
    sides = defaultdict(Counter)
    sources = defaultdict(Counter)
    side_disagree, side_unresolved, crew_unknown_ids = [], [], defaultdict(list)
    for scan in sorted(scans, key=lambda s: (s["season"], s["game_type"])):
        cohort = f"{scan['season']}|{scan['game_type']}"
        code = GAME_TYPE_DIGIT[scan["game_type"]] + scan["season"][:4]
        for game in scan["games"]:
            gid = game["game_id"]
            if gid in seen:
                raise ValueError(f"duplicate game across archives: {gid}")
            seen.add(gid)
            candidates = assignments.get(gid, [])
            wrong_season = [r for r in candidates if r["season_code"] != code]
            candidates = [r for r in candidates if r["season_code"] == code]
            sources[cohort]["assignment_rows_other_season"] += len(wrong_season)
            crew = choose_crew(candidates, game["date"], game["pbp"])
            pbp = game["pbp"]
            sources[cohort][crew["crew_source"]] += 1
            sources[cohort][f"reason:{crew['reason']}"] += 1
            if crew["crew_source"] == "unknown":
                crew_unknown_ids[cohort].append({"game_id": gid, "reason": crew["reason"]})
            sources[cohort][f"assignment_status:{crew['assignment_status']}"] += 1
            pbp_rows.append({"game_id": gid, "season": scan["season"], "game_type": scan["game_type"],
                             "crew_pbp": join_ids(pbp) if pbp else "", "n_pbp_officials": len(pbp)})
            for oid in pbp:
                if oid not in listed:
                    unseen[scan["season"]].add(oid)
            # Measure pbp crews against every resolved assignment crew.
            assigned = crew["assignment_row"]["officials"] if crew["assignment_row"] else ()
            swap = swap_evidence(assigned, pbp, listed)
            if swap:
                swaps.append({"game_id": gid, "season": scan["season"], "game_type": scan["game_type"],
                              "assignment_id": swap[0], "pbp_id": swap[1]})
            if len(assigned) >= MIN_CREW:
                a, p = set(assigned), set(pbp)
                for key in (cohort, "overall"):
                    agreement[key]["games_with_assignment_crew"] += 1
                    agreement[key]["pbp_fewer_than_3"] += len(p) < MIN_CREW
                    agreement[key]["pbp_more_than_3"] += len(p) > MIN_CREW
                    if p:
                        agreement[key]["compared"] += 1
                        agreement[key]["exact_equal"] += a == p
                        agreement[key]["pbp_proper_subset"] += p < a
                        agreement[key]["pbp_proper_superset"] += p > a
                        agreement[key]["other_difference"] += not (p <= a or p >= a)
                        all_slots = set(crew["assignment_row"]["officials_all"])
                        agreement[key]["exact_equal_all_slots_1_4"] += all_slots == p
                        agreement[key]["alternate_listed"] += len(all_slots) > len(a)
                        agreement[key]["alternate_in_pbp"] += bool((all_slots - a) & p)
                        if len(p) >= MIN_CREW:
                            agreement[key]["compared_pbp_ge_3"] += 1
                            agreement[key]["exact_equal_pbp_ge_3"] += a == p
                    else:
                        agreement[key]["pbp_empty"] += 1
            # Home/away cross-check against assignments (team ids only).
            pairs = {(r["home_team_id"], r["away_team_id"]) for r in candidates}
            side = sides[cohort]
            side["games"] += 1
            side[game["side_status"]] += 1
            if game["side_status"] != "resolved":
                side_unresolved.append({"game_id": gid, "status": game["side_status"]})
            if not pairs:
                side["no_assignment_row"] += 1
            elif len(pairs) > 1:
                side["assignment_rows_disagree"] += 1
            elif game["side_status"] == "resolved":
                side["compared"] += 1
                if pairs == {(game["home"], game["away"])}:
                    side["agree"] += 1
                else:
                    side["disagree"] += 1
                    side_disagree.append(gid)
            tricodes = game["tricodes"]
            rows.append({
                "game_id": gid, "season": scan["season"], "game_type": scan["game_type"],
                "postseason": int(scan["game_type"] == "playoffs"), "date": game["date"] or "",
                "home_team_id": game["home"] or "", "away_team_id": game["away"] or "",
                "home_tricode": tricodes.get(str(game["home"]), "") if game["home"] else "",
                "away_tricode": tricodes.get(str(game["away"]), "") if game["away"] else "",
                "crew": join_ids(crew["crew"]) if crew["crew"] else "",
                "crew_known": int(bool(crew["crew"])), "crew_source": crew["crew_source"],
                "crew_assignments": join_ids(crew["crew_assignments"]) if crew["crew_assignments"] else "",
                "archive": scan["archive"], "archive_sha256": scan["sha256"],
            })
    for counts in agreement.values():
        counts["exact_agreement_rate"] = (round(counts["exact_equal"] / counts["compared"], 6)
                                          if counts["compared"] else None)
        counts["exact_agreement_rate_pbp_ge_3"] = (
            round(counts["exact_equal_pbp_ge_3"] / counts["compared_pbp_ge_3"], 6)
            if counts["compared_pbp_ge_3"] else None)
    crew_report = {"rule": CREW_RULE, "pbp_ignored_action_types": sorted(PBP_CREW_IGNORED_ACTIONS),
                   "agreement": {k: dict(v) for k, v in sorted(agreement.items())},
                   "crew_sources": {k: dict(sorted(v.items())) for k, v in sorted(sources.items())},
                   "unknown_crew_games": dict(sorted(crew_unknown_ids.items())),
                   "pbp_official_ids_never_in_assignments": {
                       season: sorted(ids, key=int) for season, ids in sorted(unseen.items())},
                   "pbp_id_swap_evidence": sorted(swaps, key=lambda w: w["game_id"])}
    side_report = {"rule": HOME_AWAY_RULE,
                   "by_cohort": {k: dict(v) for k, v in sorted(sides.items())},
                   "disagreements": sorted(side_disagree), "unresolved": side_unresolved}
    games = [g for s in scans for g in s["games"]]
    diagnostics = {"excluded": [dict(e, archive=s["archive"]) for s in scans for e in s["excluded"]],
                   "date_unknown": [{"game_id": g["game_id"], "status": g["span"]["date_status"]}
                                    for g in games if not g["date"]],
                   "date_status_counts": dict(sorted(Counter(g["span"]["date_status"] for g in games).items())),
                   "span_over_6h": sorted(g["game_id"] for g in games
                                          if g["span"]["span_hours"] is not None and g["span"]["span_hours"] > 6),
                   "earliest_time_actual_before_period1_start": sorted(
                       ({"game_id": g["game_id"], "hours": g["span"]["earliest_before_period1_start_hours"]}
                        for g in games if (g["span"]["earliest_before_period1_start_hours"] or 0) > EARLY_STAMP_HOURS),
                       key=lambda d: d["game_id"]),
                   "earliest_time_actual_date_differs": sorted(
                       g["game_id"] for g in games
                       if g["date"] and g["span"].get("earliest_time_actual_date") != g["date"]),
                   "invalid_time_actual_games": sum(1 for g in games if g["span"]["invalid_time_actual"]),
                   "pbp_officials": sorted(pbp_rows, key=lambda r: (r["season"], r["game_type"], r["game_id"]))}
    rows.sort(key=lambda r: (r["season"], r["game_type"], r["game_id"]))
    return rows, crew_report, side_report, diagnostics


def check_columns(columns) -> None:
    lowered = {c.lower() for c in columns}
    if lowered & FORBIDDEN_COLUMNS or list(columns) != COLUMNS:
        raise ValueError("metadata columns must be exactly the outcome-free COLUMNS")


def write_csv(path: Path, rows: list[dict]) -> None:
    check_columns(COLUMNS)
    with path.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            check_columns(row.keys())
            writer.writerow(row)


def write_pbp_diagnostics(path: Path, rows: list[dict]) -> None:
    """Call-derived play-by-play officials per game: build diagnostics only, never published."""
    with path.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=PBP_DIAGNOSTIC_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, payload) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")


def build(root: Path, output: Path, archives: list[str] | None = None, workers: int = 15) -> dict:
    """Build metadata into a new directory; refuse an existing one."""
    if output.exists():
        raise FileExistsError(f"output directory already exists: {output}")
    names = list(archives) if archives else list(foul_archives.ARCHIVES)
    unknown = [n for n in names if n not in foul_archives.ARCHIVES]
    if unknown:
        raise ValueError(f"undeclared archives: {unknown}")
    assignments, assignment_provenance = load_assignments(root)
    with ProcessPoolExecutor(max_workers=max(1, min(workers, len(names))),
                             initializer=foul_guard.install) as pool:
        scans = list(pool.map(functools.partial(foul_guard.call_guarded, scan_archive),
                              [str(root)] * len(names), names))
    rows, crew_report, side_report, diagnostics = assemble(scans, assignments)
    pbp_rows = diagnostics.pop("pbp_officials")
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / "games.csv", rows)
    write_pbp_diagnostics(output / PBP_DIAGNOSTICS_FILE, pbp_rows)
    write_json(output / "crew_agreement.json", crew_report)
    write_json(output / "home_away_check.json", side_report)
    module = Path(__file__)
    receipt = {
        "version": VERSION, "study": foul_archives.STUDY,
        "parser_independent": True,
        "rules": {"date": DATE_RULE, "home_away": HOME_AWAY_RULE, "crew": CREW_RULE},
        "columns": COLUMNS,
        "code": {"foul_metadata.py": _digest(module),
                 "foul_archives.py": _digest(module.with_name("foul_archives.py")),
                 "reconcile.py": _digest(module.with_name("reconcile.py")),
                 "sources.py": _digest(module.with_name("sources.py"))},
        "environment": {"python": sys.version.split()[0], "platform": platform.platform()},
        "inputs": {"archives": [{k: s[k] for k in ("archive", "season", "game_type", "manifest",
                                                   "manifest_sha256", "bytes", "sha256", "url")}
                                | {"games": len(s["games"]), "excluded": len(s["excluded"])}
                                for s in sorted(scans, key=lambda s: (s["season"], s["game_type"]))],
                   "assignments": assignment_provenance},
        "archives_requested": names,
        "archives_not_included": [n for n in foul_archives.ARCHIVES if n not in names],
        "games_written": len(rows),
        "diagnostics": diagnostics,
        "outputs": {name: _digest(output / name)
                    for name in ("games.csv", PBP_DIAGNOSTICS_FILE, "crew_agreement.json", "home_away_check.json")},
        "not_for_publication": [PBP_DIAGNOSTICS_FILE],
    }
    write_json(output / "build_receipt.json", receipt)
    return receipt


def read_crews(games_csv: Path) -> dict[str, dict]:
    """Per game: the primary crew and the assignment crew.

    `crew_known` and `crew_source` only mark the crew feature missing; they are never
    features (`foul_guard.FORBIDDEN_PREDICTORS`). No play-by-play (call-derived) crew is offered.
    """
    with games_csv.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        check_columns(reader.fieldnames or [])
        result = {}
        for row in reader:
            result[row["game_id"]] = {
                "crew": tuple(row["crew"].split("|")) if row["crew"] else (),
                "crew_known": row["crew_known"] == "1",
                "crew_source": row["crew_source"],
                "crew_assignments": tuple(row["crew_assignments"].split("|")) if row["crew_assignments"] else (),
            }
    return result


def main(argv=None) -> None:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--archive", action="append", dest="archives",
                        help="restrict to these declared archives (default: all)")
    parser.add_argument("--workers", type=int, default=15)
    args = parser.parse_args(argv)
    receipt = build(args.root, args.output, args.archives, args.workers)
    print(json.dumps({"games_written": receipt["games_written"],
                      "archives": [a["archive"] for a in receipt["inputs"]["archives"]],
                      "archives_not_included": receipt["archives_not_included"]}, indent=2))


if __name__ == "__main__":
    main()
