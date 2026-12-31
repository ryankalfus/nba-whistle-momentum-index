"""Contract tests for the archive-only check. No private games or network required."""

from hashlib import sha256
import json
import sys

import pandas as pd
import pytest

from research.foul_simulator_2026_12_23 import recheck_live as check


def test_archive_must_match_before_reading_any_games(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "LIVE", tmp_path)
    path = tmp_path / "games.csv"
    path.write_text("different bytes")
    with pytest.raises(ValueError, match="changed game list"):
        check.inputs()


def test_recheck_requires_exact_bytes_of_every_summary(tmp_path, monkeypatch):
    games = tmp_path / "games.csv"
    events = [str(400000000 + i) for i in range(130)]
    pd.DataFrame({"game_id": range(130), "event_id": events, "date": "2024-01-10"}).to_csv(games, index=False)
    (tmp_path / "cache").mkdir()
    directory = tmp_path / "directory.json"
    directory.write_text("{}")
    paths = [tmp_path / "cache" / f"summary_{event}.json.gz" for event in events]
    for path in paths:
        path.write_bytes(b"fixture")
    hashes = {event: check.digest(path) for event, path in zip(events, paths, strict=True)}
    monkeypatch.setattr(check, "SAMPLES", {games.name: check.digest(games)})
    monkeypatch.setattr(check, "LIVE", tmp_path)
    monkeypatch.setattr(check, "DIRECTORY", directory)
    monkeypatch.setattr(check, "DIRECTORY_SHA", check.digest(directory))
    monkeypatch.setattr(check, "CACHE_SHA", sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest())
    assert check.inputs()[2] == hashes
    paths[-1].write_bytes(b"replacement")
    with pytest.raises(ValueError, match="changed ESPN"):
        check.inputs()
    paths[-1].unlink()
    with pytest.raises(FileNotFoundError):
        check.inputs()
    directory.write_text("changed")
    with pytest.raises(ValueError, match="directory"):
        check.inputs()


@pytest.mark.parametrize("field", ["event_id", "date", "state", "home", "away", "possessions", "count"])
def test_parse_identity_and_order_are_required(field):
    games = pd.DataFrame([{"game_id": "1", "event_id": "2", "date": "2024-01-10", "home_tricode": "BOS",
                           "away_tricode": "WAS"}])
    parsed = [{"event_id": "2", "date": "2024-01-10", "state": "post", "home": {"tricode": "BOS"},
               "away": {"tricode": "WAS"}, "possessions": [1]}]
    check.verify_identity(games, parsed)
    if field == "count":
        parsed.clear()
    else:
        parsed[0][field] = {"tricode": "LAL"} if field in {"home", "away"} else ""
    with pytest.raises(ValueError):
        check.verify_identity(games, parsed)


def test_agreement_denominators_expose_unmatched_and_missing_lineups():
    five = frozenset(range(5))
    pairs = pd.DataFrame({"x": [0, 1, 2, None], "y": [0, 1, None, 2],
                          "off_five_x": [five, five, five, None], "off_five_y": [five, None, None, five],
                          "def_five_x": [None, five, None, None], "def_five_y": [None, five, None, five]})
    table = pd.DataFrame([("margin", 0.5, 2), ("offense on-court five", 1., 1), ("rest", float("nan"), 0)],
                         columns=["field", "rate", "n"])
    result = check.coverage(pairs, table)
    assert [result[k] for k in ("study_only", "reader_only", "aligned")] == [1, 1, 2]
    assert result["off_known_in_study"] == 3
    assert result["off_known_in_study_but_unavailable_in_reader"] == 2
    assert result["def_known_in_study_but_unavailable_in_reader"] == 0
    assert result["agreement"]["rest"] == {"agree": None, "compared": 0}
    assert result["agreement"]["margin"] == {"agree": 1, "compared": 2}
    table.loc[0, "rate"] = float("nan")
    with pytest.raises(ValueError, match="invalid agreement"):
        check.coverage(pairs, table)


def test_existing_output_cannot_be_reused(tmp_path, monkeypatch):
    receipt = tmp_path / "recheck.json"
    receipt.write_text("original")
    monkeypatch.setattr(sys, "argv", ["recheck_live.py", "--output", str(tmp_path)])
    monkeypatch.setattr(check, "recheck", lambda: pytest.fail("must stop before data reads"))
    with pytest.raises(FileExistsError):
        check.main()
    assert receipt.read_text() == "original"


def test_study_reads_are_limited_to_the_original_tables_and_development_season(monkeypatch):
    names = ["state", "lineups", "features", "targets", "events"]
    hashes = {name: {name: "known-sha"} for name in names}
    reads = [{"table": name, "seasons": [check.SEASON], "files_sha256": hashes[name]} for name in names]
    del reads[3]["table"]
    monkeypatch.setattr(check, "STUDY_SHA", sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest())
    assert check.study_files(reads) == hashes
    with pytest.raises(ValueError, match="unexpected"):
        check.study_files(reads[:-1])
    with pytest.raises(ValueError, match="unexpected"):
        check.study_files([*reads[:-1], dict(reads[-1], seasons=["2021-22"])])
    with pytest.raises(ValueError, match="changed study"):
        check.study_files([*reads[:-1], dict(reads[-1], files_sha256={"events": "different"})])
