"""Independent ESPN schedule acquisition and conservative archive cross-check.

Raw HTTP response bodies are retained, gzip-compressed without modification.
This module never treats archive-derived game identifiers as independent evidence.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import parse_qsl, urlsplit

from whistle_research.sources import canonical_game_id

import requests

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
VERSION = "espn-schedule-crosscheck-v1"
TEAM_NAMES = {'ATL': 'Atlanta Hawks', 'BOS': 'Boston Celtics', 'BKN': 'Brooklyn Nets', 'CHA': 'Charlotte Hornets', 'CHI': 'Chicago Bulls', 'CLE': 'Cleveland Cavaliers', 'DAL': 'Dallas Mavericks', 'DEN': 'Denver Nuggets', 'DET': 'Detroit Pistons', 'GSW': 'Golden State Warriors', 'HOU': 'Houston Rockets', 'IND': 'Indiana Pacers', 'LAC': 'LA Clippers', 'LAL': 'Los Angeles Lakers', 'MEM': 'Memphis Grizzlies', 'MIA': 'Miami Heat', 'MIL': 'Milwaukee Bucks', 'MIN': 'Minnesota Timberwolves', 'NOP': 'New Orleans Pelicans', 'NYK': 'New York Knicks', 'OKC': 'Oklahoma City Thunder', 'ORL': 'Orlando Magic', 'PHI': 'Philadelphia 76ers', 'PHX': 'Phoenix Suns', 'POR': 'Portland Trail Blazers', 'SAC': 'Sacramento Kings', 'SAS': 'San Antonio Spurs', 'TOR': 'Toronto Raptors', 'UTA': 'Utah Jazz', 'WAS': 'Washington Wizards'}
# ESPN labels a season by its end year: (2026, 2) is the 2025-26 regular season.
LEGACY_COHORTS = [(year, 2) for year in range(2021, 2026)] + [(2025, 3)]
COHORTS = sorted(set(LEGACY_COHORTS) | {(2026, 2)} | {(year, 3) for year in range(2021, 2027)})
# The only cohorts the owner approved for download on 2026-12-11 (foul-predictor-v1). The legacy
# cohorts are read from the preserved 2026-11-02 snapshot (manifest sha256 7911aff9...), never
# re-fetched; `acquire` refuses every other cohort.
STUDY_NEW_COHORTS = [c for c in COHORTS if c not in LEGACY_COHORTS]
STUDY_VERSION = "espn-study-metadata-crosscheck-v1"
LEGACY_PROVENANCE = ("Independent ESPN team schedules; all 30 team responses in each of six cohorts verified against "
                     "preserved raw response SHA256s, duplicate events corroborated by both teams, exact regular-season "
                     "per-team totals after explicit Cup championship exclusions. Thirty historical dates are explicitly "
                     "amended through preserved official NBA game-page title/ID/team evidence; original dates and "
                     "correction-source hashes retained. NBA game IDs are mapped through unique "
                     "season/type/America-New_York-date/home/away joins to historical metadata; independent ESPN IDs "
                     "retained. This is a schedule cross-check, not independent possession validation or proof beyond "
                     "the endpoint's coverage. Report manifest SHA256: ")
EXPECTED_TEAM_GAMES = {2021: 72}  # Regular-season games per team; 82 otherwise.
PLAYOFF_SERIES_PER_SEASON = 15
# NBA Stats team IDs, used only to read study metadata that carries IDs instead of tricodes.
NBA_TEAM_IDS = {1610612737: 'ATL', 1610612738: 'BOS', 1610612751: 'BKN', 1610612766: 'CHA', 1610612741: 'CHI', 1610612739: 'CLE', 1610612742: 'DAL', 1610612743: 'DEN', 1610612765: 'DET', 1610612744: 'GSW', 1610612745: 'HOU', 1610612754: 'IND', 1610612746: 'LAC', 1610612747: 'LAL', 1610612763: 'MEM', 1610612748: 'MIA', 1610612749: 'MIL', 1610612750: 'MIN', 1610612740: 'NOP', 1610612752: 'NYK', 1610612760: 'OKC', 1610612753: 'ORL', 1610612755: 'PHI', 1610612756: 'PHX', 1610612757: 'POR', 1610612758: 'SAC', 1610612759: 'SAS', 1610612761: 'TOR', 1610612762: 'UTA', 1610612764: 'WAS'}
ALIASES = {"GS": "GSW", "NY": "NYK", "NO": "NOP", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")


def season_name(year: int) -> str:
    return f"{year-1}-{str(year)[-2:]}"


def game_type_name(kind: int) -> str:
    return "regular_season" if kind == 2 else "playoffs"


def acquire(output: Path, cohorts=None) -> list[dict]:
    """Acquire one teams frame plus 30 bounded responses per cohort, at most two concurrent requests.

    Defaults to, and only accepts, `STUDY_NEW_COHORTS` (the approved downloads).
    """
    cohorts = list(STUDY_NEW_COHORTS if cohorts is None else cohorts)
    if any(c not in COHORTS for c in cohorts):
        raise ValueError("undeclared schedule cohort")
    if any(c not in STUDY_NEW_COHORTS for c in cohorts):
        raise ValueError("cohort not approved for download; read legacy cohorts from the preserved snapshot")
    output.mkdir(parents=True, exist_ok=False)

    def fetch(spec):
        name, url, query = spec
        row = {"file": name + ".json.gz", "url": url, "query": query,
               "retrieved_at": datetime.now(timezone.utc).isoformat()}
        try:
            with requests.get(url, params=query, timeout=(15, 90), stream=True) as response:
                row.update(http_status=response.status_code, response_url=response.url)
                response.raise_for_status()
                body = bytearray()
                for chunk in response.iter_content(65536):
                    body.extend(chunk)
                    if len(body) > 8 * 1024 * 1024:
                        raise ValueError("response exceeds 8 MiB")
                raw = bytes(body)
            row.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            with (output / row["file"]).open("xb") as stream:
                stream.write(gzip.compress(raw, mtime=0))
            row["status"] = "acquired"
        except (requests.RequestException, ValueError) as exc:
            row.update(status="failed", reason=str(exc))
        return row

    teams = fetch(("teams", BASE + "/teams", {"limit": 100}))
    rows = [teams]
    write_json(output / "teams_manifest.json", teams)
    if teams["status"] != "acquired":
        write_json(output / "manifest.json", rows)
        return rows
    data = json.loads(gzip.decompress((output / teams["file"]).read_bytes()))
    ids = [t["team"]["id"] for t in data["sports"][0]["leagues"][0]["teams"]]
    if len(ids) != 30 or len(set(ids)) != 30:
        raise ValueError("expected 30 unique NBA teams")
    specs = [(f"schedule_{year}_{kind}_{team}", f"{BASE}/teams/{team}/schedule",
              {"season": year, "seasontype": kind})
             for year, kind in cohorts for team in sorted(ids, key=int)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for row in pool.map(fetch, specs):
            rows.append(row)
    write_json(output / "manifest.json", rows)
    return rows


def normalize(event: dict, year: int, kind: int) -> dict:
    if event["season"]["year"] != year or event["seasonType"]["type"] != kind:
        raise ValueError("event season/type mismatch")
    competitions = event["competitions"]
    if len(competitions) != 1:
        raise ValueError("expected one competition")
    comp = competitions[0]
    teams = {}
    for competitor in comp["competitors"]:
        code = competitor["team"]["abbreviation"]
        side = competitor["homeAway"]
        if side in teams or side not in {"home", "away"}:
            raise ValueError("invalid home/away teams")
        teams[side] = ALIASES.get(code, code)
    if set(teams) != {"home", "away"} or teams["home"] == teams["away"]:
        raise ValueError("missing/distinct home/away teams required")
    timestamp = datetime.fromisoformat(event["date"].replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError("event date needs timezone")
    status = comp["status"]["type"]
    notes = [n.get("headline", "") for n in comp.get("notes", [])]
    cup = any(n in {"NBA Cup Championship", "NBA In-Season Tournament Championship"} for n in notes)
    final = status.get("completed") is True and status.get("name") == "STATUS_FINAL"
    disposition = "excluded_cup_championship" if cup else "completed" if final else "not_completed"
    return {"espn_event_id": event["id"], "season": season_name(year),
            "game_type": game_type_name(kind),
            "date": timestamp.astimezone(ZoneInfo("America/New_York")).date().isoformat(),
            **teams, "disposition": disposition, "source_status": status,
            "notes": notes}


def match_key(row):
    return tuple(row[k] for k in ("season", "game_type", "date", "home", "away"))


def validate_corrections(path: Path | None, raw_root: Path) -> dict:
    """Require preserved primary NBA title evidence for every date amendment."""
    if path is None:
        return {}
    rows = json.loads(path.read_text())["corrections"]
    result = {}
    for row in rows:
        game_id = row["game_id"]
        if (row["home_name"], row["away_name"]) != (TEAM_NAMES[row["home"]], TEAM_NAMES[row["away"]]):
            raise ValueError("correction team names mismatch")
        if row["historical_date"] == row["date"]:
            raise ValueError("date correction must amend date")
        source = row["source_file"]
        if Path(source).name != source:
            raise ValueError("unsafe correction source path")
        body = (raw_root / source).read_bytes()
        if hashlib.sha256(body).hexdigest() != row["source_sha256"]:
            raise ValueError("correction source hash mismatch")
        expected = row["source_title"] + " (" + row["url"] + ")"
        if expected not in body.decode().splitlines():
            raise ValueError("correction title absent from preserved primary evidence")
        if not re.fullmatch(r"https://www\.nba\.com/game/" + row["away"].lower() + "-vs-" + row["home"].lower() + "-" + game_id + r"(?:/box-score)?", row["url"]):
            raise ValueError("correction NBA ID/team URL mismatch")
        match = re.fullmatch(re.escape(row["away_name"]) + r" vs " + re.escape(row["home_name"]) + r" ([A-Z][a-z]{2} \d{1,2}, \d{4}) (?:Game Summary|Box Scores) \| NBA\.com", row["source_title"])
        if match is None or datetime.strptime(match[1], "%b %d, %Y").date().isoformat() != row["date"]:
            raise ValueError("correction date inconsistent with NBA title")
        if game_id in result:
            raise ValueError("duplicate correction game")
        result[game_id] = row
    return result


def verify_raw(raw_root: Path, cohorts=None) -> dict:
    """Verify preserved ESPN responses and the schedule frame for the requested cohorts.

    Every manifest request must be an approved request for a declared cohort. Only events
    from `cohorts` are kept; each requested cohort needs exactly one response per team.
    """
    cohorts = list(COHORTS if cohorts is None else cohorts)
    if any(c not in COHORTS for c in cohorts):
        raise ValueError("undeclared schedule cohort")
    wanted = set(cohorts)
    manifest_path = raw_root / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    errors, events, occurrences, requests_seen = [], {}, defaultdict(set), Counter()
    teams = None
    for source in manifest:
        try:
            if source["status"] != "acquired" or type(source.get("http_status")) is not int or source["http_status"] != 200:
                raise ValueError("request requires acquired HTTP 200")
            query = source["query"]
            if source["file"] == "teams.json.gz":
                if source["url"] != BASE + "/teams" or query != {"limit": 100}:
                    raise ValueError("unapproved ESPN teams request")
            elif (not re.fullmatch(re.escape(BASE) + r"/teams/[0-9]+/schedule", source["url"])
                  or set(query) != {"season", "seasontype"}
                  or any(type(value) is not int for value in query.values())
                  or (query["season"], query["seasontype"]) not in COHORTS):
                raise ValueError("unapproved ESPN schedule request")
            elif (query["season"], query["seasontype"]) not in wanted:
                continue
            response_url = urlsplit(source["response_url"])
            if (response_url._replace(query="").geturl() != source["url"]
                    or sorted(parse_qsl(response_url.query, strict_parsing=True)) != sorted((key, str(value)) for key, value in query.items())):
                raise ValueError("response URL differs from approved ESPN request; redirects rejected")
            raw = gzip.decompress((raw_root / source["file"]).read_bytes())
            if len(raw) != source["bytes"] or hashlib.sha256(raw).hexdigest() != source["sha256"]:
                raise ValueError("raw response hash mismatch")
            data = json.loads(raw)
            if source["file"] == "teams.json.gz":
                teams = {str(t["team"]["id"]) for t in data["sports"][0]["leagues"][0]["teams"]}
                if len(teams) != 30:
                    raise ValueError("expected 30 teams")
                continue
            year, kind = source["query"]["season"], source["query"]["seasontype"]
            team = str(data["team"]["id"])
            code = data["team"]["abbreviation"]
            code = ALIASES.get(code, code)
            if source["url"] != f"{BASE}/teams/{team}/schedule":
                raise ValueError("requested/returned team mismatch")
            requests_seen[(year, kind, team)] += 1
            if "requestedSeason" in data and (data["requestedSeason"]["year"], data["requestedSeason"]["type"]) != (year, kind):
                raise ValueError("requestedSeason mismatch")
            # Unknown pagination controls fail closed instead of silently truncating.
            if any(data.get(key) for key in ("next", "nextPage", "pagination")):
                raise ValueError("unresolved pagination")
            local_ids = set()
            for event in data["events"]:
                row = normalize(event, year, kind)
                eid = row["espn_event_id"]
                if code not in (row["home"], row["away"]):
                    raise ValueError("response contains unrelated team event")
                if eid in local_ids:
                    raise ValueError("duplicate event within team response")
                local_ids.add(eid)
                if eid in events and events[eid] != row:
                    raise ValueError(f"conflicting duplicate event {eid}")
                events[eid] = row
                occurrences[eid].add(team)
        except (KeyError, ValueError, TypeError, OSError) as exc:
            errors.append({"source": source.get("file"), "reason": str(exc)})
    if teams is None:
        errors.append({"reason": "missing verified team frame"})
        teams = set()
    for year, kind in cohorts:
        for team in teams:
            if requests_seen[(year, kind, team)] != 1:
                errors.append({"year": year, "type": kind, "team": team, "reason": "missing/duplicate team request"})
    for eid, row in events.items():
        if len(occurrences[eid]) != 2:
            errors.append({"espn_event_id": eid, "reason": "event not corroborated by two team responses"})
    completed = [r for r in events.values() if r["disposition"] == "completed"]
    errors.extend(check_frame(completed, cohorts))
    counts = Counter((r["season"], r["game_type"], team) for r in completed for team in (r["home"], r["away"]))
    playoff_series = Counter((r["season"], tuple(sorted((r["home"], r["away"])))) for r in completed if r["game_type"] == "playoffs")
    return {"manifest": manifest, "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            "cohorts": cohorts, "errors": errors, "events": events, "completed": completed,
            "request_count": len(requests_seen), "team_counts": counts, "playoff_series": playoff_series}


def verify_sources(sources) -> dict:
    """Verify several preserved snapshots, each for its own disjoint cohorts, and merge them.

    `sources` is a list of (raw_root, cohorts). Each root is verified exactly as `verify_raw`
    does (its own team frame, one response per team and cohort, raw SHA256s); events from
    different roots never mix because the cohorts are disjoint.
    """
    seen, parts = set(), []
    for raw_root, cohorts in sources:
        cohorts = list(cohorts)
        if seen & set(cohorts):
            raise ValueError("schedule cohorts overlap between raw snapshots")
        seen |= set(cohorts)
        parts.append(verify_raw(Path(raw_root), cohorts))
    events = {}
    for part in parts:
        for eid, row in part["events"].items():
            if eid in events:
                raise ValueError(f"ESPN event {eid} appears in two raw snapshots")
            events[eid] = row
    team_counts, playoff_series = Counter(), Counter()
    for part in parts:
        team_counts.update(part["team_counts"])
        playoff_series.update(part["playoff_series"])
    return {"cohorts": [c for part in parts for c in part["cohorts"]],
            "errors": [e for part in parts for e in part["errors"]], "events": events,
            "completed": [r for part in parts for r in part["completed"]],
            "request_count": sum(part["request_count"] for part in parts),
            "team_counts": team_counts, "playoff_series": playoff_series,
            "sources": [{"cohorts": [list(c) for c in part["cohorts"]], "manifest_sha256": part["manifest_sha256"],
                         "request_count": part["request_count"], "errors": len(part["errors"])} for part in parts]}


def check_frame(completed: list[dict], cohorts) -> list[dict]:
    """Exact per-team regular-season totals and a per-season 15-series playoff bracket."""
    errors = []
    counts = Counter((r["season"], r["game_type"], team) for r in completed for team in (r["home"], r["away"]))
    for year, kind in cohorts:
        season = season_name(year)
        if kind == 2:
            observed = [count for (s, k, _), count in counts.items() if (s, k) == (season, "regular_season")]
            expected = EXPECTED_TEAM_GAMES.get(year, 82)
            if len(observed) != 30 or any(n != expected for n in observed):
                errors.append({"season": season, "reason": "incomplete/unexpected regular-season team totals", "counts": observed})
        else:
            series = Counter(tuple(sorted((r["home"], r["away"]))) for r in completed
                             if (r["season"], r["game_type"]) == (season, "playoffs"))
            if len(series) != PLAYOFF_SERIES_PER_SEASON or any(not 4 <= n <= 7 for n in series.values()):
                errors.append({"season": season, "reason": "incomplete/unexpected playoff series frame",
                               "series": len(series), "games": sorted(series.values())})
    return errors


def cohort_summary(verified: dict) -> list[dict]:
    """Schedule-only counts per cohort (games, not outcomes)."""
    rows = []
    for year, kind in verified["cohorts"]:
        season, game_type = season_name(year), game_type_name(kind)
        rows.append({"season": season, "game_type": game_type,
                     "completed": sum((r["season"], r["game_type"]) == (season, game_type) for r in verified["completed"]),
                     "not_completed": sum((r["season"], r["game_type"]) == (season, game_type) and r["disposition"] == "not_completed" for r in verified["events"].values()),
                     "excluded_cup_championship": sum((r["season"], r["game_type"]) == (season, game_type) and r["disposition"] == "excluded_cup_championship" for r in verified["events"].values())})
    return rows


def compare(raw_root: Path, metadata: Path, correction_path: Path | None = None) -> dict:
    """Legacy (`plan-stage5-v1`) cross-check against cdnnba_*_games.csv for LEGACY_COHORTS only.

    Those metadata files carry outcome columns; the foul-predictor study uses compare_metadata.
    """
    corrections = validate_corrections(correction_path, raw_root)
    used_corrections = set()
    verified = verify_raw(raw_root, LEGACY_COHORTS)
    manifest, completed = verified["manifest"], verified["completed"]
    # Legacy output format (espn-schedule-crosscheck-v1): pooled playoff pairs, original error shape.
    errors = [{"reason": e["reason"]} if "series" in e else e for e in verified["errors"]]
    counts = verified["team_counts"]
    playoff_series = Counter(tuple(sorted((r["home"], r["away"]))) for r in completed if r["game_type"] == "playoffs")
    historical = []
    historical_ids = set()
    metadata_sources = []
    for year, kind in LEGACY_COHORTS:
        name = f"cdnnba_{'po_' if kind == 3 else ''}{year-1}_games.csv"
        path = metadata / name
        raw = path.read_bytes()
        metadata_sources.append({"file": name, "sha256": hashlib.sha256(raw).hexdigest()})
        with path.open(newline="") as stream:
            for row in csv.DictReader(stream):
                game_id = canonical_game_id(row["game_id"])
                if game_id != row["game_id"]:
                    raise ValueError("metadata game ID must use canonical ten-digit format")
                if game_id in historical_ids:
                    raise ValueError(f"duplicate metadata NBA game ID: {game_id}")
                historical_ids.add(game_id)
                correction = corrections.get(row["game_id"])
                historical_date = row["date"]
                if correction:
                    if (correction["historical_date"], correction["home"], correction["away"]) != (row["date"], row["home"], row["away"]):
                        raise ValueError("correction historical identity mismatch")
                    row["date"] = correction["date"]
                    used_corrections.add(row["game_id"])
                historical.append({"historical_date": historical_date, "date_correction": correction, "game_id": row["game_id"], "season": f"{year-1}-{str(year)[-2:]}", "game_type": "regular_season" if kind == 2 else "playoffs", "date": row["date"], "home": row["home"], "away": row["away"]})
    if used_corrections != set(corrections):
        raise ValueError("unused date correction")
    left, right = defaultdict(list), defaultdict(list)
    for row in completed:
        left[match_key(row)].append(row)
    for row in historical:
        right[match_key(row)].append(row)
    matched, unmatched_espn, unmatched_archive = [], [], []
    for key in sorted(left.keys() | right.keys()):
        if len(left[key]) == len(right[key]) == 1:
            matched.append({**right[key][0], "espn_event_id": left[key][0]["espn_event_id"]})
        else:
            unmatched_espn.extend(left[key])
            unmatched_archive.extend(right[key])
    ok = not errors and not unmatched_espn and not unmatched_archive and bool(matched)
    return {"schema_version": VERSION, "status": "exact_independent_crosscheck" if ok else "unverified",
            "raw_manifest_sha256": verified["manifest_sha256"],
            "metadata_sources": metadata_sources, "errors": errors,
            "date_corrections": list(corrections.values()),
            "request_count": verified["request_count"], "completed_count": len(completed),
            "response_manifest": manifest,
            "matched_count": len(matched), "unmatched_espn": unmatched_espn,
            "unmatched_archive": unmatched_archive, "noncompleted_or_excluded": [r for r in verified["events"].values() if r["disposition"] != "completed"],
            "cohort_counts": [{"season": s, "game_type": k, "completed": sum(r["season"] == s and r["game_type"] == k for r in completed), "matched": sum(r["season"] == s and r["game_type"] == k for r in matched)} for s, k in sorted({(r["season"], r["game_type"]) for r in historical})],
            "playoff_series": [{"teams": list(pair), "completed_games": n} for pair, n in sorted(playoff_series.items())],
            "team_completed_counts": [{"season": s, "game_type": k, "team": t, "count": n} for (s, k, t), n in sorted(counts.items())],
            "games": matched}


STUDY_METADATA_COLUMNS = ("game_id", "season", "game_type", "date", "home_team_id", "away_team_id")
GAME_TYPES = {"regular_season", "playoffs"}


def read_study_metadata(path: Path) -> list[dict]:
    """Read only the declared, outcome-free schedule columns of a study metadata CSV."""
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames or []
        missing = [c for c in STUDY_METADATA_COLUMNS if c not in fields]
        if missing:
            raise ValueError(f"study metadata lacks required columns: {missing}")
        tricodes = {"home_tricode", "away_tricode"} <= set(fields)
        rows, seen = [], set()
        for line in reader:
            game_id = canonical_game_id(line["game_id"])
            if game_id != line["game_id"]:
                raise ValueError("metadata game ID must use canonical ten-digit format")
            if game_id in seen:
                raise ValueError(f"duplicate metadata NBA game ID: {game_id}")
            seen.add(game_id)
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", line["date"]):
                raise ValueError(f"metadata date must be ISO YYYY-MM-DD: {game_id}")
            datetime.strptime(line["date"], "%Y-%m-%d")
            teams = {}
            for side in ("home", "away"):
                raw_id = line[f"{side}_team_id"]
                if not re.fullmatch(r"\d+", raw_id) or int(raw_id) not in NBA_TEAM_IDS:
                    raise ValueError(f"unknown NBA team ID {raw_id!r} for {game_id}")
                teams[side] = NBA_TEAM_IDS[int(raw_id)]
                if tricodes:
                    code = line[f"{side}_tricode"]
                    if ALIASES.get(code, code) != teams[side]:
                        raise ValueError(f"team ID/tricode disagreement for {game_id}")
            if teams["home"] == teams["away"]:
                raise ValueError(f"home and away teams must differ: {game_id}")
            rows.append({"game_id": game_id, "season": line["season"], "game_type": line["game_type"],
                         "date": line["date"], **teams})
    return rows


def _unique_pairs(left: list[dict], right: list[dict], key) -> list[tuple[dict, dict]]:
    """Pair rows whose key is unique on both sides; ambiguous keys stay unmatched."""
    a, b = defaultdict(list), defaultdict(list)
    for row in left:
        a[key(row)].append(row)
    for row in right:
        b[key(row)].append(row)
    return [(a[k][0], b[k][0]) for k in sorted(a.keys() & b.keys(), key=repr) if len(a[k]) == len(b[k]) == 1]


def compare_metadata(raw_root: Path, metadata_csv: Path, cohorts=None, legacy_raw: Path | None = None) -> dict:
    """Outcome-free cross-check of verified ESPN schedules against a study metadata CSV.

    With `legacy_raw`, `LEGACY_COHORTS` are verified from that preserved snapshot and
    `STUDY_NEW_COHORTS` from `raw_root` (the documented procedure: no legacy cohort is
    re-fetched). Without it, `cohorts` (default all `COHORTS`) come from `raw_root`.

    Reads only `STUDY_METADATA_COLUMNS` (plus optional home_tricode/away_tricode). Games
    are joined on season, game type, America/New_York date and home/away; leftover games
    are then paired only when unique, first with home/away swapped on the same date, then
    with the same home/away on a different date. Every non-exact pairing is a reported
    disagreement, never a silent correction.
    """
    if legacy_raw is not None:
        if cohorts is not None:
            raise ValueError("give either cohorts or legacy_raw, not both")
        verified = verify_sources([(legacy_raw, LEGACY_COHORTS), (raw_root, STUDY_NEW_COHORTS)])
    else:
        verified = verify_sources([(raw_root, COHORTS if cohorts is None else cohorts)])
    wanted = {(season_name(y), game_type_name(k)) for y, k in verified["cohorts"]}
    metadata_rows = read_study_metadata(metadata_csv)
    outside = Counter((r["season"], r["game_type"]) for r in metadata_rows if (r["season"], r["game_type"]) not in wanted)
    meta = [r for r in metadata_rows if (r["season"], r["game_type"]) in wanted]
    espn = list(verified["completed"])
    matched, date_dis, side_dis = [], [], []

    def take(pairs, bucket, kind):
        used = {id(row) for pair in pairs for row in pair}
        espn[:] = [r for r in espn if id(r) not in used]
        meta[:] = [r for r in meta if id(r) not in used]
        for e, m in pairs:
            game = {"game_id": m["game_id"], "season": m["season"], "game_type": m["game_type"],
                    "date": m["date"], "historical_date": m["date"], "date_correction": None,
                    "espn_event_id": e["espn_event_id"], "home": m["home"], "away": m["away"], "match": kind}
            if kind != "exact":
                game.update(espn_date=e["date"], espn_home=e["home"], espn_away=e["away"])
            if kind == "date_disagreement":
                game["days_difference"] = (datetime.fromisoformat(m["date"]) - datetime.fromisoformat(e["date"])).days
            bucket.append(game)

    take(_unique_pairs(espn, meta, match_key), matched, "exact")
    take(_unique_pairs(espn, meta, lambda r: (r["season"], r["game_type"], r["date"], frozenset((r["home"], r["away"])))),
         side_dis, "home_away_disagreement")
    take(_unique_pairs(espn, meta, lambda r: (r["season"], r["game_type"], r["home"], r["away"])),
         date_dis, "date_disagreement")
    excluded = {match_key(r): r for r in verified["events"].values() if r["disposition"] != "completed"}
    meta_excluded = [{**m, "espn_event_id": excluded[match_key(m)]["espn_event_id"],
                      "espn_disposition": excluded[match_key(m)]["disposition"]}
                     for m in meta if match_key(m) in excluded]
    errors = verified["errors"]
    ok = (not errors and not espn and not meta and not date_dis and not side_dis and not outside and bool(matched))
    all_games = matched + side_dis + date_dis
    cohort_rows = []
    for row in cohort_summary(verified):
        key = (row["season"], row["game_type"])
        n_meta = sum((r["season"], r["game_type"]) == key for r in metadata_rows)
        n_exact = sum((g["season"], g["game_type"]) == key for g in matched)
        cohort_rows.append({**row, "metadata_games": n_meta, "exact_matched": n_exact,
                            "home_away_disagreements": sum((g["season"], g["game_type"]) == key for g in side_dis),
                            "date_disagreements": sum((g["season"], g["game_type"]) == key for g in date_dis),
                            "missing_in_metadata": sum((r["season"], r["game_type"]) == key for r in espn),
                            "missing_in_espn": sum((r["season"], r["game_type"]) == key for r in meta),
                            "exact_agreement_rate": n_exact / max(row["completed"], n_meta) if max(row["completed"], n_meta) else None})
    return {"schema_version": STUDY_VERSION, "status": "exact_independent_crosscheck" if ok else "unverified",
            "raw_sources": verified["sources"],
            "metadata_source": {"file": metadata_csv.name, "sha256": hashlib.sha256(metadata_csv.read_bytes()).hexdigest(),
                                "columns_read": list(STUDY_METADATA_COLUMNS)},
            "cohorts": [list(c) for c in verified["cohorts"]], "errors": errors,
            "request_count": verified["request_count"], "completed_count": len(verified["completed"]),
            "metadata_count": len(metadata_rows), "matched_count": len(matched),
            "cohort_counts": cohort_rows,
            "metadata_outside_cohorts": [{"season": s, "game_type": k, "games": n} for (s, k), n in sorted(outside.items())],
            "missing_in_metadata": sorted(espn, key=match_key), "missing_in_espn": sorted(meta, key=match_key),
            "metadata_matching_excluded_espn": meta_excluded,
            "date_disagreements": date_dis, "home_away_disagreements": side_dis,
            "noncompleted_or_excluded": [r for r in verified["events"].values() if r["disposition"] != "completed"],
            "playoff_series": [{"season": season, "teams": list(pair), "completed_games": n} for (season, pair), n in sorted(verified["playoff_series"].items())],
            "games": sorted(all_games, key=lambda g: (g["season"], g["game_type"], g["date"], g["game_id"]))}


def provenance(report: dict, cohorts: int) -> str:
    """Provenance of a schedule written from a study-metadata comparison."""
    manifests = ", ".join(source["manifest_sha256"] for source in report["raw_sources"])
    return (f"Independent ESPN team schedules; all 30 team responses in each of {cohorts} cohorts verified against preserved raw response SHA256s, "
            "duplicate events corroborated by both teams, exact regular-season per-team totals after explicit Cup championship exclusions, "
            f"and {PLAYOFF_SERIES_PER_SEASON} playoff series of 4-7 games per playoff season. "
            "NBA game IDs are mapped through unique season/type/America-New_York-date/home/away joins to the study metadata CSV "
            "(schedule columns only); independent ESPN IDs retained. "
            "This is a schedule cross-check, not independent possession validation or proof beyond the endpoint's coverage. "
            "Raw manifest SHA256s: " + manifests)


def legacy_provenance(report: dict) -> str:
    """The `plan-stage5-v1` provenance string, verbatim (research/rewrite_completion_2026_11_02)."""
    return LEGACY_PROVENANCE + report["raw_manifest_sha256"]


def _cohort_arg(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{4}):([23])", text)
    if not match:
        raise argparse.ArgumentTypeError("cohort must be YEAR:TYPE, for example 2026:3")
    return int(match[1]), int(match[2])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", required=True, type=Path,
                        help="preserved snapshot (with --study-metadata: the STUDY_NEW_COHORTS snapshot)")
    parser.add_argument("--legacy-raw", type=Path,
                        help="preserved snapshot holding LEGACY_COHORTS; required with --study-metadata")
    parser.add_argument("--cohort", action="append", type=_cohort_arg, dest="cohorts",
                        help="YEAR:TYPE to acquire or verify (repeatable; default: STUDY_NEW_COHORTS)")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--metadata", type=Path, help="legacy directory of cdnnba_*_games.csv (plan-stage5-v1 cohorts only)")
    source.add_argument("--study-metadata", type=Path, help="outcome-free CSV: " + ",".join(STUDY_METADATA_COLUMNS))
    parser.add_argument("--report", type=Path)
    parser.add_argument("--schedule", type=Path)
    parser.add_argument("--acquire", action="store_true")
    parser.add_argument("--corrections", type=Path)
    args = parser.parse_args(argv)
    if (args.metadata or args.study_metadata) and not args.report:
        parser.error("--report is required when comparing")
    if not (args.metadata or args.study_metadata or args.acquire):
        parser.error("give --acquire, --metadata or --study-metadata")
    if args.study_metadata and args.corrections:
        parser.error("--corrections applies only to the legacy --metadata comparison")
    if args.study_metadata and not args.legacy_raw:
        parser.error("--study-metadata needs --legacy-raw: legacy cohorts are read from the preserved snapshot, never re-fetched")
    if (args.metadata or args.study_metadata) and args.cohorts:
        parser.error("--cohort applies only to --acquire and verification")
    if args.metadata and args.legacy_raw:
        parser.error("--legacy-raw applies only to --study-metadata")
    if args.acquire:
        acquire(args.raw, args.cohorts)
    if not (args.metadata or args.study_metadata):
        verified = verify_raw(args.raw, args.cohorts or STUDY_NEW_COHORTS)
        print(json.dumps({"status": "verified" if not verified["errors"] else "unverified",
                          "request_count": verified["request_count"], "errors": len(verified["errors"]),
                          "cohort_counts": cohort_summary(verified)}))
        return 0 if not verified["errors"] else 1
    if args.study_metadata:
        report = compare_metadata(args.raw, args.study_metadata, legacy_raw=args.legacy_raw)
        games = [{k: g[k] for k in ("game_id", "season", "game_type", "date", "historical_date", "date_correction", "espn_event_id", "home", "away")}
                 for g in report["games"]]
        text = provenance(report, len(report["cohorts"]))
    else:
        report = compare(args.raw, args.metadata, args.corrections)
        games, text = report["games"], legacy_provenance(report)
    write_json(args.report, report)
    if args.schedule and report["status"] == "exact_independent_crosscheck":
        write_json(args.schedule, {"provenance": text, "games": games})
    print(json.dumps({k: report[k] for k in ("status", "request_count", "completed_count", "matched_count", "cohort_counts")}))
    return 0 if report["status"] == "exact_independent_crosscheck" else 1


if __name__ == "__main__":
    raise SystemExit(main())
