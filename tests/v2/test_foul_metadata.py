"""Offline synthetic tests for outcome-free game metadata (foul-metadata-v1)."""
import csv
import hashlib
import io
import json
import tarfile

import pytest

from whistle_research import foul_archives, foul_metadata as fm


def assignment(date, officials=("1", "2", "3"), home=10, away=20, season="22020"):
    return {"game_date": date, "season_code": season, "home_team_id": home,
            "away_team_id": away, "officials": tuple(officials),
            "officials_all": tuple(officials)}


def test_assignments_preferred_over_pbp():
    out = fm.choose_crew([assignment("2021-01-02")], "2021-01-02", ("1", "2", "9"))
    assert out["crew"] == ("1", "2", "3") and out["crew_source"] == "assignments"
    assert out["crew_assignments"] == ("1", "2", "3")


def test_pbp_fallback_only_without_assignment_row_and_exactly_three():
    out = fm.choose_crew([], "2021-01-02", ("5", "6", "7"))
    assert out["crew"] == ("5", "6", "7") and out["crew_source"] == "pbp"
    # A fourth play-by-play official (the alternate entered mid-game): the starting three are unknown.
    more = fm.choose_crew([], "2021-01-02", ("5", "6", "7", "8"))
    assert more["crew"] == () and more["crew_source"] == "unknown" and more["reason"] == "pbp_more_than_3"


def test_fewer_than_three_is_unknown_never_partial():
    out = fm.choose_crew([], "2021-01-02", ("5", "6"))
    assert out["crew"] == () and out["crew_source"] == "unknown"
    incomplete = fm.choose_crew([assignment("2021-01-02", ("1", "2"))], "2021-01-02", ("1", "2", "3"))
    assert incomplete["crew"] == () and incomplete["crew_source"] == "unknown"


def test_duplicate_assignment_rows_disambiguated_by_played_date():
    rows = [assignment("2021-01-10", ("1", "2", "3")), assignment("2021-03-21", ("4", "5", "6"))]
    out = fm.choose_crew(rows, "2021-03-21", ())
    assert out["crew"] == ("4", "5", "6") and out["assignment_status"] == "matched"


def test_ambiguous_or_mismatched_assignment_is_unknown():
    rows = [assignment("2021-01-10", ("1", "2", "3")), assignment("2021-01-10", ("4", "5", "6"))]
    out = fm.choose_crew(rows, "2021-01-10", ("7", "8", "9"))
    assert out["crew"] == () and out["crew_source"] == "unknown"
    assert out["reason"] == "assignments_ambiguous"
    neither = fm.choose_crew(rows[:1] + [assignment("2021-02-01")], "2021-03-01", ("7", "8", "9"))
    assert neither["crew_source"] == "unknown"
    single = fm.choose_crew([assignment("2021-01-10")], "2021-01-11", ("7", "8", "9"))
    assert single["crew_source"] == "unknown" and single["reason"] == "assignments_date_mismatch"
    undated = fm.choose_crew([assignment("2021-01-10")], None, ("7", "8", "9"))
    assert undated["crew_source"] == "unknown"


def tip(time):
    return {"timeActual": time, "actionType": "period", "subType": "start", "period": "1"}


def test_date_from_period1_start_across_midnight_utc():
    # 7:30 pm ET tip on Jan 2 is 00:30Z on Jan 3; rows are out of order.
    records = [{"timeActual": "2021-01-03T02:10:00.4Z", "period": "2"},
               tip("2021-01-03T00:30:00Z"), {"timeActual": None, "period": "1"}]
    date, diag = fm.played_date(records)
    assert date == "2021-01-02" and diag["period1_start_date"] == "2021-01-02"
    assert diag["date_status"] == "period1_start"
    # A daylight-saving date: 23:30Z on 2021-04-01 is 7:30 pm EDT the same day.
    assert fm.played_date([tip("2021-04-01T23:30:00Z")])[0] == "2021-04-01"
    assert fm.played_date([{"timeActual": None}])[0] is None


def test_mis_stamped_early_event_does_not_move_the_date():
    """0022100042-like: a period-4 event stamped 17.8 h before the tip, on the previous ET day here."""
    records = [tip("2021-10-25T23:10:22Z"), {"timeActual": "2021-10-25T23:15:00Z", "period": "1"},
               {"timeActual": "2021-10-25T05:21:16Z", "period": "4", "actionType": "3pt"}]
    date, diag = fm.played_date(records)
    assert date == "2021-10-25" and diag["earliest_before_period1_start_hours"] == 17.818
    # The old rule (earliest timeActual) would have given the previous ET date.
    assert diag["earliest_time_actual_date"] == "2021-10-25"
    shifted = records[:2] + [{"timeActual": "2021-10-25T03:00:00Z", "period": "4"}]
    assert fm.played_date(shifted)[0] == "2021-10-25"
    assert fm.played_date(shifted)[1]["earliest_time_actual_date"] == "2021-10-24"


@pytest.mark.parametrize("records,status", [
    ([{"timeActual": "2021-01-03T00:30:00Z", "period": "1", "actionType": "2pt"}], "no_period1_start_marker"),
    ([tip("2021-01-03T00:30:00Z"), tip("2021-01-04T00:30:00Z")], "period1_start_markers_disagree"),
    ([tip("2021-01-03T04:59:00Z")] + [{"timeActual": "2021-01-03T05:10:00Z", "period": "1"}] * 3,
     "period1_events_disagree"),
])
def test_date_fails_closed(records, status):
    date, diag = fm.played_date(records)
    assert date is None and diag["date_status"] == status


def test_instant_replay_officials_are_not_crew():
    records = [{"actionType": "foul", "officialId": "1"}, {"actionType": "turnover", "officialId": "2"},
               {"actionType": "violation", "officialId": "3"}, {"actionType": "instantreplay", "officialId": "4"}]
    assert fm.pbp_officials(records) == ("1", "2", "3")


def test_swap_evidence_only_for_ids_never_in_assignments():
    assert fm.swap_evidence(("2882", "1626302", "1629177"), ("2882", "1626302", "11629177"),
                            {"2882", "1626302", "1629177"}) == ("1629177", "11629177")
    # A known official in place of an assigned one is participation, not id evidence: not listed.
    assert fm.swap_evidence(("1", "2", "3"), ("1", "2", "4"), {"1", "2", "3", "4"}) is None
    assert fm.swap_evidence(("1", "2", "3"), ("1", "2"), {"1", "2", "3"}) is None


def event(team, tricode, home_col, away_col, official=None, time="2021-01-03T00:30:00Z"):
    return {"teamId": team, "teamTricode": tricode, "scoreHome": home_col,
            "scoreAway": away_col, "officialId": official, "timeActual": time,
            "actionType": "2pt", "subType": "jumpshot", "period": "1"}


def test_home_away_from_changing_score_column():
    records = [event("10", "AAA", "0", "0"), event("20", "BBB", "0", "2"),
               event("10", "AAA", "2", "2", "202053.0"), event("10", "AAA", "4", "2", "7")]
    assert fm.home_away(records) == (10, 20, "resolved")
    assert fm.pbp_officials(records) == ("7", "202053")
    conflicting = records + [event("20", "BBB", "6", "2")]
    assert fm.home_away(conflicting)[2] == "no_unanimous_side"


def _archive_bytes(name, rows):
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=list(rows[0][1]) + ["gameId"], lineterminator="\n")
    writer.writeheader()
    for gid, row in rows:
        writer.writerow({**row, "gameId": gid})
    data = text.getvalue().encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:xz") as archive:
        info = tarfile.TarInfo(name.replace(".tar.xz", ".csv"))
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def marker(time):
    return {**event("", "", "0", "0", None, time), "actionType": "period", "subType": "start"}


def _fixture_root(tmp_path, monkeypatch):
    name = "cdnnba_2020.tar.xz"
    rows = [
        ("22000001", marker("2021-01-03T00:29:00Z")),
        ("22000001", event("10", "AAA", "0", "0", None, "2021-01-03T00:30:00Z")),
        ("22000001", event("20", "BBB", "0", "2", "1", "2021-01-03T00:31:00Z")),
        ("22000001", event("10", "AAA", "2", "2", "2", "2021-01-03T00:32:00Z")),
        ("22000001", event("10", "AAA", "4", "2", "3", "2021-01-03T00:33:00Z")),
        ("22000002", marker("2021-01-04T00:59:00Z")),
        ("22000002", event("30", "CCC", "0", "0", None, "2021-01-04T01:00:00Z")),
        ("22000002", event("30", "CCC", "2", "0", "4", "2021-01-04T01:01:00Z")),
        ("22000002", event("40", "DDD", "2", "2", "5", "2021-01-04T01:02:00Z")),
        ("22000002", event("40", "DDD", "2", "4", "6", "2021-01-04T01:03:00Z")),
    ]
    blob = _archive_bytes(name, rows)
    legacy = tmp_path / "legacy"
    (legacy / "cache").mkdir(parents=True)
    (legacy / "cache" / name).write_bytes(blob)
    header = ["game_id", "game_date", "season", "home_team_id", "away_team_id",
              *(f"official{i}_code" for i in range(1, 5))]
    assignments = (",".join(header) + "\n"
                   + "0022000001,01/02/2021,22020,10,20,1,2,3,99\n").encode()
    (legacy / "cache" / "assignments.csv").write_bytes(assignments)
    manifest = [{"file": name, "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest()},
                {"file": "assignments.csv", "bytes": len(assignments),
                 "sha256": hashlib.sha256(assignments).hexdigest()}]
    (legacy / "source_manifest.json").write_text(json.dumps(manifest))
    entry = {"file": name, "season": "2020-21", "game_type": "regular_season",
             "manifest": legacy.relative_to(tmp_path) / "source_manifest.json",
             "cache": legacy.relative_to(tmp_path) / "cache"}
    monkeypatch.setattr(foul_archives, "ARCHIVES", {name: entry})
    monkeypatch.setattr(fm, "ASSIGNMENTS_DIR", legacy.relative_to(tmp_path))
    return name


def test_build_outcome_free_and_refuses_existing_output(tmp_path, monkeypatch):
    name = _fixture_root(tmp_path, monkeypatch)
    out = tmp_path / "out"
    # Scan in-process: the registry patch does not reach pool workers.
    scans = [fm.scan_archive(str(tmp_path), name)]
    assignments, _ = fm.load_assignments(tmp_path)
    rows, crew, sides, diag = fm.assemble(scans, assignments)
    assert [r["game_id"] for r in rows] == ["0022000001", "0022000002"]
    first, second = rows
    assert (first["date"], first["home_team_id"], first["away_team_id"]) == ("2021-01-02", 10, 20)
    assert first["crew_source"] == "assignments" and first["crew"] == "1|2|3"
    assert second["crew_source"] == "pbp" and second["crew"] == "4|5|6"
    # official4 (playoff alternate) is listed but is not part of the crew.
    assert first["crew_assignments"] == "1|2|3"
    assert crew["agreement"]["overall"]["exact_equal"] == 1
    assert crew["agreement"]["overall"]["exact_equal_all_slots_1_4"] == 0
    assert sides["by_cohort"]["2020-21|regular_season"]["agree"] == 1
    assert list(first) == fm.COLUMNS
    assert not {c.lower() for c in fm.COLUMNS} & fm.FORBIDDEN_COLUMNS
    # Call-derived play-by-play officials never reach games.csv; they stay in build diagnostics.
    assert "crew_pbp" not in first and "n_pbp_officials" not in first
    assert {"crew_pbp", "n_pbp_officials"} <= fm.FORBIDDEN_COLUMNS
    assert [r["crew_pbp"] for r in diag["pbp_officials"]] == ["1|2|3", "4|5|6"]
    assert diag["date_status_counts"] == {"period1_start": 2} and diag["date_unknown"] == []
    assert not any("score" in c or "foul" in c or "wmi" in c for c in fm.COLUMNS)
    out.mkdir()
    with pytest.raises(FileExistsError):
        fm.build(tmp_path, out, [name], workers=1)
    with pytest.raises(ValueError):
        fm.check_columns(fm.COLUMNS + ["home_score"])


def test_tampered_archive_is_refused(tmp_path, monkeypatch):
    name = _fixture_root(tmp_path, monkeypatch)
    path = tmp_path / "legacy" / "cache" / name
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(ValueError):
        fm.scan_archive(str(tmp_path), name)


def test_written_csv_and_read_crews(tmp_path, monkeypatch):
    name = _fixture_root(tmp_path, monkeypatch)
    rows, *_ = fm.assemble([fm.scan_archive(str(tmp_path), name)], fm.load_assignments(tmp_path)[0])
    path = tmp_path / "games.csv"
    fm.write_csv(path, rows)
    with pytest.raises(FileExistsError):
        fm.write_csv(path, rows)
    crews = fm.read_crews(path)
    assert crews["0022000002"]["crew"] == ("4", "5", "6")
    assert set(crews["0022000001"]) == {"crew", "crew_known", "crew_source", "crew_assignments"}
    with pytest.raises(ValueError):
        fm.write_csv(tmp_path / "bad.csv", [{**rows[0], "crew_pbp": "1|2|3"}])


def test_build_writes_pbp_diagnostics_apart_from_games_csv(tmp_path, monkeypatch):
    name = _fixture_root(tmp_path, monkeypatch)
    rows, _crew, _sides, diag = fm.assemble([fm.scan_archive(str(tmp_path), name)], fm.load_assignments(tmp_path)[0])
    path = tmp_path / fm.PBP_DIAGNOSTICS_FILE
    fm.write_pbp_diagnostics(path, diag["pbp_officials"])
    assert path.read_text().splitlines()[0] == ",".join(fm.PBP_DIAGNOSTIC_COLUMNS)
    fm.write_csv(tmp_path / "games.csv", rows)
    assert "crew_pbp" not in (tmp_path / "games.csv").read_text()


def test_approved_size_mismatch_refused(tmp_path):
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps([{"file": "cdnnba_po_2025.tar.xz", "bytes": 1, "sha256": "0" * 64}]))
    with pytest.raises(ValueError, match="approved"):
        fm.manifest_entry(manifest, "cdnnba_po_2025.tar.xz")


def test_official_id_normalization_and_alias():
    assert fm.official_id("202053.0") == "202053"
    assert fm.official_id("NA") is None and fm.official_id(None) is None
    assert fm.official_id("26672") == "1630886"
    with pytest.raises(ValueError):
        fm.official_id("12.5")
