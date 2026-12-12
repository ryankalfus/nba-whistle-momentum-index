"""Crowd-subset attendance table (`foul-crowd-v3`): joins, missing attendance, lock-safe report, fail-closed reads.

All data are synthetic fixtures; the real L2M files are never opened here.
"""
import contextlib
import hashlib
import json
import math
import pathlib

import pandas
import pytest

from whistle_research import foul_archives, foul_crowd, foul_guard, foul_lock

SCORE_SENTINEL = "987654"  # appears only in score/crew columns; must never reach an output
META_COLUMNS = ["game_id", "season", "game_type", "postseason", "date", "home_tricode", "away_tricode"]


def _csv(header, rows):
    return (",".join(header) + "\n" + "".join(",".join(map(str, r)) + "\n" for r in rows)).encode()


@contextlib.contextmanager
def unguarded():
    installed = foul_guard.is_installed()
    foul_guard.uninstall()
    try:
        yield
    finally:
        if installed:
            foul_guard.install()


def l2m_root(root: pathlib.Path, box_rows=None, bkref_rows=None):
    """A fixture root with box.csv/attendance.csv (extra score/crew columns) and their manifest."""
    cache = root / foul_archives.LEGACY_SOURCE_DIR / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    box_header = ["GAME_ID", "date", "home", "away", "HOME_PTS", "AWAY_PTS", "OFFICIAL1", "ATTENDANCE", "player"]
    bkref_header = ["bkref_id", "date", "home", "away", "home_score", "attendance", "player"]
    if box_rows is None:
        box_rows = [  # two player rows per game, as in the real file
            ("0022000001", "2020-12-23", "ATL", "BOS", SCORE_SENTINEL, SCORE_SENTINEL, SCORE_SENTINEL, "NA", "p1"),
            ("0022000001", "2020-12-23", "ATL", "BOS", SCORE_SENTINEL, SCORE_SENTINEL, SCORE_SENTINEL, "NA", "p2"),
            ("0022000002", "2020-12-24", "UTA", "PHX", SCORE_SENTINEL, SCORE_SENTINEL, SCORE_SENTINEL, "1500", "p1"),
            ("22100003", "2022-01-05", "TOR", "BKN", SCORE_SENTINEL, SCORE_SENTINEL, SCORE_SENTINEL, "0", "p1"),
            ("0052000101", "2021-05-18", "BOS", "WAS", SCORE_SENTINEL, SCORE_SENTINEL, SCORE_SENTINEL, "2000", "p1"),
            ("0022200007", "2022-11-01", "CHI", "MIL", SCORE_SENTINEL, SCORE_SENTINEL, SCORE_SENTINEL, "20000", "p1"),
            ("0052200101", "2023-04-12", "ATL", "MIA", SCORE_SENTINEL, SCORE_SENTINEL, SCORE_SENTINEL, "17000", "p1"),
            ("0021400001", "2014-10-28", "SAS", "DAL", SCORE_SENTINEL, SCORE_SENTINEL, SCORE_SENTINEL, "18000", "p1"),
        ]
    if bkref_rows is None:
        bkref_rows = [
            ("202012230ATL", "2020-12-23", "ATL", "BOS", SCORE_SENTINEL, "NA", "p1"),
            ("202012240UTA", "2020-12-24", "UTA", "PHX", SCORE_SENTINEL, "1500", "p1"),
            ("202012250BRK", "2020-12-25", "BKN", "PHX", SCORE_SENTINEL, "300", "p1"),   # only in bkref
            ("202012260PHO", "2020-12-26", "PHX", "BKN", SCORE_SENTINEL, "NA", "p1"),    # only in bkref, NA
            ("202105190LAL", "2021-05-19", "LAL", "GSW", SCORE_SENTINEL, "5000", "p1"),  # play-in: unmatched
            ("202211010CHI", "2022-11-01", "CHI", "MIL", SCORE_SENTINEL, "19999", "p1"),  # disagrees with box
            ("202304110NOP", "2023-04-11", "NOP", "OKC", SCORE_SENTINEL, "16000", "p1"),  # protected play-in
        ]
    blobs = {"box.csv": _csv(box_header, box_rows), "attendance.csv": _csv(bkref_header, bkref_rows)}
    with unguarded():  # writing the decoys is the fixture's job, not the code under test
        for name, blob in blobs.items():
            (cache / name).write_bytes(blob)
    manifest = [{"file": n, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in blobs.items()]
    (root / foul_archives.LEGACY_SOURCE_DIR / "source_manifest.json").write_text(json.dumps(manifest))
    return cache


def metadata_frame():
    rows = [
        ("0022000001", "2020-21", "regular_season", "0", "2020-12-23", "ATL", "BOS"),
        ("0022000002", "2020-21", "regular_season", "0", "2020-12-24", "UTA", "PHX"),
        ("0022000003", "2020-21", "regular_season", "0", "2020-12-25", "BKN", "PHX"),
        ("0022000004", "2020-21", "regular_season", "0", "2020-12-26", "PHX", "BKN"),
        ("0022000005", "2020-21", "regular_season", "0", "2020-12-27", "MIA", "ORL"),  # no L2M report
        ("0022100003", "2021-22", "regular_season", "0", "2022-01-05", "TOR", "BKN"),
        ("0042000101", "2020-21", "playoffs", "1", "2021-05-22", "PHI", "WAS"),
        ("0022200007", "2022-23", "regular_season", "0", "2022-11-01", "CHI", "MIL"),   # protected L2M game
        ("0022500001", "2025-26", "regular_season", "0", "2026-04-01", "NYK", "BOS"),
    ]
    return pandas.DataFrame(rows, columns=META_COLUMNS)


@pytest.fixture
def guard():
    foul_guard.uninstall()
    foul_guard.reset_violations()
    foul_guard.install()
    yield foul_guard
    foul_guard.uninstall()
    foul_guard.reset_violations()


def test_read_attendance_returns_only_attendance_columns(tmp_path, guard):
    l2m_root(tmp_path)
    frames = foul_crowd.read_attendance(tmp_path)
    assert list(frames["box"].columns) == foul_crowd.USECOLS["box.csv"]
    assert list(frames["bkref"].columns) == foul_crowd.USECOLS["attendance.csv"]
    for frame in frames.values():
        assert not frame.isin([SCORE_SENTINEL]).any(axis=None)
    assert guard.violations() == []


def test_build_joins_maps_codes_and_never_reads_na_or_zero_as_empty(tmp_path, guard):
    """Stage 2 review F1: no empty-arena variable; NA and a recorded 0 are missing attendance."""
    l2m_root(tmp_path)
    crowd, report = foul_crowd.build(foul_crowd.read_attendance(tmp_path), metadata_frame())
    assert list(crowd.columns) == foul_crowd.COLUMNS and "empty_arena" not in crowd.columns
    rows = crowd.set_index("game_id")
    assert sorted(rows.index) == sorted(metadata_frame()["game_id"])     # one row per metadata game
    assert rows["l2m_subset"].to_dict() == {
        "0022000001": 1, "0022000002": 1, "0022000003": 1, "0022000004": 1, "0022000005": 0, "0022100003": 1,
        "0042000101": 0, "0022200007": 1, "0022500001": 0}
    # box first; bkref fills games the box file lacks; NA and a recorded 0 are missing.
    assert rows.loc["0022000002", ["source", "attendance", "attendance_zero_recorded"]].tolist() == ["box", 1500.0, 0]
    assert rows.loc["0022000003", ["source", "attendance", "in_box", "in_bkref"]].tolist() == ["bkref", 300.0, 0, 1]
    assert rows.loc["0022100003", "source"] == "box" and rows.loc["0022100003", "attendance_zero_recorded"] == 1
    for gid in ("0022000001", "0022000004", "0022100003", "0022000005"):
        assert math.isnan(rows.loc[gid, "attendance"]), gid
    assert rows.loc["0022000001", "source"] == "box" and rows.loc["0022000004", "source"] == "bkref"
    assert rows.loc["0022000005", "source"] == "" and rows.loc["0022000001", "date"] == "2020-12-23"
    per = {(r["season"], r["game_type"]): r for r in report["per_season_game_type"]}
    assert per[("2020-21", "regular_season")] == {
        "season": "2020-21", "game_type": "regular_season", "metadata_games": 5, "l2m_games": 4, "in_box": 2,
        "in_bkref": 4, "attendance_recorded": 2, "attendance_missing": 2, "source_box": 1, "source_bkref": 1,
        "zero_recorded_set_missing": 0, "zero_recorded_game_ids": []}
    assert per[("2021-22", "regular_season")]["zero_recorded_game_ids"] == ["0022100003"]
    # Protected seasons (review L4/spec-F3): metadata game counts only, no L2M-derived count.
    for key in (("2022-23", "regular_season"), ("2025-26", "regular_season")):
        assert set(per[key]) == {"season", "game_type", "metadata_games", "l2m_counts"}
        assert per[key]["l2m_counts"].startswith("withheld")
    unmatched = report["unmatched"]
    assert unmatched["box_in_metadata_date_range"] == {"games": 1, "by_season_and_type": {"2020-21|play_in": 1},
                                                       "game_ids": ["0052000101"]}
    assert unmatched["bkref_in_metadata_date_range"] == {"games": 1, "bkref_ids": ["202105190LAL"]}
    assert unmatched["box_before_metadata_date_range"] == 1
    agreement = report["box_bkref_attendance_agreement"]
    assert (agreement["development_games_with_both"], agreement["development_exact_agreement"],
            agreement["development_exact_agreement_rate"]) == (1, 1, 1.0)
    # Second review (L4): no pooled figure; a pooled rate beside the dev numerator/denominator gives back the
    # protected-season game count. The fixture's protected disagreement must not move anything here.
    assert set(agreement) == {"development_seasons", "development_games_with_both", "development_exact_agreement",
                              "development_exact_agreement_rate"}
    assert not any("all_seasons" in key or "pooled" in key for key in json.dumps(report).split('"'))
    assert report["checks"].startswith("passed")
    text = json.dumps(report)
    assert "0022200007" not in text and "202304110NOP" not in text and "0052200101" not in text


def test_build_refuses_inconsistent_sources(tmp_path, guard):
    conflict = [("0022000002", "2020-12-24", "UTA", "PHX", 1, 1, 1, "1500", "p1"),
                ("0022000002", "2020-12-24", "UTA", "PHX", 1, 1, 1, "1600", "p2")]
    l2m_root(tmp_path / "a", box_rows=conflict)
    with pytest.raises(foul_crowd.CrowdError, match="conflicting"):
        foul_crowd.build(foul_crowd.read_attendance(tmp_path / "a"), metadata_frame())
    bad_id = [("202012240BOS", "2020-12-24", "UTA", "PHX", 1, "1500", "p1")]
    l2m_root(tmp_path / "b", bkref_rows=bad_id)
    with pytest.raises(foul_crowd.CrowdError, match="bkref_id"):
        foul_crowd.build(foul_crowd.read_attendance(tmp_path / "b"), metadata_frame())
    bad_value = [("0022000002", "2020-12-24", "UTA", "PHX", 1, 1, 1, "1.5k", "p1")]
    l2m_root(tmp_path / "c", box_rows=bad_value)
    with pytest.raises(foul_crowd.CrowdError, match="unparseable"):
        foul_crowd.build(foul_crowd.read_attendance(tmp_path / "c"), metadata_frame())
    # Join mismatches fail closed instead of being counted (a count would summarize the L2M subset).
    wrong_home = [("0022000002", "2020-12-24", "PHX", "UTA", 1, 1, 1, "1500", "p1")]
    l2m_root(tmp_path / "d", box_rows=wrong_home)
    with pytest.raises(foul_crowd.CrowdError, match="disagrees with the metadata"):
        foul_crowd.build(foul_crowd.read_attendance(tmp_path / "d"), metadata_frame())
    wrong_away = [("202012240UTA", "2020-12-24", "UTA", "LAL", 1, "1500", "p1")]
    l2m_root(tmp_path / "e", bkref_rows=wrong_away)
    with pytest.raises(foul_crowd.CrowdError, match="disagrees with the metadata"):
        foul_crowd.build(foul_crowd.read_attendance(tmp_path / "e"), metadata_frame())


def test_bkref_code_map_is_documented():
    assert foul_crowd.BKREF_TO_NBA == {"BRK": "BKN", "CHO": "CHA", "PHO": "PHX"}


def test_main_end_to_end_under_guard(tmp_path, guard, capsys):
    l2m_root(tmp_path)
    meta_path = tmp_path / "games.csv"
    metadata_frame().to_csv(meta_path, index=False)
    out = tmp_path / "stage2" / "crowd"
    assert foul_crowd.main(["--root", str(tmp_path), "--metadata", str(meta_path), "--output", str(out)]) == 0
    printed = capsys.readouterr().out
    summary = json.loads(printed)
    assert summary["ok"] and {e["season"] for e in summary["per_season_game_type"]} == {"2020-21", "2021-22"}
    receipt = json.loads((out / "crowd_report.json").read_text())
    for text in (printed, json.dumps(receipt)):  # no L2M count for a protected season, anywhere
        for entry in json.loads(text)["per_season_game_type"]:
            assert ("l2m_games" in entry) == (entry["season"] in foul_archives.DEVELOPMENT)
    with pytest.raises(foul_guard.TargetFileAccess):  # the table is locked per season
        pandas.read_pickle(out / "locked" / "crowd" / "2020-21.pkl")
    guard.reset_violations()
    crowd = foul_lock.load_locked_frame(out, foul_crowd.CROWD_TABLE, ["2020-21", "2021-22"], purpose="unit test")
    assert receipt["outputs"]["crowd"]["manifest_sha256"] == hashlib.sha256(
        (out / "locked" / "crowd" / "manifest.json").read_bytes()).hexdigest()
    assert receipt["inputs"]["usecols"] == foul_crowd.USECOLS and len(crowd) == 7
    assert "empty_arena" not in crowd.columns
    guard.uninstall()
    try:
        for path in out.rglob("*"):
            if path.is_file():
                assert SCORE_SENTINEL.encode() not in path.read_bytes(), path.name
    finally:
        guard.install()
    with pytest.raises(foul_crowd.CrowdError, match="already exists"):
        foul_crowd.main(["--root", str(tmp_path), "--metadata", str(meta_path), "--output", str(out)])
    assert guard.violations() == []


def test_tampered_file_and_score_columns_are_refused(tmp_path, guard, monkeypatch):
    cache = l2m_root(tmp_path)
    monkeypatch.setitem(foul_crowd.USECOLS, "box.csv", ["GAME_ID", "date", "home", "away", "HOME_PTS"])
    with pytest.raises(foul_guard.LegacyOutcomeAccess, match="usecols"):
        foul_crowd.read_attendance(tmp_path)
    monkeypatch.undo()
    assert set(foul_crowd.read_attendance(tmp_path)) == {"box", "bkref"}
    with unguarded():
        (cache / "attendance.csv").write_bytes(b"bkref_id,date,home,away,attendance\n202012240UTA,2020-12-24,UTA,PHX,9\n")
    with pytest.raises(foul_guard.LegacyOutcomeAccess, match="sha256"):
        foul_crowd.read_attendance(tmp_path)
    (cache.parent / "source_manifest.json").unlink()
    with pytest.raises(foul_guard.LegacyOutcomeAccess, match="manifest"):
        foul_crowd.read_attendance(tmp_path)
