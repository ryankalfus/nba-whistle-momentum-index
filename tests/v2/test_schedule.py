"""Offline independent-schedule fail-closed tests."""
import gzip
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode

import pytest

from whistle_research.schedule import BASE, compare, normalize


def event(eid="1", date="2024-10-24T02:30Z", status="STATUS_FINAL", notes=None):
    return {"id": eid, "date": date, "season": {"year": 2025},
            "seasonType": {"type": 2}, "competitions": [{
                "competitors": [{"homeAway": "home", "team": {"abbreviation": "GS"}},
                                {"homeAway": "away", "team": {"abbreviation": "NY"}}],
                "status": {"type": {"name": status, "completed": status == "STATUS_FINAL"}},
                "notes": notes or []}]}


def test_timezone_and_team_aliases():
    row = normalize(event(), 2025, 2)
    assert (row["date"], row["home"], row["away"]) == ("2024-10-23", "GSW", "NYK")


def test_postponed_and_explicit_cup_final():
    assert normalize(event(status="STATUS_POSTPONED"), 2025, 2)["disposition"] == "not_completed"
    assert normalize(event(notes=[{"headline": "NBA Cup Championship"}]), 2025, 2)["disposition"] == "excluded_cup_championship"
    assert normalize(event(notes=[{"headline": "NBA In-Season Tournament Championship"}]), 2025, 2)["disposition"] == "excluded_cup_championship"
    assert normalize(event(notes=[{"headline": "NBA Cup Group Play"}]), 2025, 2)["disposition"] == "completed"


def test_wrong_season_and_ambiguous_teams():
    with pytest.raises(ValueError, match="season/type"):
        normalize(event(), 2024, 2)
    row = event()
    row["competitions"][0]["competitors"][1]["homeAway"] = "home"
    with pytest.raises(ValueError, match="home/away"):
        normalize(row, 2025, 2)


def fixture(tmp_path, responses):
    raw = tmp_path / "raw"
    raw.mkdir()
    metadata = tmp_path / "metadata"
    metadata.mkdir()
    for year in range(2020, 2025):
        (metadata / f"cdnnba_{year}_games.csv").write_text("game_id,date,home,away\n" + ("0022400001,2024-10-23,GSW,NYK\n0022400002,2024-10-24,LAL,BOS\n" if year == 2024 else ""))
    (metadata / "cdnnba_po_2024_games.csv").write_text("game_id,date,home,away\n")
    manifest = []
    for name, data, query, url in responses:
        body = json.dumps(data).encode()
        (raw / name).write_bytes(gzip.compress(body))
        manifest.append({"file": name, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "query": query, "url": url, "status": "acquired", "http_status": 200, "response_url": url + "?" + urlencode(query)})
    (raw / "manifest.json").write_text(json.dumps(manifest))
    return raw, metadata


def response(team, events):
    return (f"team{team}.json.gz", {"team": {"id": team, "abbreviation": "GS" if team == "1" else "NY"}, "events": events}, {"season": 2025, "seasontype": 2}, f"{BASE}/teams/{team}/schedule")


def test_missing_requests_and_unmatched_both_sides(tmp_path):
    extra = event("2", "2024-10-25T02:30Z")
    teams = ("teams.json.gz", {"sports": [{"leagues": [{"teams": [{"team": {"id": str(i)}} for i in range(1, 31)]}]}]}, {"limit": 100}, BASE + "/teams")
    raw, metadata = fixture(tmp_path, [teams, response("1", [event(), extra])])
    result = compare(raw, metadata)
    assert result["status"] == "unverified"
    assert any(e["reason"] == "missing/duplicate team request" for e in result["errors"])
    assert len(result["unmatched_archive"]) == len(result["unmatched_espn"]) == 1
    assert result["matched_count"] == 1


def test_conflicting_duplicates(tmp_path):
    raw, metadata = fixture(tmp_path, [response("1", [event()]), response("2", [event(date="2024-10-25T02:30Z")])])
    result = compare(raw, metadata)
    assert result["status"] == "unverified"
    assert any("conflicting duplicate" in e["reason"] for e in result["errors"])


def test_hash_mutation_and_unresolved_pagination(tmp_path):
    row = response("1", [event()])
    row[1]["pagination"] = {"next": "unknown"}
    raw, metadata = fixture(tmp_path, [row])
    assert any("pagination" in e["reason"] for e in compare(raw, metadata)["errors"])
    (raw / "team1.json.gz").write_bytes(gzip.compress(b"{}"))
    assert any("hash mismatch" in e["reason"] for e in compare(raw, metadata)["errors"])


def test_primary_date_correction_requires_id_teams_date_and_hash(tmp_path):
    from whistle_research.schedule import validate_corrections
    title = "New York Knicks vs Golden State Warriors Oct 23, 2024 Game Summary | NBA.com"
    url = "https://www.nba.com/game/nyk-vs-gsw-0022400001"
    source = tmp_path / "nba_web.txt"
    body = (title + " (" + url + ")\n").encode()
    source.write_bytes(body)
    row = {"game_id": "0022400001", "home": "GSW", "away": "NYK", "home_name": "Golden State Warriors", "away_name": "New York Knicks", "date": "2024-10-23", "historical_date": "2024-10-22", "source_file": source.name, "source_title": title, "url": url, "source_sha256": hashlib.sha256(body).hexdigest()}
    path = tmp_path / "corrections.json"

    def save():
        path.write_text(json.dumps({"corrections": [row]}))

    save()
    assert validate_corrections(path, tmp_path)["0022400001"]["date"] == "2024-10-23"
    row["date"] = "2024-10-24"
    save()
    with pytest.raises(ValueError, match="date inconsistent"):
        validate_corrections(path, tmp_path)
    row["date"] = "2024-10-23"
    row["home_name"] = "Los Angeles Lakers"
    save()
    with pytest.raises(ValueError, match="team names"):
        validate_corrections(path, tmp_path)
    row["home_name"] = "Golden State Warriors"
    row["game_id"] = "0022400002"
    save()
    with pytest.raises(ValueError, match="ID/team URL"):
        validate_corrections(path, tmp_path)
    row["game_id"] = "0022400001"
    save()
    source.write_bytes(b"mutated")
    with pytest.raises(ValueError, match="hash mismatch"):
        validate_corrections(path, tmp_path)


@pytest.mark.parametrize('field,value', [
    ('http_status', 403),
    ('http_status', '200'),
    ('response_url', 'https://example.invalid/untrusted'),
    ('response_url', BASE + '/teams/1/schedule?season=2024&seasontype=2'),
    ('response_url', BASE + '/teams/1/schedule?season=2025&seasontype=2&season=2025'),
    ('url', 'https://example.invalid/teams/1/schedule'),
])
def test_manifest_rejects_failed_or_redirected_source_identity(tmp_path, field, value):
    raw, metadata = fixture(tmp_path, [response('1', [event()])])
    path = raw / 'manifest.json'
    manifest = json.loads(path.read_text())
    manifest[0][field] = value
    path.write_text(json.dumps(manifest))
    result = compare(raw, metadata)
    assert result['status'] == 'unverified'
    assert result['completed_count'] == 0
    assert result['errors'][0]['source'] == 'team1.json.gz'


@pytest.mark.parametrize('game_id', ['224000001', '-002240001', '00224000.1', 'not-a-game'])
def test_metadata_requires_canonical_nba_game_ids(tmp_path, game_id):
    raw, metadata = fixture(tmp_path, [])
    path = metadata / 'cdnnba_2024_games.csv'
    path.write_text(path.read_text().replace('0022400001', game_id))
    with pytest.raises(ValueError, match='game ID'):
        compare(raw, metadata)


def test_duplicate_nba_id_across_different_metadata_cohorts_rejected(tmp_path):
    raw, metadata = fixture(tmp_path, [])
    (metadata / 'cdnnba_2021_games.csv').write_text('game_id,date,home,away\n0022400001,2021-10-25,LAL,BOS\n')
    with pytest.raises(ValueError, match='duplicate metadata NBA game ID'):
        compare(raw, metadata)


# ---- foul-predictor-v1 cohorts, per-season playoff frame, outcome-free study comparison ----

from whistle_research import schedule as sched  # noqa: E402

CODES = sorted(sched.TEAM_NAMES)
IDS_BY_CODE = {code: nba_id for nba_id, code in sched.NBA_TEAM_IDS.items()}


def ev(eid, day, home, away, year=2026, kind=3, notes=None):
    return {"id": str(eid), "date": f"{day}T23:00Z", "season": {"year": year}, "seasonType": {"type": kind},
            "competitions": [{"competitors": [{"homeAway": "home", "team": {"abbreviation": home}},
                                              {"homeAway": "away", "team": {"abbreviation": away}}],
                              "status": {"type": {"name": "STATUS_FINAL", "completed": True}},
                              "notes": notes or []}]}


def write_raw(tmp_path, responses, with_teams=True, team_count=30, name="raw"):
    raw = tmp_path / name
    raw.mkdir()
    rows = []
    if with_teams:
        teams = {"sports": [{"leagues": [{"teams": [{"team": {"id": str(i)}} for i in range(1, team_count + 1)]}]}]}
        responses = [("teams.json.gz", teams, {"limit": 100}, BASE + "/teams")] + list(responses)
    for name, data, query, url in responses:
        body = json.dumps(data).encode()
        (raw / name).write_bytes(gzip.compress(body))
        rows.append({"file": name, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "query": query,
                     "url": url, "status": "acquired", "http_status": 200, "response_url": url + "?" + urlencode(query)})
    (raw / "manifest.json").write_text(json.dumps(rows))
    return raw


def team_responses(events, year, kind):
    """One response per team (team id = index+1 in CODES) holding that team's events."""
    out = []
    for index, code in enumerate(CODES):
        mine = [e for e in events if code in {c["team"]["abbreviation"] for c in e["competitions"][0]["competitors"]}]
        team = str(index + 1)
        out.append((f"schedule_{year}_{kind}_{team}.json.gz", {"team": {"id": team, "abbreviation": code}, "events": mine},
                    {"season": year, "seasontype": kind}, f"{BASE}/teams/{team}/schedule"))
    return out


def playoff_events(year, games_per_series=4, start=0):
    events, eid = [], start
    for j in range(15):
        home, away = CODES[2 * j], CODES[2 * j + 1]
        for g in range(games_per_series):
            eid += 1
            events.append(ev(eid, f"{year}-04-{10 + 2 * g + (j % 2):02d}", home if g % 2 == 0 else away, away if g % 2 == 0 else home, year, 3))
    return events


def completed_row(season, game_type, home, away, day):
    return {"season": season, "game_type": game_type, "home": home, "away": away, "date": day, "disposition": "completed"}


def test_new_cohorts_declared_and_legacy_kept():
    for cohort in [(2026, 2), (2026, 3), (2021, 3), (2022, 3), (2023, 3), (2024, 3), (2025, 3)]:
        assert cohort in sched.COHORTS
    assert sched.LEGACY_COHORTS == [(y, 2) for y in range(2021, 2026)] + [(2025, 3)]
    assert set(sched.LEGACY_COHORTS) <= set(sched.COHORTS) and len(sched.COHORTS) == 12
    assert len(sched.NBA_TEAM_IDS) == 30 and set(sched.NBA_TEAM_IDS.values()) == set(sched.TEAM_NAMES)
    with pytest.raises(ValueError, match="undeclared"):
        sched.acquire(Path("unused-never-created"), [(2027, 2)])
    assert not Path("unused-never-created").exists()


def test_acquire_only_the_approved_new_cohorts():
    """Owner approval 2026-12-11: season 2026 types 2/3 and 2021-2024 type 3 (plus /teams); nothing else."""
    assert sched.STUDY_NEW_COHORTS == [(2021, 3), (2022, 3), (2023, 3), (2024, 3), (2026, 2), (2026, 3)]
    assert not set(sched.STUDY_NEW_COHORTS) & set(sched.LEGACY_COHORTS)
    assert sorted(sched.STUDY_NEW_COHORTS + sched.LEGACY_COHORTS) == sched.COHORTS
    for legacy in sched.LEGACY_COHORTS:
        with pytest.raises(ValueError, match="not approved for download"):
            sched.acquire(Path("unused-never-created"), [legacy])
    assert not Path("unused-never-created").exists()
    import inspect
    assert "STUDY_NEW_COHORTS if cohorts is None" in inspect.getsource(sched.acquire)


def test_cup_final_2025_26_excluded_and_2026_seasons_labelled():
    row = normalize(ev(9, "2025-12-16", "NY", "SA", 2026, 2, [{"headline": "NBA Cup Championship"}]), 2026, 2)
    assert (row["season"], row["game_type"], row["disposition"]) == ("2025-26", "regular_season", "excluded_cup_championship")
    assert (row["home"], row["away"]) == ("NYK", "SAS")
    assert normalize(ev(10, "2026-05-01", "BOS", "MIA"), 2026, 3)["game_type"] == "playoffs"


def regular_season(season, games_per_team):
    rows = []
    for g in range(games_per_team):
        for j in range(15):
            rows.append(completed_row(season, "regular_season", CODES[2 * j], CODES[2 * j + 1], f"d{g}"))
    return rows


def test_regular_season_totals_82_for_2026_and_72_for_2021():
    assert sched.check_frame(regular_season("2025-26", 82), [(2026, 2)]) == []
    assert sched.check_frame(regular_season("2020-21", 72), [(2021, 2)]) == []
    errors = sched.check_frame(regular_season("2025-26", 72), [(2026, 2)])
    assert errors and errors[0]["season"] == "2025-26"


def series_rows(season, pairs, games):
    return [completed_row(season, "playoffs", a, b, f"g{g}") for a, b in pairs for g in range(games)]


def test_playoff_frame_is_keyed_per_season_with_pair_meeting_twice():
    pairs = [(CODES[2 * j], CODES[2 * j + 1]) for j in range(15)]
    # The same 15 pairs (so every pair meets in both seasons), 4 games each per season.
    rows = series_rows("2020-21", pairs, 4) + series_rows("2021-22", pairs, 4)
    assert sched.check_frame(rows, [(2021, 3), (2022, 3)]) == []
    # Pooled counting would see 8-game series; also a missing season must fail on its own.
    errors = sched.check_frame(series_rows("2020-21", pairs, 4), [(2021, 3), (2022, 3)])
    assert [e["season"] for e in errors] == ["2021-22"]
    errors = sched.check_frame(rows + series_rows("2021-22", pairs[:1], 4), [(2021, 3), (2022, 3)])
    assert [e["season"] for e in errors] == ["2021-22"]
    errors = sched.check_frame(series_rows("2020-21", pairs[:14], 4), [(2021, 3)])
    assert errors[0]["series"] == 14


def test_verify_raw_full_playoff_cohort_and_legacy_filtering(tmp_path):
    events = playoff_events(2026)
    raw = write_raw(tmp_path, team_responses(events, 2026, 3), team_count=30)
    verified = sched.verify_raw(raw, [(2026, 3)])
    assert verified["errors"] == []
    assert sched.cohort_summary(verified) == [{"season": "2025-26", "game_type": "playoffs", "completed": 60,
                                              "not_completed": 0, "excluded_cup_championship": 0}]
    # A legacy-only check ignores the new cohort's responses but still demands its own requests.
    legacy = sched.verify_raw(raw, sched.LEGACY_COHORTS)
    assert legacy["completed"] == [] and any(e.get("reason") == "missing/duplicate team request" for e in legacy["errors"])


def test_verify_raw_rejects_undeclared_cohort_requests(tmp_path):
    raw = write_raw(tmp_path, [("x.json.gz", {"team": {"id": "1", "abbreviation": "ATL"}, "events": []},
                                {"season": 2027, "seasontype": 2}, f"{BASE}/teams/1/schedule")])
    assert any("unapproved" in e.get("reason", "") for e in sched.verify_raw(raw, [(2026, 3)])["errors"])


def metadata_csv(path, rows, extra=True, tricodes=False):
    header = list(sched.STUDY_METADATA_COLUMNS) + (["home_tricode", "away_tricode"] if tricodes else []) + (["secret_outcome"] if extra else [])
    lines = [",".join(header)]
    for game_id, season, game_type, day, home, away in rows:
        cells = [game_id, season, game_type, day, str(IDS_BY_CODE[home]), str(IDS_BY_CODE[away])]
        cells += [home, away] if tricodes else []
        cells += ["SECRET-OUTCOME-VALUE"] if extra else []
        lines.append(",".join(cells))
    path.write_text("\n".join(lines) + "\n")
    return path


def test_compare_metadata_reports_missing_date_and_home_away_disagreements(tmp_path):
    events = [ev(1, "2024-10-23", "GS", "NY", 2025, 2), ev(2, "2024-11-10", "GS", "NY", 2025, 2),
              ev(3, "2024-11-01", "NY", "GS", 2025, 2), ev(4, "2024-12-01", "NY", "GS", 2025, 2)]
    responses = [(f"t{t}.json.gz", {"team": {"id": t, "abbreviation": code}, "events": events},
                  {"season": 2025, "seasontype": 2}, f"{BASE}/teams/{t}/schedule") for t, code in (("1", "GS"), ("2", "NY"))]
    raw = write_raw(tmp_path, responses)
    meta = metadata_csv(tmp_path / "meta.csv", [
        ("0022400001", "2024-25", "regular_season", "2024-10-23", "GSW", "NYK"),
        ("0022400002", "2024-25", "regular_season", "2024-11-11", "GSW", "NYK"),
        ("0022400003", "2024-25", "regular_season", "2024-11-01", "GSW", "NYK"),
        ("0022400005", "2024-25", "regular_season", "2024-12-05", "LAL", "BOS"),
        ("0042400101", "2024-25", "playoffs", "2025-04-20", "LAL", "BOS")])
    report = sched.compare_metadata(raw, meta, [(2025, 2)])
    assert report["status"] == "unverified"
    assert report["matched_count"] == 1 and report["games"][0]["match"] == "exact"
    assert [(g["game_id"], g["days_difference"]) for g in report["date_disagreements"]] == [("0022400002", 1)]
    assert [(g["game_id"], g["espn_home"]) for g in report["home_away_disagreements"]] == [("0022400003", "NYK")]
    assert [r["espn_event_id"] for r in report["missing_in_metadata"]] == ["4"]
    assert [r["game_id"] for r in report["missing_in_espn"]] == ["0022400005"]
    assert report["metadata_outside_cohorts"] == [{"season": "2024-25", "game_type": "playoffs", "games": 1}]
    cohort = report["cohort_counts"][0]
    assert (cohort["completed"], cohort["metadata_games"], cohort["exact_matched"], cohort["missing_in_espn"]) == (4, 4, 1, 1)
    assert "SECRET-OUTCOME-VALUE" not in json.dumps(report)


def test_compare_metadata_exact_and_cli_schedule(tmp_path):
    events = playoff_events(2026)
    raw = write_raw(tmp_path, team_responses(events, 2026, 3))
    rows = []
    for index, e in enumerate(events):
        side = {c["homeAway"]: c["team"]["abbreviation"] for c in e["competitions"][0]["competitors"]}
        rows.append((f"00425{index:05d}", "2025-26", "playoffs", normalize(e, 2026, 3)["date"], side["home"], side["away"]))
    meta = metadata_csv(tmp_path / "meta.csv", rows, tricodes=True)
    report = sched.compare_metadata(raw, meta, [(2026, 3)])
    assert report["status"] == "exact_independent_crosscheck" and report["matched_count"] == 60
    assert report["schema_version"] == sched.STUDY_VERSION != sched.VERSION
    assert report["cohort_counts"][0]["exact_agreement_rate"] == 1.0
    # The CLI checks every declared cohort (legacy cohorts from --legacy-raw), so the single-cohort
    # fixture is unverified there, and it never writes a schedule from an unverified report.
    legacy = write_raw(tmp_path, [], name="legacy")
    out, schedule = tmp_path / "report.json", tmp_path / "schedule.json"
    assert sched.main(["--raw", str(raw), "--legacy-raw", str(legacy), "--study-metadata", str(meta),
                       "--report", str(out), "--schedule", str(schedule)]) == 1
    assert out.exists() and not schedule.exists()
    # Without --legacy-raw the CLI refuses: legacy cohorts are never re-fetched into --raw.
    with pytest.raises(SystemExit):
        sched.main(["--raw", str(raw), "--study-metadata", str(meta), "--report", str(tmp_path / "r2.json")])
    assert not (tmp_path / "r2.json").exists()


def test_compare_metadata_reads_legacy_cohorts_from_their_own_snapshot(tmp_path):
    legacy_events, new_events = playoff_events(2025), playoff_events(2026, start=1000)
    legacy = write_raw(tmp_path, team_responses(legacy_events, 2025, 3), name="legacy")
    # The new snapshot also holds an (unread) legacy-cohort response; it must be ignored, not merged.
    stray = [("schedule_2025_3_1.json.gz", {"team": {"id": "1", "abbreviation": CODES[0]}, "events": legacy_events[:1]},
              {"season": 2025, "seasontype": 3}, f"{BASE}/teams/1/schedule")]
    new = write_raw(tmp_path, team_responses(new_events, 2026, 3) + stray, name="new")
    rows = []
    for year, events in ((2025, legacy_events), (2026, new_events)):
        for index, e in enumerate(events):
            side = {c["homeAway"]: c["team"]["abbreviation"] for c in e["competitions"][0]["competitors"]}
            rows.append((f"004{year % 100 - 1:02d}{index:05d}", sched.season_name(year), "playoffs",
                         normalize(e, year, 3)["date"], side["home"], side["away"]))
    meta = metadata_csv(tmp_path / "meta.csv", rows)
    report = sched.compare_metadata(new, meta, legacy_raw=legacy)
    assert report["matched_count"] == 120 and not report["missing_in_metadata"] and not report["missing_in_espn"]
    assert [s["cohorts"] for s in report["raw_sources"]] == [[list(c) for c in sched.LEGACY_COHORTS],
                                                             [list(c) for c in sched.STUDY_NEW_COHORTS]]
    # Only the fixture's own playoff cohorts exist, so the other cohorts' team requests are reported missing.
    assert {e.get("reason") for e in report["errors"]} >= {"missing/duplicate team request"}
    assert report["status"] == "unverified"
    with pytest.raises(ValueError, match="either"):
        sched.compare_metadata(new, meta, [(2026, 3)], legacy_raw=legacy)
    with pytest.raises(ValueError, match="overlap"):
        sched.verify_sources([(legacy, [(2025, 3)]), (new, [(2025, 3)])])


def test_legacy_provenance_is_the_committed_string_verbatim():
    """`plan-stage5-v1` artifacts must stay reproducible byte for byte (reads only the provenance key)."""
    stored = json.loads((Path(__file__).resolve().parents[2] / "research" / "rewrite_completion_2026_11_02"
                         / "schedule_expected.json").read_text())["provenance"]
    sha = stored.rsplit(" ", 1)[-1]
    assert sched.legacy_provenance({"raw_manifest_sha256": sha}) == stored


@pytest.mark.parametrize("mutation,match", [
    ("drop_column", "required columns"), ("unknown_team", "unknown NBA team ID"),
    ("tricode", "tricode disagreement"), ("duplicate", "duplicate metadata"), ("bad_date", "ISO"),
])
def test_study_metadata_fails_closed(tmp_path, mutation, match):
    path = metadata_csv(tmp_path / "m.csv", [("0022400001", "2024-25", "regular_season", "2024-10-23", "GSW", "NYK")], tricodes=True)
    text = path.read_text()
    if mutation == "drop_column":
        text = text.replace("away_team_id", "away_id")
    elif mutation == "unknown_team":
        text = text.replace(str(IDS_BY_CODE["GSW"]), "1610612999")
    elif mutation == "tricode":
        text = text.replace(",GSW,NYK,", ",LAL,NYK,")
    elif mutation == "duplicate":
        text += text.splitlines()[1] + "\n"
    else:
        text = text.replace("2024-10-23", "10/23/2024")
    path.write_text(text)
    with pytest.raises(ValueError, match=match):
        sched.read_study_metadata(path)


def test_legacy_compare_ignores_new_cohort_responses(tmp_path):
    raw, metadata = fixture(tmp_path, [response("1", [event()]),
                                       ("po.json.gz", {"team": {"id": "1", "abbreviation": "GS"}, "events": [ev(7, "2026-05-01", "GS", "NY")]},
                                        {"season": 2026, "seasontype": 3}, f"{BASE}/teams/1/schedule")])
    result = compare(raw, metadata)
    assert result["completed_count"] == 1 and result["matched_count"] == 1
    assert not any(e.get("source") == "po.json.gz" for e in result["errors"])
    assert result["schema_version"] == sched.VERSION == "espn-schedule-crosscheck-v1"


def test_legacy_compare_keeps_the_v1_playoff_series_and_error_shape(tmp_path):
    playoff = ev(5, "2025-04-20", "GS", "NY", 2025, 3)
    raw, metadata = fixture(tmp_path, [
        ("po1.json.gz", {"team": {"id": "1", "abbreviation": "GS"}, "events": [playoff]},
         {"season": 2025, "seasontype": 3}, f"{BASE}/teams/1/schedule"),
        ("po2.json.gz", {"team": {"id": "2", "abbreviation": "NY"}, "events": [playoff]},
         {"season": 2025, "seasontype": 3}, f"{BASE}/teams/2/schedule")])
    result = compare(raw, metadata)
    assert result["playoff_series"] == [{"teams": ["GSW", "NYK"], "completed_games": 1}]
    assert {"reason": "incomplete/unexpected playoff series frame"} in result["errors"]
    assert not any("series" in e for e in result["errors"])
