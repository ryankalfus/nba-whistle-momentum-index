"""Stage 1 report: postponement links, completeness joins, outcome-free and portable outputs."""

import json

import pytest

from whistle_research import foul_stage1

HOU, OKC, MIA, BOS = 1610612745, 1610612760, 1610612748, 1610612738


def game(gid, date, home, away, eid, season="2020-21"):
    return {"game_id": gid, "season": season, "game_type": "regular_season", "date": date,
            "home": home, "away": away, "espn_event_id": eid}


def postponed(eid, date, home, away, notes=(), season="2020-21"):
    return {"espn_event_id": eid, "season": season, "game_type": "regular_season", "date": date,
            "home": home, "away": away, "disposition": "not_completed",
            "source_status": {"name": "STATUS_POSTPONED"}, "notes": list(notes)}


def test_makeup_note_dates_use_the_season_year():
    assert foul_stage1._makeup_date(["Makeup date Jan. 11"], "2021-22") == "2022-01-11"
    assert foul_stage1._makeup_date(["Postponed. Makeup date Dec 3"], "2025-26") == "2025-12-03"
    assert foul_stage1._makeup_date(["no date here"], "2021-22") is None


def test_postponements_link_by_assignments_note_sequence_and_elimination():
    games = [
        # Played on the scheduled dates (ids follow the original schedule).
        game("0022000015", "2020-12-23", "BOS", "MIA", "e15"), game("0022000017", "2020-12-23", "MIA", "BOS", "e17"),
        game("0022000100", "2021-01-24", "MIA", "BOS", "e100"), game("0022000110", "2021-01-25", "MIA", "BOS", "e110"),
        # Later games: the postponed ones keep their low ids.
        game("0022000016", "2021-03-21", "HOU", "OKC", "e16"),
        game("0022000105", "2021-05-13", "BOS", "MIA", "e105"), game("0022000106", "2021-05-14", "BOS", "MIA", "e106"),
        game("0022000900", "2021-05-10", "HOU", "OKC", "e900"),
        game("0022000111", "2021-04-02", "OKC", "HOU", "e111"),
    ]
    report = {"games": games, "noncompleted_or_excluded": [
        postponed("p1", "2020-12-23", "HOU", "OKC"),                       # assignments row on original date
        postponed("p2", "2021-01-24", "BOS", "MIA"),                       # sequence: 0022000105 is near 0022000100
        postponed("p3", "2021-01-25", "BOS", "MIA"),                       # sequence fits both -> elimination
        postponed("p4", "2021-01-25", "OKC", "HOU", ["Makeup date April 2"]),  # ESPN note
        {**postponed("cup", "2020-12-23", "BOS", "MIA"), "disposition": "excluded_cup_championship"},
    ]}
    assignments = {"0022000016": [{"season_code": "22020", "game_date": "2020-12-23",
                                   "home_team_id": HOU, "away_team_id": OKC}]}
    links = {link["espn_event_id"]: link for link in foul_stage1.link_postponements(report, assignments)}
    assert set(links) == {"p1", "p2", "p3", "p4"}
    assert (links["p1"]["game_id"], links["p1"]["link_method"]) == ("0022000016", "assignments_row_on_original_date")
    assert links["p1"]["played_date"] == "2021-03-21" and links["p1"]["game_id_in_scheduled_date_id_range"]
    assert (links["p4"]["game_id"], links["p4"]["link_method"], links["p4"]["makeup_note_agrees"]) == (
        "0022000111", "espn_makeup_note", True)
    # p2 and p3 both see 0022000105/0022000106 in range: neither is unique, so both stay unlinked.
    assert links["p2"]["link_method"] == links["p3"]["link_method"] == "unlinked"


def test_postponement_elimination_after_a_strong_link():
    games = [game("0022000100", "2021-01-24", "MIA", "BOS", "e100"),
             game("0022000255", "2021-05-13", "HOU", "OKC", "e255"),
             game("0022000263", "2021-05-14", "HOU", "OKC", "e263")]
    report = {"games": games, "noncompleted_or_excluded": [postponed("a", "2021-01-24", "HOU", "OKC"),
                                                           postponed("b", "2021-01-25", "HOU", "OKC")]}
    assignments = {"0022000255": [{"season_code": "22020", "game_date": "2021-01-24",
                                   "home_team_id": HOU, "away_team_id": OKC}]}
    links = {link["espn_event_id"]: link for link in foul_stage1.link_postponements(report, assignments)}
    assert links["a"]["link_method"] == "assignments_row_on_original_date"
    assert (links["b"]["game_id"], links["b"]["link_method"]) == ("0022000263", "only_remaining_later_same_matchup")


def test_outcome_keys_are_refused_anywhere():
    foul_stage1.assert_outcome_free({"games": [{"game_id": "1", "n_possessions": 3}]})
    for bad in ({"outcome": 1}, {"a": [{"home_score": 1}]}, {"x": {"Defense_Counted_Fouls": 0}}):
        with pytest.raises(foul_stage1.Stage1Error):
            foul_stage1.assert_outcome_free(bad)


def test_machine_paths_are_refused(tmp_path):
    foul_stage1.assert_portable("research/foul_sources_2026_12_11/cache", "x")
    for text in ("/Users/someone/x", "see /tmp/y", str(tmp_path)):
        with pytest.raises(foul_stage1.Stage1Error):
            foul_stage1.assert_portable(text, "x")


def test_read_selected_keeps_only_ids_dates_and_possessions(tmp_path):
    path = tmp_path / "rows.jsonl"
    rows = [{"game_id": "g1", "season": "2020-21", "game_type": "regular_season", "date": "2021-01-01",
             "possession_number": n, "outcome": n % 2} for n in (1, 2, 3)]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    games = foul_stage1.read_selected(path)
    assert games == {"g1": {"season": "2020-21", "game_type": "regular_season", "dates": {"2021-01-01"},
                            "possessions": {1, 2, 3}}}
    path.write_text("".join(json.dumps(r) + "\n" for r in rows + rows[:1]))
    with pytest.raises(foul_stage1.Stage1Error):
        foul_stage1.read_selected(path)


def test_stage5_section_counts_game_and_possession_differences():
    def entry(n, date="2021-01-01"):
        return {"season": "2020-21", "game_type": "regular_season", "dates": {date}, "possessions": set(range(n))}
    stage5 = {"a": entry(3), "b": entry(2), "c": entry(4)}
    new = {"a": entry(3), "b": entry(3, "2021-01-02"), "d": entry(5)}
    ledger = {"c": {"status": "excluded", "reason": "blocking_issue", "blocking_issues": "x"}}
    section = foul_stage1.stage5_section(stage5, new, ledger, {"a", "b", "c", "d"},
                                         {"b": {"date": "2021-01-02"}})
    (row,) = section["per_cohort"]
    assert (row["stage5_games"], row["stage1_included_games"], row["common_games"]) == (3, 3, 2)
    assert (row["stage5_only_games"], row["stage1_only_games"]) == (1, 1)
    assert (row["stage5_possessions"], row["stage1_possessions"], row["possessions_difference"]) == (9, 11, 2)
    assert row["common_games_possession_count_differs"] == row["common_games_row_date_differs"] == 1
    detail = section["games"]["2020-21|regular_season"]
    assert detail["stage5_only"][0]["stage1_status"] == "excluded"
    assert detail["stage1_only"] == [{"game_id": "d", "in_legacy_schedule": True}]


def test_assignments_completeness_lists_both_directions():
    meta = [{"game_id": "0042100101", "season": "2021-22", "game_type": "playoffs", "date": "2022-04-16"},
            {"game_id": "0042100102", "season": "2021-22", "game_type": "playoffs", "date": "2022-04-18"}]
    assignments = {
        "0042100101": [{"season_code": "42021", "game_date": "2022-04-16", "home_team_id": 1610612744,
                        "away_team_id": 1610612743}],
        "0042100166": [{"season_code": "42021", "game_date": "2022-04-29", "home_team_id": 1610612743,
                        "away_team_id": 1610612744}]}
    out = foul_stage1.assignments_completeness(assignments, meta, {("2021-22", ("DEN", "GSW")): 5})
    cohort = out["2021-22|playoffs"]
    assert (cohort["assignments_games"], cohort["metadata_games"], cohort["in_both"]) == (2, 2, 1)
    assert cohort["assignments_only"] == [{"game_id": "0042100166", "assignment_dates": ["2022-04-29"],
                                           "home": "DEN", "away": "GSW", "espn_completed_games_in_series": 5}]
    assert cohort["metadata_only"] == [{"game_id": "0042100102", "date": "2022-04-18"}]


def test_publish_never_overwrites(tmp_path):
    source, target = tmp_path / "out", tmp_path / "pub"
    source.mkdir()
    for name in foul_stage1.PUBLISHED:
        (source / name).write_text(name)
    assert foul_stage1.publish(source, target) == list(foul_stage1.PUBLISHED)
    assert (target / "game_metadata.csv").read_text() == "game_metadata.csv"
    with pytest.raises(FileExistsError):
        foul_stage1.publish(source, target)


def test_write_refuses_existing_output(tmp_path):
    with pytest.raises(FileExistsError):
        foul_stage1.write(tmp_path, root=tmp_path, metadata_dir=tmp_path, cohort_dir=tmp_path, espn_raw=tmp_path,
                          espn_legacy_raw=tmp_path, espn_report=tmp_path, stage5_rows=tmp_path,
                          legacy_schedule=tmp_path)


# ---- fail-closed inputs, label census lock, crews, postponement id ranges ----

def clean_espn():
    return {"errors": [], "date_disagreements": [], "home_away_disagreements": [], "missing_in_espn": [],
            "metadata_outside_cohorts": [], "metadata_matching_excluded_espn": [],
            "missing_in_metadata": [{"espn_event_id": "e9", "season": "2025-26", "game_type": "playoffs",
                                     "date": "2026-05-12", "home": "SAS", "away": "MIN"}]}


META = [{"game_id": "0042500101", "season": "2025-26", "game_type": "playoffs", "date": "2026-05-09"},
        {"game_id": "0022500001", "season": "2025-26", "game_type": "regular_season", "date": "2025-10-21"}]


def test_check_inputs_accepts_only_the_explained_truncation():
    foul_stage1.check_inputs(clean_espn(), META, {"ok": True, "failures": []})


@pytest.mark.parametrize("mutate,match", [
    (lambda e, r: e["errors"].append({"reason": "raw response hash mismatch"}), "verification errors"),
    (lambda e, r: e["date_disagreements"].append({"game_id": "x"}), "date_disagreements"),
    (lambda e, r: e["home_away_disagreements"].append({"game_id": "x"}), "home_away_disagreements"),
    (lambda e, r: e["missing_in_espn"].append({"game_id": "x"}), "missing_in_espn"),
    (lambda e, r: e["metadata_outside_cohorts"].append({"season": "2019-20"}), "metadata_outside_cohorts"),
    (lambda e, r: e["missing_in_metadata"][0].update(date="2026-05-09"), "allowlist"),
    (lambda e, r: e["missing_in_metadata"][0].update(game_type="regular_season"), "allowlist"),
    (lambda e, r: r.update(ok=False), "not ok"),
    (lambda e, r: r.update(failures=[{"error": "x"}]), "not ok"),
])
def test_check_inputs_refuses(mutate, match):
    espn, receipt = clean_espn(), {"ok": True, "failures": []}
    mutate(espn, receipt)
    with pytest.raises(foul_stage1.Stage1Error, match=match):
        foul_stage1.check_inputs(espn, META, receipt)


def census_entry(**extra):
    entry = {"archive": "cdnnba_2024.tar.xz", "season": "2024-25", "game_type": "regular_season", "sha256": "a" * 64,
             "games": 1230, "unsupported_label_games": {"foul/": 1}, "first_time_actual_utc": None,
             "last_time_actual_utc": None, "last_edited_utc": None}
    return {**entry, **extra}


def test_label_census_keeps_games_with_label_only():
    foul_stage1.check_label_census([census_entry()])  # games containing a label are exclusion counts
    with pytest.raises(foul_stage1.Stage1Error, match="undeclared keys"):
        foul_stage1.check_label_census([census_entry(unsupported_label_events={"heave/": 1100})])
    with pytest.raises(foul_stage1.Stage1Error):
        foul_stage1.assert_outcome_free({"x": {"foul/offensive": 3}})  # foul events, outside a games count
    with pytest.raises(foul_stage1.Stage1Error):
        foul_stage1.assert_outcome_free({"label_events": {"heave/": 3}})
    with pytest.raises(foul_stage1.Stage1Error):
        foul_stage1.assert_outcome_free({"counted_events": 3})


def test_crew_section_counts_and_unknown_reasons():
    meta = [{"season": "2025-26", "game_type": "playoffs", "crew_source": s} for s in ("pbp", "pbp", "unknown")]
    report = {"rule": "r", "pbp_ignored_action_types": ["instantreplay"], "agreement": {}, "unknown_crew_games": {},
              "pbp_official_ids_never_in_assignments": {}, "pbp_id_swap_evidence": [],
              "crew_sources": {"2025-26|playoffs": {"reason:pbp": 2, "reason:pbp_more_than_3": 1}}}
    section = foul_stage1.crew_section(report, meta)
    cohort = section["crew_source_counts"]["2025-26|playoffs"]
    assert (cohort["pbp"], cohort["unknown"], cohort["unknown_reasons"]) == (2, 1, {"pbp_more_than_3": 1})
    assert {"crew_pbp", "n_pbp_officials", "crew_known", "crew_source"} <= set(section["never_model_features"])
    report["crew_sources"]["2025-26|playoffs"] = {"reason:pbp": 2}
    with pytest.raises(foul_stage1.Stage1Error):
        foul_stage1.crew_section(report, meta)


def test_postponement_reports_strict_and_slack_id_ranges():
    games = [game("0022000180", "2021-01-10", "MIA", "BOS", "e180"),
             game("0022000188", "2021-01-10", "HOU", "BOS", "e188"),
             game("0022000179", "2021-02-20", "HOU", "OKC", "e179")]
    report = {"games": games, "noncompleted_or_excluded": [postponed("p", "2021-01-10", "HOU", "OKC")]}
    (link,) = foul_stage1.link_postponements(report, {})
    assert link["game_id"] == "0022000179" and link["link_method"] == "game_id_sequence"
    assert link["game_id_in_scheduled_date_id_range"] is False
    assert link["game_id_within_slack_of_scheduled_date_id_range"] is True


@pytest.fixture(scope="module")
def cohort_receipt(tmp_path_factory):
    """A real receipt from a fixture cohort run under the default parser (canonical_candidate_v8)."""
    from test_foul_cohort import setup
    from whistle_research import foul_cohort
    root = tmp_path_factory.mktemp("cohort")
    metadata, _ = setup(root)
    return foul_cohort.run(metadata, root / "out", root, workers=1)


def _tamper(receipt, path, value):
    out = json.loads(json.dumps(receipt))
    target = out
    for key in path[:-1]:
        target = target[key]
    if value is KeyError:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return out


def test_cohort_parser_provenance_accepts_the_current_bytes(cohort_receipt):
    assert foul_stage1.check_cohort_parser(cohort_receipt) == "canonical_candidate_v8"


@pytest.mark.parametrize("path, value, match", [
    (("parser", "module_sha256"), "0" * 64, "parser hash differs"),
    (("parser_sha256",), "0" * 64, "parser hash differs"),
    (("module_sha256", "foul_parser"), "0" * 64, r"other bytes of \['foul_parser'\]"),
    (("module_sha256", "possessions"), "f" * 64, r"other bytes of \['possessions'\]"),
    (("module_sha256", "foul_cohort"), "0" * 64, r"other bytes of \['foul_cohort'\]"),
    (("module_sha256", "team_fouls"), KeyError, "module set differs"),
    (("module_sha256", "extra"), "0" * 64, "module set differs"),
    (("parser", "wraps", "sha256"), "0" * 64, "differs from the parser registry"),
    (("parser", "module"), "possessions", "differs from the parser registry"),
    (("parser", "normalization"), [], "differs from the parser registry"),
    (("parser_version",), "canonical_candidate_v9", "unknown parser"),
    (("schema_version",), "foul-cohort-v1", "not foul-cohort-v2"),
])
def test_cohort_parser_provenance_refuses_each_tampered_field(cohort_receipt, path, value, match):
    """A cohort built by other parser code is never published under the parser's name (fail closed)."""
    with pytest.raises(foul_stage1.Stage1Error, match=match):
        foul_stage1.check_cohort_parser(_tamper(cohort_receipt, path, value))


def test_cohort_parser_provenance_refuses_changed_files_and_base(cohort_receipt, tmp_path, monkeypatch):
    from pathlib import Path
    from whistle_research import foul_cohort, possessions
    here = Path(foul_stage1.__file__).parent
    for name in foul_cohort.MODULES:
        (tmp_path / f"{name}.py").write_bytes((here / f"{name}.py").read_bytes())
    assert foul_stage1.check_cohort_parser(cohort_receipt, tmp_path) == "canonical_candidate_v8"
    (tmp_path / "foul_parser.py").write_bytes((here / "foul_parser.py").read_bytes() + b"\n")
    with pytest.raises(foul_stage1.Stage1Error, match=r"other bytes of \['foul_parser'\]"):
        foul_stage1.check_cohort_parser(cohort_receipt, tmp_path)
    monkeypatch.setattr(possessions, "PARSER_VERSION", "canonical_candidate_v6")
    with pytest.raises(foul_stage1.Stage1Error, match="found canonical_candidate_v6"):
        foul_stage1.check_cohort_parser(cohort_receipt)
