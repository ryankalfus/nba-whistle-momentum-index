"""Stage 1 cohort wrapper: real parser, whole-game filter, ledger accounting, refusals."""

import csv
import hashlib
import io
import json
import tarfile

import pytest

from test_features import event
from whistle_research.audit import digest
from whistle_research import features, foul_archives, foul_cohort, foul_parser, reconcile, team_fouls

ARCHIVE = "cdnnba_2020.tar.xz"
CLEAN, FLAGGED, MISSING, EXTRA, WRONG_TEAM = (
    "0022000001", "0022000002", "0022000003", "0022000004", "0022000005")
COLUMNS = list(event(0)) + ["shotResult", "gameId"]


def clean_game():
    """Four complete periods; one defensive foul per period; untied final score."""
    actions = []
    for period in range(1, 5):
        b = period * 10
        actions += [event(b, "period", None, None, "PT12M00S", "start", period=period),
                    event(b + 1, "2pt", 100, 100, "PT11M00S", period=period, shotResult="Made"),
                    event(b + 2, "foul", 100, 200, "PT10M50S", "personal", period=period),
                    event(b + 3, "2pt", 200, 200, "PT10M00S", period=period, shotResult="Made"),
                    event(b + 4, "period", None, None, "PT00M00S", "end", period=period)]
    actions.append(event(50, "game", None, None, "PT00M00S", "end", period=4))
    return actions


def flagged_game():
    """Same game, but in period 3 the away team scores without an observed change of control."""
    actions = clean_game()
    for action in actions:
        if action["actionNumber"] == 32:
            action.update(teamId=200, teamTricode="AWY", possession=100)
    return actions


def write_archive(path, games):
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=COLUMNS)
    writer.writeheader()
    for gid, actions in games:
        writer.writerows({**row, "gameId": gid} for row in actions)
    raw = text.getvalue().encode()
    with tarfile.open(path, "w:xz") as archive:
        member = tarfile.TarInfo("events.csv")
        member.size = len(raw)
        archive.addfile(member, io.BytesIO(raw))
    return path.read_bytes()


def setup(root, name=ARCHIVE, games=None, metadata_ids=(CLEAN, FLAGGED, MISSING, WRONG_TEAM)):
    entry = foul_archives.ARCHIVES[name]
    cache = root / entry["cache"]
    cache.mkdir(parents=True)
    games = games if games is not None else [(CLEAN, clean_game()), (FLAGGED, flagged_game()),
                                             (EXTRA, clean_game()), (WRONG_TEAM, clean_game())]
    data = write_archive(cache / name, games)
    sha = hashlib.sha256(data).hexdigest()
    (root / entry["manifest"]).write_text(json.dumps([{"file": name, "bytes": len(data), "sha256": sha}]))
    metadata = root / "games.csv"
    with metadata.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[*foul_cohort.METADATA_COLUMNS, "crew"])
        writer.writeheader()
        for gid in metadata_ids:
            writer.writerow({"game_id": gid, "season": entry["season"], "game_type": entry["game_type"],
                             "postseason": int(entry["game_type"] == "playoffs"), "date": "2020-12-22",
                             "home_team_id": 999 if gid == WRONG_TEAM else 100, "away_team_id": 200,
                             "home_tricode": "HOM", "away_tricode": "AWY", "archive": name,
                             "archive_sha256": sha, "crew": "A|B|C"})
    return metadata, sha


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def ledger(output):
    with (output / "cohort_ledger.csv").open() as stream:
        return {row["game_id"]: row for row in csv.DictReader(stream)}


def test_end_to_end_ledger_rows_states_and_receipt(tmp_path):
    metadata, sha = setup(tmp_path)
    output = tmp_path / "out"
    receipt = foul_cohort.run(metadata, output, tmp_path, workers=2)
    assert receipt["ok"] and receipt["parser_version"] == "canonical_candidate_v8"
    assert receipt["parser"]["wraps"] == {"version": "canonical_candidate_v7", "module": "possessions",
                                          "sha256": foul_parser.BASE_PARSER_SHA256}
    assert receipt["parser_sha256"] == receipt["module_sha256"]["foul_parser"]
    assert receipt["normalization_games"] == {"2020-21|regular_season": {"heave_normalized": 0,
                                                                         "heave_not_normalized": 0}}
    games = ledger(output)
    # Every metadata game appears exactly once; the archive-only game is listed, not ledgered.
    assert sorted(games) == [CLEAN, FLAGGED, MISSING, WRONG_TEAM]
    assert games[CLEAN]["status"] == "included" and games[CLEAN]["reason"] == ""
    assert games[FLAGGED]["status"] == "excluded"
    assert "flagged_row_provenance" in games[FLAGGED]["reason"].split("|")
    assert games[MISSING]["status"] == "missing_in_archive"
    assert games[WRONG_TEAM]["status"] == "failed" and games[WRONG_TEAM]["reason"] == "reconstruction_error"
    assert receipt["archive_games_absent_from_metadata"] == {ARCHIVE: [EXTRA]}
    assert receipt["metadata_games_absent_from_archive"] == [MISSING]
    assert receipt["archives"][ARCHIVE]["sha256"] == sha
    assert receipt["metadata_sha256"] == hashlib.sha256(metadata.read_bytes()).hexdigest()
    assert receipt["module_sha256"] == foul_cohort.module_hashes()
    # Whole-game exclusion: only the clean game's rows are selected, all of them.
    selected = read_jsonl(output / "rows.selected.jsonl")
    assert {row["game_id"] for row in selected} == {CLEAN}
    assert len(selected) == int(games[CLEAN]["n_possessions_reconstructed"]) > 0
    assert all(sorted(row) == sorted(foul_cohort.ROW_KEYS) and row["archive"] == ARCHIVE for row in selected)
    assert receipt["selected_rows_sha256"] == digest(selected)
    states = read_jsonl(output / "team_foul_states.jsonl")
    assert [(s["game_id"], s["possession_number"]) for s in states] == [
        (r["game_id"], r["possession_number"]) for r in selected]
    assert all(set(s) == set(foul_cohort.STATE_KEYS) for s in states)
    assert all(s["defense_team_fouls"] == r["defense_counted_fouls"] for s, r in zip(states, selected))
    # The per-archive file keeps every reconstructed row, excluded games included.
    everything = read_jsonl(output / "rows_cdnnba_2020.jsonl")
    assert {row["game_id"] for row in everything} == {CLEAN, FLAGGED}
    with (output / "exclusion_table.csv").open() as stream:
        table = list(csv.DictReader(stream))
    primary = {(r["reason"], r["season"]): int(r["games_primary"]) for r in table}
    assert sum(primary.values()) == 3 and primary[("missing_in_archive", "2020-21")] == 1
    assert not (output / "parts").exists()


def test_rows_match_feature_build_rows_and_stage5_line_format(tmp_path):
    result = features._reconstruct_game(clean_game(), CLEAN, {"home": "HOM", "away": "AWY"}, "a" * 64)
    meta = {"game_id": CLEAN, "date": "2020-12-22", "season": "2020-21", "game_type": "regular_season",
            "home_team_id": 100, "away_team_id": 200, "home_tricode": "HOM", "away_tricode": "AWY"}
    game = foul_cohort.process_game(CLEAN, clean_game(), meta, ARCHIVE, "a" * 64)
    expected = features.build_rows(result, {k: meta[k] for k in ("game_id", "date", "season", "game_type")})
    assert [{k: v for k, v in row.items() if k != "archive"} for row in game["rows"]] == expected
    assert game["states"] == team_fouls.states(result)
    row = game["rows"][0]
    assert foul_cohort._jsonline(row) == json.dumps(row, sort_keys=True) + "\n"


@pytest.mark.parametrize("actions", [clean_game(), flagged_game(), clean_game()[1:], clean_game()[:-1]])
def test_diagnostic_equals_reconcile_game_diagnostic_without_wmi(actions):
    meta = {"home": "HOM", "away": "AWY"}
    expected, result = reconcile.game_diagnostic(actions, CLEAN, meta, "a" * 64)
    mine = foul_cohort.diagnostic(result)
    assert mine == {key: expected[key] for key in mine}


def test_quality_exclusion_covers_the_whole_game():
    meta = {"game_id": FLAGGED, "date": "2020-12-22", "season": "2020-21", "game_type": "regular_season",
            "home_team_id": 100, "away_team_id": 200, "home_tricode": "HOM", "away_tricode": "AWY"}
    game = foul_cohort.process_game(FLAGGED, flagged_game(), meta, ARCHIVE, "a" * 64)
    assert game["status"] == "excluded" and game["states"] is None and game["rows"]
    # Most possessions are clean; one flagged possession still drops all of them.
    result = features._reconstruct_game(flagged_game(), FLAGGED, {"home": "HOM", "away": "AWY"}, "a" * 64)
    assert sum(bool(p.audit_flags) for p in result.possessions) < len(result.possessions)
    assert {"blocking_issue", "flagged_row_provenance"} <= set(game["reasons"])


def test_team_foul_count_mismatch_withholds_game(monkeypatch):
    real = team_fouls.states

    def shifted(result):
        out = real(result)
        out[1] = {**out[1], "defense_team_fouls": out[1]["defense_team_fouls"] + 1}
        return out

    monkeypatch.setattr(team_fouls, "states", shifted)
    meta = {"game_id": CLEAN, "date": "2020-12-22", "season": "2020-21", "game_type": "regular_season",
            "home_team_id": 100, "away_team_id": 200, "home_tricode": "HOM", "away_tricode": "AWY"}
    game = foul_cohort.process_game(CLEAN, clean_game(), meta, ARCHIVE, "a" * 64)
    assert game["status"] == "excluded" and game["reasons"] == ["team_foul_count_mismatch"]
    assert game["team_foul_mismatches"] == 1 and game["states"] is None


def test_existing_output_is_refused(tmp_path):
    metadata, _ = setup(tmp_path)
    (tmp_path / "out").mkdir()
    with pytest.raises(FileExistsError):
        foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1)


def test_unverified_archive_hash_is_refused(tmp_path):
    metadata, _ = setup(tmp_path)
    path = tmp_path / foul_archives.ARCHIVES[ARCHIVE]["cache"] / ARCHIVE
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(bytes(data))
    with pytest.raises(foul_cohort.CohortError, match="unverified archive hash"):
        foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1)
    assert not (tmp_path / "out").exists()


def test_unknown_archive_is_refused(tmp_path):
    metadata, _ = setup(tmp_path)
    metadata.write_text(metadata.read_text().replace(ARCHIVE, "cdnnba_2019.tar.xz"))
    with pytest.raises(foul_cohort.CohortError, match="unknown archive"):
        foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1)
    with pytest.raises(foul_cohort.CohortError, match="unknown archive"):
        foul_cohort.verify_archive("cdnnba_2019.tar.xz", tmp_path)


def test_approved_download_size_mismatch_is_refused(tmp_path):
    metadata, _ = setup(tmp_path, name="cdnnba_po_2020.tar.xz")
    with pytest.raises(foul_cohort.CohortError, match="approved download size"):
        foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1)


def test_metadata_archive_hash_must_match_verified_archive(tmp_path):
    metadata, sha = setup(tmp_path)
    metadata.write_text(metadata.read_text().replace(sha, "0" * 64))
    with pytest.raises(foul_cohort.CohortError, match="archive_sha256"):
        foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1)


@pytest.mark.parametrize("old,new,match", [
    ("2020-21,regular_season,0", "2021-22,regular_season,0", "cohort differs"),
    ("regular_season,0", "regular_season,1", "postseason"),
    ("2020-12-22", "12/22/2020", "YYYY-MM-DD"),
])
def test_inconsistent_metadata_is_refused(tmp_path, old, new, match):
    metadata, _ = setup(tmp_path)
    metadata.write_text(metadata.read_text().replace(old, new))
    with pytest.raises(foul_cohort.CohortError, match=match):
        foul_cohort.load_metadata(metadata)


def test_duplicate_metadata_game_is_refused(tmp_path):
    metadata, _ = setup(tmp_path)
    lines = metadata.read_text().splitlines()
    metadata.write_text("\n".join([*lines, lines[1]]) + "\n")
    with pytest.raises(foul_cohort.CohortError, match="duplicate"):
        foul_cohort.load_metadata(metadata)


def test_blank_identity_fields_fail_the_game_not_the_run(tmp_path):
    metadata, _ = setup(tmp_path)
    rows = list(csv.DictReader(metadata.open()))
    for row in rows:
        if row["game_id"] == FLAGGED:
            row["date"] = ""
    with metadata.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    receipt = foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1)
    games = ledger(tmp_path / "out")
    assert receipt["ok"] and games[FLAGGED]["status"] == "failed"
    assert games[FLAGGED]["reason"] == "metadata_incomplete" and games[FLAGGED]["detail"] == "blank: date"
    assert games[CLEAN]["status"] == "included"


def test_main_installs_the_legacy_guard_and_prints_counts_only(tmp_path, capsys):
    from whistle_research import foul_guard

    metadata, _ = setup(tmp_path)
    foul_guard.uninstall()
    foul_guard.reset_violations()
    try:
        code = foul_cohort.main(["--metadata", str(metadata), "--output", str(tmp_path / "out"),
                                 "--root", str(tmp_path), "--workers", "1"])
        assert foul_guard.is_installed() and foul_guard.violations() == []
    finally:
        foul_guard.uninstall()
    printed = json.loads(capsys.readouterr().out)
    assert code == 0
    assert set(printed) == {"ok", "parser_version", "rows_selected", "normalization_games", "counts",
                            "metadata_games_absent_from_archive", "archive_games_absent_from_metadata",
                            "team_foul_games_withheld"}
    assert printed["parser_version"] == "canonical_candidate_v8"
    assert "outcome" not in json.dumps(printed) and "foul_count" not in json.dumps(printed)


def test_blocking_issue_codes_keep_unsupported_labels():
    """The ledger names blocking parser codes; unsupported labels keep their source label."""
    from types import SimpleNamespace
    from whistle_research.possessions import ParseIssue
    result = SimpleNamespace(issues=[
        ParseIssue("unsupported_label", 7, "heave/"),
        ParseIssue("retained_ball_requires_audit", 9, "x"),
        ParseIssue("retained_ball_requires_audit", 11, "y"),
        ParseIssue("independent_audit_required", None, "z"),
        ParseIssue("administrative_delay_of_game", 3, "w", False),
    ])
    assert foul_cohort.blocking_issue_codes(result) == "retained_ball_requires_audit|unsupported_label:heave/"
    assert foul_cohort.blocking_issue_codes(SimpleNamespace(issues=[])) == ""
    assert "blocking_issues" in foul_cohort.LEDGER_COLUMNS


def test_consistency_failures_name_every_implementation_inconsistency():
    ledger = [{"game_id": "g1", "reasons": ["critical_unresolved"]},
              {"game_id": "g2", "reasons": ["quality_accounting_error"]},
              {"game_id": "g3", "reasons": ["team_foul_count_mismatch"]},
              {"game_id": "g4", "reasons": ["team_foul_states_coverage"]},
              {"game_id": "g5", "reasons": ["team_foul_states_unavailable"]},
              {"game_id": "g6", "reasons": []}]
    failures = foul_cohort.consistency_failures(ledger)
    assert [f["game_ids"] for f in failures] == [["g2"], ["g5"], ["g4"], ["g3"]]
    assert foul_cohort.consistency_failures(ledger[:1] + ledger[-1:]) == []


def test_consistency_failure_makes_the_run_not_ok(tmp_path, monkeypatch, capsys):
    """Stage 5 aborts on accounting/team-foul mismatches; the cohort run must not report ok."""
    metadata, _ = setup(tmp_path)
    monkeypatch.setattr(foul_cohort, "consistency_failures",
                        lambda ledger: [{"error": "implementation consistency check failed: x", "game_ids": [CLEAN]}])
    code = foul_cohort.main(["--metadata", str(metadata), "--output", str(tmp_path / "out"),
                             "--root", str(tmp_path), "--workers", "1"])
    receipt = json.loads((tmp_path / "out" / "receipt.json").read_text())
    assert code == 1 and receipt["ok"] is False and receipt["failures"][0]["game_ids"] == [CLEAN]
    from whistle_research import foul_guard
    foul_guard.uninstall()
