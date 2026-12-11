"""canonical_candidate_v8: v7 plus the documented 2025-26 heave normalization, nothing else."""

import copy
from dataclasses import replace

import pytest

from test_features import event
from test_foul_cohort import ARCHIVE, CLEAN, COLUMNS, FLAGGED, clean_game, flagged_game, ledger, setup
from whistle_research import foul_cohort, foul_parser, possessions

GID = "0022500001"


def heave(n, clock="PT00M00.60S", period=1, **kw):
    """A 2025-26 feed heave as `reconcile.archive_games` yields it: blank subType, descriptor and
    shotResult (None), personId "0" (no player; not a blank, so it is not mapped to None), isFieldGoal 0."""
    return {**event(n, "heave", 100, 100, clock, "", period=period),
            **{"isFieldGoal": "0", "personId": "0", "shotResult": None, "descriptor": None}, **kw}


def legacy_miss(action):
    """The pre-2025-26 representation of the same play, which v7 supports."""
    return {**action, "actionType": "3pt", "subType": "Jump Shot", "shotResult": "Missed"}


def period_one(*middle):
    return [event(0, "period", None, None, "PT12M00S", "start"),
            event(1, "2pt", 100, 100, "PT11M40S", shotResult="Made"),
            event(2, "2pt", 200, 200, "PT11M20S", shotResult="Made"),
            *middle,
            event(20, "period", None, None, "PT00M00S", "end")]


def assert_equivalent_to_legacy(actions):
    """v8 on the heave feed == v7 on the same feed with the heave written the pre-2025-26 way."""
    legacy = [legacy_miss(a) if a["actionType"] == "heave" else a for a in actions]
    v8 = foul_parser.reconstruct(actions, GID, 100, 200)
    v7 = possessions.reconstruct(legacy, GID, 100, 200)
    assert v8.parser_version == "canonical_candidate_v8" and v7.parser_version == "canonical_candidate_v7"
    assert (v8.events, v8.possessions, v8.unassigned_action_numbers) == (v7.events, v7.possessions,
                                                                         v7.unassigned_action_numbers)
    normalized = tuple(i for i in v8.issues if i.code == foul_parser.NORMALIZED)
    assert all(not i.blocking for i in normalized)
    assert v8.issues == (*normalized, *v7.issues)
    assert not any(i.code == "unsupported_label" for i in v8.issues)
    return v8, v7


def test_missed_heave_becomes_the_legacy_missed_three_and_keeps_every_other_field():
    action = heave(10, qualifiers="fromturnover", shotDistance="61.2", teamTricode="HOM")
    source = copy.deepcopy(action)
    start = event(0, "period", None, None, "PT12M00S", "start")
    actions, issues = foul_parser.normalize_actions([start, action])
    assert action == source  # the source row is never mutated
    assert actions[0] is start
    assert actions[1] == {**source, "actionType": "3pt", "subType": "Jump Shot", "shotResult": "Missed"}
    assert actions[1]["personId"] == "0" and actions[1]["isFieldGoal"] == "0"  # kept, never re-attributed
    assert [(i.code, i.action_number, i.blocking) for i in issues] == [(foul_parser.NORMALIZED, 10, False)]
    # An explicit "Missed" result is accepted too.
    actions, issues = foul_parser.normalize_actions([event(9, "period", None, None, "PT12M00S", "start"),
                                                     heave(10, shotResult="Missed")])
    assert actions[1]["actionType"] == "3pt" and issues[0].code == foul_parser.NORMALIZED


@pytest.mark.parametrize("change, reason", [
    ({"shotResult": "Made"}, "shotResult is neither blank nor missed"),  # a made heave label is not guessed
    ({"scoreHome": 15}, "score changed on the attempt"),                  # the attempt scored: not a miss
    ({"subType": "Jump Shot"}, "subType is not blank"),
    ({"teamId": None}, "no teamId"),
    ({"scoreAway": None}, "score fields absent"),
])
def test_heave_without_the_evidence_of_a_miss_stays_blocking(change, reason):
    actions = period_one(heave(10, **change), event(11, "rebound", 100, 100, "PT00M00.60S", "offensive",
                                                    qualifiers="team", shotActionNumber="10"))
    normalized, issues = foul_parser.normalize_actions(actions)
    assert normalized[3] is actions[3] and normalized[3]["actionType"] == "heave"
    assert [(i.code, i.detail, i.blocking) for i in issues] == [
        (foul_parser.NOT_NORMALIZED, f"heave/ kept unsupported: {reason}", False)]
    if change.get("teamId", 1) is None:
        return  # a teamless control event fails v7 structurally before labels matter
    label = "heave/" + str(change.get("subType", "")).lower()
    result = foul_parser.reconstruct(actions, GID, 100, 200)
    assert any(i.code == "unsupported_label" and i.detail == label and i.blocking for i in result.issues)
    assert foul_cohort.blocking_issue_codes(result).split("|").count(f"unsupported_label:{label}") == 1


def test_made_end_of_period_shot_is_an_ordinary_three_and_untouched():
    made = event(10, "3pt", 100, 100, "PT00M00.60S", "Jump Shot", shotResult="Made", scoreHome=15)
    actions = period_one(made)
    normalized, issues = foul_parser.normalize_actions(actions)
    assert issues == () and all(a is b for a, b in zip(normalized, actions))
    v8 = foul_parser.reconstruct(actions, GID, 100, 200)
    v7 = possessions.reconstruct(actions, GID, 100, 200)
    assert replace(v8, parser_version=v7.parser_version) == v7


def test_heave_at_period_end_followed_by_period_end():
    v8, _ = assert_equivalent_to_legacy(period_one(heave(10, clock="PT00M00.00S")))
    last = v8.possessions[-1]
    assert last.boundary_reason == "period_end" and last.complete and not last.audit_flags
    assert last.event_action_numbers == (10, 20)


def test_heave_followed_by_team_offensive_rebound_then_period_end():
    rebound = event(11, "rebound", 100, 100, "PT00M00.00S", "offensive", qualifiers="team", shotActionNumber="10")
    v8, _ = assert_equivalent_to_legacy(period_one(heave(10, clock="PT00M00.40S"), rebound))
    last = v8.possessions[-1]
    assert last.event_action_numbers == (10, 11, 20) and last.boundary_reason == "period_end" and last.complete


def test_heave_followed_by_defensive_rebound_changes_control():
    rebound = event(11, "rebound", 200, 200, "PT00M00.20S", "defensive", shotActionNumber="10")
    v8, _ = assert_equivalent_to_legacy(period_one(heave(10, clock="PT00M01.10S"), rebound))
    assert [p.offense_team_id for p in v8.possessions[-2:]] == [100, 200]
    assert v8.possessions[-1].boundary_reason == "period_end"


def test_v8_equals_v7_on_actions_without_a_heave():
    for actions in (clean_game(), flagged_game(), period_one()):
        normalized, issues = foul_parser.normalize_actions(actions)
        assert issues == () and all(a is b for a, b in zip(normalized, actions, strict=True))
        v8 = foul_parser.reconstruct(actions, CLEAN, 100, 200, "a" * 64)
        v7 = possessions.reconstruct(actions, CLEAN, 100, 200, "a" * 64)
        assert v8.parser_version == "canonical_candidate_v8"
        assert replace(v8, parser_version=v7.parser_version) == v7
        meta = {"home": "HOM", "away": "AWY"}
        game = foul_parser.reconstruct_game("canonical_candidate_v8", actions, CLEAN, meta, "a" * 64)
        base = foul_parser.reconstruct_game("canonical_candidate_v7", actions, CLEAN, meta, "a" * 64)
        assert base == v7 and replace(game, parser_version=v7.parser_version) == v7


def test_unknown_parser_name_is_refused(tmp_path):
    with pytest.raises(foul_parser.ParserError, match="unknown parser"):
        foul_parser.parser_spec("canonical_candidate_v9")
    with pytest.raises(foul_parser.ParserError, match="unknown parser"):
        foul_parser.reconstruct_game("v8", clean_game(), CLEAN, {"home": "HOM", "away": "AWY"}, "a" * 64)
    metadata, _ = setup(tmp_path)
    with pytest.raises(foul_cohort.CohortError, match="unknown parser"):
        foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1, parser="canonical_candidate_v9")
    assert not (tmp_path / "out").exists()
    from whistle_research import foul_guard
    was_installed = foul_guard.is_installed()
    try:  # main() installs the legacy-outcome guard; leave the process as it was
        with pytest.raises(SystemExit):
            foul_cohort.main(["--metadata", str(metadata), "--output", str(tmp_path / "out2"), "--root",
                              str(tmp_path), "--parser", "canonical_candidate_v9"])
    finally:
        if not was_installed:
            foul_guard.uninstall()
    assert not (tmp_path / "out2").exists()


def test_base_parser_bytes_and_registry_are_pinned(tmp_path):
    assert foul_parser.verify_base() == foul_parser.BASE_PARSER_SHA256
    (tmp_path / "possessions.py").write_text("PARSER_VERSION = 'canonical_candidate_v7'\n")
    with pytest.raises(foul_parser.ParserError, match="wraps canonical_candidate_v7"):
        foul_parser.verify_base(tmp_path)
    spec = foul_parser.parser_spec("canonical_candidate_v8")
    assert spec["wraps"]["sha256"] == foul_parser.BASE_PARSER_SHA256
    assert foul_parser.normalized_labels("canonical_candidate_v8") == {"heave/"}
    assert foul_parser.normalized_labels("canonical_candidate_v7") == frozenset()
    assert foul_parser.DEFAULT_PARSER == foul_parser.PARSER_VERSION == "canonical_candidate_v8"


def test_every_v8_entry_point_refuses_an_unpinned_base(monkeypatch):
    """`reconstruct` and `reconstruct_game` (not only the cohort CLI) refuse other v7 bytes."""
    actions, meta = period_one(heave(10)), {"home": "HOM", "away": "AWY"}
    pinned = foul_parser.BASE_PARSER_SHA256
    assert foul_parser.reconstruct(actions, GID, 100, 200).parser_version == "canonical_candidate_v8"
    monkeypatch.setattr(foul_parser, "BASE_PARSER_SHA256", "0" * 64)
    with pytest.raises(foul_parser.ParserError, match="wraps canonical_candidate_v7"):
        foul_parser.reconstruct(actions, GID, 100, 200)
    with pytest.raises(foul_parser.ParserError, match="wraps canonical_candidate_v7"):
        foul_parser.reconstruct_game("canonical_candidate_v8", actions, GID, meta, "a" * 64)
    # v7 itself is not a wrapper; its bytes are bound by the receipt's module hashes instead.
    assert foul_parser.reconstruct_game("canonical_candidate_v7", actions, GID, meta, "a" * 64).parser_version \
        == "canonical_candidate_v7"
    monkeypatch.setattr(foul_parser, "BASE_PARSER_SHA256", pinned)
    monkeypatch.setattr(foul_parser, "_VERIFIED_BASE", None)  # a fresh process: the check runs again
    monkeypatch.setattr(possessions, "PARSER_VERSION", "canonical_candidate_v6")
    with pytest.raises(foul_parser.ParserError, match="found canonical_candidate_v6"):
        foul_parser.reconstruct(actions, GID, 100, 200)


def test_prepare_is_the_pure_normalization_step():
    actions = period_one(heave(10))
    assert foul_parser.prepare("canonical_candidate_v8", actions) == foul_parser.normalize_actions(actions)
    same, issues = foul_parser.prepare("canonical_candidate_v7", actions)
    assert issues == () and all(a is b for a, b in zip(same, actions, strict=True))
    with pytest.raises(foul_parser.ParserError, match="unknown parser"):
        foul_parser.prepare("canonical_candidate_v9", actions)


def heave_game(end_clock="PT00M00S", **change):
    """The cohort fixture game with an end-of-period-1 heave and its rebound (archive columns only).

    `end_clock` moves the period-1 end marker (after the rebound at 0.0 s); `change` edits the heave.
    """
    actions = clean_game()
    end = next(i for i, a in enumerate(actions) if a["actionNumber"] == 14)
    actions[end:end] = [{k: v for k, v in a.items() if k in COLUMNS}
                        for a in (heave(15, clock="PT00M00.50S", **change),
                                  event(16, "rebound", 100, 100, "PT00M00.00S", "offensive"))]
    for a in actions:
        if a["actionNumber"] == 14:
            a.update(orderNumber=17, clock=end_clock)
    return actions


@pytest.mark.parametrize("parser, status", [("canonical_candidate_v8", "included"),
                                            ("canonical_candidate_v7", "excluded")])
def test_cohort_run_under_each_parser(tmp_path, parser, status):
    metadata, _ = setup(tmp_path, games=[(CLEAN, heave_game())], metadata_ids=(CLEAN,))
    receipt = foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1, parser=parser)
    game = ledger(tmp_path / "out")[CLEAN]
    assert receipt["ok"] and receipt["parser_version"] == parser and game["status"] == status
    assert receipt["parser"]["module"] == ("foul_parser" if parser.endswith("v8") else "possessions")
    assert receipt["parser_sha256"] == receipt["module_sha256"][receipt["parser"]["module"]]
    if status == "excluded":
        assert game["blocking_issues"] == "unsupported_label:heave/" and receipt["parser"]["wraps"] is None
    else:
        assert game["blocking_issues"] == "" and receipt["parser"]["normalization"][0]["label"] == "heave/"
        assert receipt["normalization_games"]["2020-21|regular_season"] == {"heave_normalized": 1,
                                                                             "heave_not_normalized": 0}
    assert ARCHIVE in receipt["archives"]
    expected = [CLEAN] if parser.endswith("v8") else []
    assert receipt["normalization_game_ids"] == {"2020-21|regular_season": {"heave_normalized": expected,
                                                                            "heave_not_normalized": []}}


def test_heave_game_that_v7_then_fails_still_counts_as_normalized(tmp_path):
    """`0022501031`: heave, rebound at 0.0 s, period end stamped 0.3 s -> a v7 clock regression.

    The normalization is recorded before and independent of reconstruction, so the game is counted
    (and listed) as a heave game although it fails, and the counts agree with the label census.
    """
    from whistle_research import foul_stage1
    actions = heave_game(end_clock="PT00M00.30S")
    meta = {"season": "2020-21", "game_type": "regular_season", "home_tricode": "HOM", "away_tricode": "AWY",
            "home_team_id": 100, "away_team_id": 200, "game_id": CLEAN, "date": "2020-12-22", "incomplete": []}
    game = foul_cohort.process_game(CLEAN, actions, meta, ARCHIVE, "a" * 64)
    assert (game["status"], game["reasons"]) == ("failed", ["reconstruction_error"])
    assert "clock/period regression" in game["detail"] and game["normalizations"] == [foul_parser.NORMALIZED]
    assert foul_cohort.process_game(CLEAN, actions, meta, ARCHIVE, "a" * 64,
                                    "canonical_candidate_v7")["normalizations"] == []
    # A successful heave game records the same codes the reconstruction itself carries.
    ok = foul_cohort.process_game(CLEAN, heave_game(), meta, ARCHIVE, "a" * 64)
    assert ok["status"] == "included" and ok["normalizations"] == [foul_parser.NORMALIZED]
    metadata, _ = setup(tmp_path, games=[(CLEAN, actions)], metadata_ids=(CLEAN,))
    receipt = foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1)
    assert receipt["ok"] and ledger(tmp_path / "out")[CLEAN]["status"] == "failed"
    assert receipt["normalization_games"]["2020-21|regular_season"] == {"heave_normalized": 1,
                                                                         "heave_not_normalized": 0}
    assert receipt["normalization_game_ids"]["2020-21|regular_season"]["heave_normalized"] == [CLEAN]
    entry = foul_stage1.scan_labels(str(tmp_path), ARCHIVE)
    assert entry["normalized_label_games"] == {"heave/": 1}
    assert entry["normalization_games"] == {"heave_normalized": 1, "heave_not_normalized": 0}
    foul_stage1.check_normalization_agreement([entry], receipt)
    # The pre-fix accounting (normalizations recorded only after a successful reconstruction) is refused.
    stale = {**receipt, "normalization_games": {"2020-21|regular_season": {"heave_normalized": 0,
                                                                            "heave_not_normalized": 0}}}
    with pytest.raises(foul_stage1.Stage1Error, match="census finds 1 heave_normalized games, the cohort 0"):
        foul_stage1.check_normalization_agreement([entry], stale)


def test_normalization_agreement_allows_only_unledgered_archive_games(tmp_path):
    """An archive-only game may hold a heave the cohort never ledgers; the cohort may never count more."""
    from test_foul_cohort import EXTRA
    from whistle_research import foul_stage1
    metadata, _ = setup(tmp_path, games=[(CLEAN, clean_game()), (EXTRA, heave_game())], metadata_ids=(CLEAN,))
    receipt = foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1)
    entry = foul_stage1.scan_labels(str(tmp_path), ARCHIVE)
    assert receipt["archive_games_absent_from_metadata"] == {ARCHIVE: [EXTRA]}
    assert entry["normalization_games"]["heave_normalized"] == 1
    assert receipt["normalization_games"]["2020-21|regular_season"]["heave_normalized"] == 0
    foul_stage1.check_normalization_agreement([entry], receipt)
    more = {**receipt, "normalization_games": {"2020-21|regular_season": {"heave_normalized": 2,
                                                                           "heave_not_normalized": 0}}}
    with pytest.raises(foul_stage1.Stage1Error, match="census finds 1"):
        foul_stage1.check_normalization_agreement([entry], more)


@pytest.mark.parametrize("parser, change, normalized, unsupported", [
    ("canonical_candidate_v8", {}, {"heave/": 1}, {}),
    ("canonical_candidate_v7", {}, {}, {"heave/": 1}),
    # A heave v8 refuses to rewrite is what v7 sees: unsupported, never counted as normalized.
    ("canonical_candidate_v8", {"shotResult": "Made"}, {}, {"heave/": 1}),
    ("canonical_candidate_v8", {"subType": "Jump Shot"}, {}, {"heave/jump shot": 1}),
])
def test_stage1_label_census_separates_normalized_from_unsupported(tmp_path, parser, change, normalized,
                                                                   unsupported):
    from whistle_research import foul_stage1
    setup(tmp_path, games=[(CLEAN, heave_game(**change)), ("0022000009", clean_game())], metadata_ids=(CLEAN,))
    entry = foul_stage1.scan_labels(str(tmp_path), ARCHIVE, parser)
    assert (entry["games"], entry["parser"]) == (2, parser)
    assert entry["normalized_label_games"] == normalized and entry["unsupported_label_games"] == unsupported
    foul_stage1.check_label_census([entry])
    with pytest.raises(foul_stage1.Stage1Error, match="integers"):
        foul_stage1.check_label_census([{**entry, "normalized_label_games": {"heave/": "1"}}])
    with pytest.raises(foul_parser.ParserError):
        foul_stage1.label_census(tmp_path, [ARCHIVE], 1, "canonical_candidate_v9")


def test_census_and_cohort_agree_on_refused_and_mixed_heave_games(tmp_path):
    """Census games == cohort games: a refused heave is unsupported in both; a game with a rewritten
    and a refused heave counts in both columns and stays blocked."""
    from whistle_research import foul_stage1
    refused, mixed = heave_game(shotResult="Made"), heave_game()
    end = next(i for i, a in enumerate(mixed) if a["actionNumber"] == 24)  # period-2 end marker
    mixed[end:end] = [{k: v for k, v in heave(25, clock="PT00M00.50S", period=2, shotResult="Made").items()
                       if k in COLUMNS}]
    mixed[end + 1]["orderNumber"] = 26
    metadata, _ = setup(tmp_path, games=[(CLEAN, refused), (FLAGGED, mixed)], metadata_ids=(CLEAN, FLAGGED))
    entry = foul_stage1.scan_labels(str(tmp_path), ARCHIVE)
    assert entry["normalized_label_games"] == {"heave/": 1} and entry["unsupported_label_games"] == {"heave/": 2}
    receipt = foul_cohort.run(metadata, tmp_path / "out", tmp_path, workers=1)
    games = ledger(tmp_path / "out")
    assert receipt["normalization_game_ids"]["2020-21|regular_season"] == {
        "heave_normalized": [FLAGGED], "heave_not_normalized": [CLEAN, FLAGGED]}
    for gid in (CLEAN, FLAGGED):
        assert games[gid]["status"] == "excluded"
        assert "unsupported_label:heave/" in games[gid]["blocking_issues"].split("|")
    assert entry["normalization_games"] == {"heave_normalized": 1, "heave_not_normalized": 2}
    foul_stage1.check_normalization_agreement([entry], receipt)
