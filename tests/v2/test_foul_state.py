"""Stage 2 snapshot pass (`foul_state`): possession-start state, deletion invariance, target separation.

Real-data tests read one 2020-21 game (a development season) from the hash-verified archive and
skip when the archive is absent. No test prints or summarizes outcomes of a protected season.
"""

import csv
from dataclasses import replace
import hashlib
import io
import json
import math
from pathlib import Path
import tarfile

import pandas as pd
import pytest

from test_features import event
from whistle_research import foul_archives, foul_cohort, foul_guard, foul_lock, foul_parser, foul_state, reconcile

ROOT = Path(__file__).resolve().parents[2]
GID = "0022000001"
ARCHIVE = "cdnnba_2020.tar.xz"
HOME, AWAY = 100, 200
META = {"game_id": GID, "season": "2020-21", "game_type": "regular_season", "date": "2020-12-22",
        "home_team_id": HOME, "away_team_id": AWAY, "home_tricode": "HOM", "away_tricode": "AWY",
        "archive": ARCHIVE, "archive_sha256": "a" * 64, "incomplete": []}


def act(n, kind, team, owner, clock, sub="", period=1, home=12, away=9, **kw):
    return event(n, kind, team, owner, clock, sub, period=period, scoreHome=home, scoreAway=away, **kw)


def synthetic_game():
    """Four periods; period 1 covers every start type, subs, a counted start foul and an and-trip."""
    a = [
        act(1, "period", None, None, "PT12M00S", "start", home=0, away=0),
        act(2, "jumpball", HOME, HOME, "PT11M58S", "recovered", home=0, away=0, personId=3, descriptor="startperiod",
            jumpBallWonPersonId=5, jumpBallLostPersonId=15, jumpBallRecoverdPersonId=3),
        act(3, "2pt", HOME, HOME, "PT11M40S", "Jump Shot", home=2, away=0, personId=1, assistPersonId=2,
            shotResult="Made", shotDistance=2.0),
        act(4, "timeout", AWAY, AWAY, "PT11M40S", "full", home=2, away=0),
        act(5, "substitution", AWAY, AWAY, "PT11M40S", "out", home=2, away=0, personId=15),
        act(6, "substitution", AWAY, AWAY, "PT11M40S", "in", home=2, away=0, personId=16),
        act(7, "3pt", AWAY, AWAY, "PT11M20S", "Jump Shot", home=2, away=0, personId=11, shotResult="Missed",
            shotDistance=25.0),
        act(8, "rebound", HOME, HOME, "PT11M18S", "defensive", home=2, away=0, personId=4),
        act(9, "turnover", HOME, HOME, "PT11M05S", "bad pass", home=2, away=0, personId=4, stealPersonId=12),
        act(10, "steal", AWAY, AWAY, "PT11M05S", home=2, away=0, personId=12),
        act(11, "foul", HOME, AWAY, "PT10M58S", "personal", home=2, away=0, personId=2, descriptor="shooting",
            foulDrawnPersonId=13, foulPersonalTotal=1, qualifiers="2freethrow"),
        act(12, "freethrow", AWAY, AWAY, "PT10M58S", "1 of 2", home=2, away=1, personId=13, shotResult="Made"),
        act(13, "freethrow", AWAY, AWAY, "PT10M58S", "2 of 2", home=2, away=1, personId=13, shotResult="Missed"),
        act(14, "rebound", HOME, HOME, "PT10M56S", "defensive", home=2, away=1, personId=5),
        act(15, "foul", HOME, HOME, "PT10M40S", "offensive", home=2, away=1, personId=5, foulDrawnPersonId=14,
            foulPersonalTotal=1),
        act(16, "turnover", HOME, HOME, "PT10M40S", "offensive foul", home=2, away=1, personId=5),
        act(17, "2pt", AWAY, AWAY, "PT10M20S", "Layup", home=2, away=3, personId=16, shotResult="Made",
            shotDistance=1.0),
        act(18, "foul", AWAY, HOME, "PT10M10S", "personal", home=2, away=3, personId=12, foulDrawnPersonId=1,
            foulPersonalTotal=1),
        act(19, "2pt", HOME, HOME, "PT09M55S", "Jump Shot", home=2, away=3, personId=1, shotResult="Missed",
            shotDistance=15.0),
        act(20, "rebound", HOME, HOME, "PT09M53S", "offensive", home=2, away=3, personId=3),
        act(21, "3pt", HOME, HOME, "PT09M50S", "Jump Shot", home=5, away=3, personId=2, shotResult="Made",
            shotDistance=24.0),
        act(22, "turnover", AWAY, AWAY, "PT09M30S", "traveling", home=5, away=3, personId=14),
        act(23, "2pt", HOME, HOME, "PT09M10S", "Layup", home=7, away=3, personId=1, shotResult="Made",
            shotDistance=3.0),
        act(24, "period", None, None, "PT00M00S", "end", home=7, away=3),
    ]
    score = [7, 3]
    for period in (2, 3):
        b = period * 100
        a += [act(b, "period", None, None, "PT12M00S", "start", period=period, home=score[0], away=score[1]),
              act(b + 1, "2pt", HOME, HOME, "PT11M00S", "Layup", period=period, home=score[0] + 2, away=score[1],
                  personId=1, shotResult="Made", shotDistance=2.0),
              act(b + 2, "foul", HOME, AWAY, "PT10M50S", "personal", period=period, home=score[0] + 2,
                  away=score[1], personId=2, foulDrawnPersonId=11, foulPersonalTotal=period),
              act(b + 3, "2pt", AWAY, AWAY, "PT10M00S", "Jump Shot", period=period, home=score[0] + 2,
                  away=score[1] + 2, personId=11, shotResult="Made", shotDistance=18.0),
              act(b + 4, "period", None, None, "PT00M00S", "end", period=period, home=score[0] + 2,
                  away=score[1] + 2)]
        score = [score[0] + 2, score[1] + 2]
    a += [
        act(400, "period", None, None, "PT12M00S", "start", period=4, home=99, away=95),
        act(401, "2pt", HOME, HOME, "PT02M50S", "Layup", period=4, home=99, away=95, personId=1,
            shotResult="Missed", shotDistance=2.0),
        act(402, "rebound", AWAY, AWAY, "PT02M48S", "defensive", period=4, home=99, away=95, personId=11),
        act(403, "3pt", AWAY, AWAY, "PT02M30S", "Jump Shot", period=4, home=99, away=98, personId=11,
            shotResult="Made", shotDistance=26.0),
        act(404, "2pt", HOME, HOME, "PT00M20S", "Jump Shot", period=4, home=101, away=98, personId=2,
            shotResult="Made", shotDistance=12.0),
        act(405, "timeout", AWAY, AWAY, "PT00M20S", "full", period=4, home=101, away=98),
        act(406, "foul", HOME, AWAY, "PT00M15S", "personal", period=4, home=101, away=98, personId=3,
            descriptor="take", foulDrawnPersonId=12, foulPersonalTotal=1, qualifiers="2freethrow"),
        act(407, "freethrow", AWAY, AWAY, "PT00M15S", "1 of 2", period=4, home=101, away=99, personId=12,
            shotResult="Made"),
        act(408, "freethrow", AWAY, AWAY, "PT00M15S", "2 of 2", period=4, home=101, away=100, personId=12,
            shotResult="Made"),
        act(409, "2pt", HOME, HOME, "PT00M05S", "Layup", period=4, home=103, away=100, personId=1,
            shotResult="Made", shotDistance=1.0),
        act(410, "period", None, None, "PT00M00S", "end", period=4, home=103, away=100),
        act(411, "game", None, None, "PT00M00S", "end", period=4, home=103, away=100),
    ]
    return a


def cohort_inputs(actions, meta=META):
    """Selected rows and team-foul states exactly as the Stage 1 cohort builds them."""
    game = foul_cohort.process_game(meta["game_id"], actions, meta, meta["archive"], meta["archive_sha256"])
    assert game["status"] == "included", game["reasons"]
    return game["rows"], game["states"]


def reconstruction(actions, meta=META):
    return foul_parser.reconstruct_game(foul_state.PARSER, actions, meta["game_id"],
                                        {"home": meta["home_tricode"], "away": meta["away_tricode"]},
                                        meta["archive_sha256"])


def anchors_of(result):
    position = {e.action_number: i for i, e in enumerate(result.events)}
    anchors = [foul_state.Anchor(p.possession_number, position[p.start_action_number], p.period,
                                 p.offense_team_id, p.defense_team_id) for p in result.possessions]
    counted = {n for p in result.possessions for n in p.counted_foul_action_numbers}
    return anchors, counted


def mutate_start(e):
    """Change the start event's type and content (a foul becomes a made 3 and vice versa)."""
    raw = json.loads(e.raw_json)
    if e.kind == "foul":
        raw.update(actionType="3pt", subType="Jump Shot", shotResult="Made", personId="999", descriptor="")
        return replace(e, kind="3pt", subtype="jump shot", shot_result="made", raw_json=json.dumps(raw))
    raw.update(actionType="foul", subType="personal", descriptor="shooting", personId="998", foulPersonalTotal="6",
               foulDrawnPersonId="997")
    return replace(e, kind="foul", subtype="personal", shot_result="", raw_json=json.dumps(raw))


def assert_deletion_invariance(result, ks):
    """Deleting every event at/after possession k's start leaves possessions 1..k unchanged."""
    anchors, counted = anchors_of(result)
    home, away = result.home_team_id, result.away_team_id
    full = foul_state.snapshot_pass(result.events, anchors, counted, home, away)
    assert len(full) == len(anchors)
    checked = 0
    for k in ks:
        cut = anchors[k - 1].index
        truncated = foul_state.snapshot_pass(result.events[:cut], anchors[:k], counted, home, away)
        assert truncated == full[:k], f"possession {k} depends on events at or after its start"
        events = list(result.events)
        events[cut] = mutate_start(events[cut])
        mutated = foul_state.snapshot_pass(events, anchors, counted, home, away)
        assert mutated[:k] == full[:k], f"start event of possession {k} influences its own features"
        start = result.events[cut].action_number
        flipped = foul_state.snapshot_pass(result.events, anchors, counted ^ {start}, home, away)
        assert flipped[:k] == full[:k], f"counted status of possession {k}'s start event leaks into it"
        checked += 1
    return full, checked


# ----------------------------------------------------------------------------- synthetic game

def test_synthetic_game_is_an_included_cohort_game():
    rows, states = cohort_inputs(synthetic_game())
    assert len(rows) == len(states) == 18


def test_deletion_invariance_synthetic_every_possession():
    result = reconstruction(synthetic_game())
    full, checked = assert_deletion_invariance(result, range(1, len(result.possessions) + 1))
    assert checked == len(result.possessions) == 18
    # Positive control: the truncation really removes later information.
    anchors, counted = anchors_of(result)
    assert full[7]["lag_1"] == 1 and full[6]["def_committed_so_far"] == 0


def test_lags_read_only_previous_possessions():
    result = reconstruction(synthetic_game())
    anchors, counted = anchors_of(result)
    home, away = result.home_team_id, result.away_team_id
    full = foul_state.snapshot_pass(result.events, anchors, counted, home, away)
    indicator = [p.foul_indicator for p in result.possessions]
    for k, state in enumerate(full):
        for lag in range(1, foul_state.N_LAGS + 1):
            assert state[f"lag_{lag}"] == (indicator[k - lag] if k - lag >= 0 else None)
    # Removing possession 7's counted foul changes nothing up to 7 and lag_1 of possession 8.
    seventh = set(result.possessions[6].counted_foul_action_numbers)
    assert seventh
    changed = foul_state.snapshot_pass(result.events, anchors, counted - seventh, home, away)
    assert changed[:7] == full[:7]
    assert (full[7]["lag_1"], changed[7]["lag_1"]) == (1, 0)
    assert (full[7]["recent_foul"], changed[7]["recent_foul"]) == (1, 0)


def test_synthetic_features_by_hand():
    rows, states = cohort_inputs(synthetic_game())
    built = foul_state.build_game(synthetic_game(), META, rows, states)
    state = {r["possession_number"]: r for r in built[0]}
    s = state[1]
    assert (s["prev_end"], s["after_timeout"], s["prev_possession_seconds"]) == ("period_start", 0, None)
    assert s["game_possessions_so_far"] == 0 and s["game_foul_rate_so_far"] is None and s["recent_foul"] is None
    assert s["def_players"] is None and s["lineup_known"] == 0
    s = state[2]  # after a made basket and a dead-ball timeout
    assert (s["prev_end"], s["after_timeout"], s["prev_possession_seconds"]) == ("made_fg", 1, 20.0)
    assert state[3]["prev_end"] == "missed_fg" and state[3]["after_timeout"] == 0
    assert state[4]["prev_end"] == "turnover_live"
    s = state[5]  # after the missed last free throw of a counted shooting foul by the home team
    assert s["prev_end"] == "missed_ft_last" and (s["lag_1"], s["lag_2"], s["recent_foul"]) == (1, 0, 1)
    assert (s["def_committed_so_far"], s["off_committed_so_far"], s["foul_differential"]) == (0, 1, -1)
    assert s["game_foul_rate_so_far"] == 0.25
    assert (s["defense_team_fouls"], s["offense_team_fouls"]) == (0, 1)
    s = state[6]  # after an offensive foul; both prefix lineups now fully recorded
    assert s["prev_end"] == "offensive_foul"
    assert s["def_players"] == (1, 2, 3, 4, 5) and s["off_players"] == (11, 12, 13, 14, 16)
    assert (s["def_max_pf"], s["def_sum_pf"], s["def_in_trouble"], s["off_max_pf"]) == (1, 2, 0, 0)
    s = state[7]  # starts with the away team's counted foul: its own foul is not in its state
    assert s["def_committed_so_far"] == 0 and s["recent_foul"] == 0
    assert state[8]["prev_end"] == "made_fg" and state[8]["def_committed_so_far"] == 1
    assert [state[8][f"lag_{k}"] for k in range(1, 5)] == [1, 0, 0, 1]
    assert state[9]["prev_end"] == "turnover_dead"
    # Q4, 20 s left, defense (home) up exactly 3, timeout after the basket.
    s = next(r for r in built[0] if r["period"] == 4 and r["clock"] == 20.0)
    assert (s["offense_margin"], s["foul_up_3"], s["endgame_window"], s["late_close"]) == (-3, 1, 1, 1)
    assert (s["defense_trailing_late"], s["deficit_possessions"], s["after_timeout"]) == (0, 0, 1)
    # The defense's own possessions left: one per 28 s (Stage 2 review F7: both sides in own possessions).
    assert s["possessions_left_est"] == pytest.approx(20 / 28) and s["deficit_vs_time"] == pytest.approx(-20 / 28)
    assert s["game_seconds_left"] == 20.0 and s["fouls_to_give_defense"] == 1 and s["defense_last2min_foul"] == 0
    s = next(r for r in built[0] if r["period"] == 4 and r["clock"] == 170.0)  # 2:50, offense trails by 4
    assert (s["defense_trailing_late"], s["deficit_possessions"], s["foul_up_3"]) == (0, 0, 0)
    assert s["offense_margin"] == -4 and s["late_close"] == 0 and s["endgame_window"] == 1
    s = next(r for r in built[0] if r["period"] == 4 and r["clock"] == 150.0)  # 2:30, defense trails by 1
    assert (s["defense_trailing_late"], s["deficit_possessions"], s["offense_margin"]) == (1, 1, 1)
    assert s["deficit_vs_time"] == pytest.approx(1 - 150 / 28) and s["late_close"] == 0
    early = state[1]
    assert early["possessions_left_est"] is None and early["deficit_vs_time"] is None
    assert early["game_seconds_left"] == 3 * 720 + 720.0 and early["fouls_to_give_defense"] == 4


def test_synthetic_targets_and_tallies():
    rows, states = cohort_inputs(synthetic_game())
    _state, targets, players, teams, games = foul_state.build_game(synthetic_game(), META, rows, states)
    target = {t["possession_number"]: t for t in targets}
    assert [t["y_any"] for t in targets] == [r["outcome"] for r in rows]
    assert (target[4]["y_shooting"], target[4]["y_nonshooting"], target[4]["fouler_ids"],
            target[4]["drawer_ids"]) == (1, 0, [2], [13])
    assert (target[7]["y_shooting"], target[7]["y_nonshooting"], target[7]["fouler_ids"]) == (0, 1, [12])
    take = next(t for t in targets if t["fouler_ids"] == [3])
    assert (take["y_shooting"], take["y_nonshooting"]) == (0, 1)
    by_player = {p["person_id"]: p for p in players}
    # Retrospective lineups: every period-1 possession is known (all ten players recorded in the
    # period); periods 2-4 record too few players, so their events count for nobody (same
    # possessions in numerator and denominator).
    assert sum(p["def_poss"] for p in players) == sum(p["off_poss"] for p in players) == 5 * 9
    assert by_player[2]["fouls_committed"] == 1 and by_player[2]["team_id"] == HOME
    assert by_player[1]["fga"] == 3 and by_player[1]["fga_rim"] == 2 and by_player[1]["fga_distance_known"] == 3
    assert by_player[13]["fta"] == 2 and by_player[13]["ftm"] == 1 and by_player[2]["fg3a"] == 1
    assert by_player[4]["dreb"] == 1 and by_player[4]["tov"] == 1 and by_player[3]["oreb"] == 1
    assert by_player[12]["fouls_committed"] == 1 and by_player[1]["fouls_drawn"] == 1
    assert by_player[16]["def_poss"] > 0 and (by_player[15]["def_poss"], by_player[15]["off_poss"]) == (1, 0)
    team = {t["team_id"]: t for t in teams}
    assert team[HOME]["fouls_committed"] + team[AWAY]["fouls_committed"] == games[0]["counted_fouls"]
    assert team[HOME]["fouls_committed"] == games[0]["home_counted_fouls"] == team[AWAY]["fouls_drawn"]
    assert team[HOME]["def_poss"] + team[AWAY]["def_poss"] == games[0]["possessions"] == len(rows)


def test_retrospective_lineup_known_where_prefix_is_not():
    result = reconstruction(synthetic_game())
    anchors, _counted = anchors_of(result)
    retro = foul_state.retrospective_lineups(result.events, anchors, HOME, AWAY)
    assert retro[0] == {HOME: (1, 2, 3, 4, 5), AWAY: (11, 12, 13, 14, 15)}
    assert retro[5][AWAY] == (11, 12, 13, 14, 16)


def test_build_game_fails_closed_on_misalignment():
    actions = synthetic_game()
    rows, states = cohort_inputs(actions)
    with pytest.raises(foul_state.StateError, match="align"):
        foul_state.build_game(actions, META, rows[:-1], states)
    with pytest.raises(foul_state.StateError, match="cover"):
        foul_state.build_game(actions, META, rows, {k: v for k, v in states.items() if k != 3})
    bad = [dict(r) for r in rows]
    bad[4]["outcome"] = 1 - bad[4]["outcome"]
    with pytest.raises(foul_state.StateError, match="differ"):
        foul_state.build_game(actions, META, bad, states)
    tampered = {k: dict(v) for k, v in states.items()}
    tampered[6]["offense_team_fouls"] = 3
    with pytest.raises(foul_state.StateError, match="team_fouls"):
        foul_state.build_game(actions, META, rows, tampered)
    tampered = {k: dict(v) for k, v in states.items()}
    tampered[6]["counted_foul_events"] = 2
    with pytest.raises(foul_state.StateError, match="n_counted"):
        foul_state.build_game(actions, META, rows, tampered)


def test_unknown_counted_foul_label_refuses():
    actions = synthetic_game()
    for a in actions:
        if a["actionNumber"] == 18:
            a["descriptor"] = "mystery"
    rows, states = cohort_inputs(actions)
    with pytest.raises(foul_state.StateError, match="unclassified counted foul label"):
        foul_state.build_game(actions, META, rows, states)


def test_target_separation_and_forbidden_predictors():
    actions = synthetic_game()
    rows, states = cohort_inputs(actions)
    built = foul_state.build_game(actions, META, rows, states)
    frame = foul_state.state_frame(built[0])
    assert tuple(frame.columns) == foul_state.STATE_COLUMNS
    assert not set(frame.columns) & (set(foul_state.TARGET_COLUMNS) | {"outcome", "counted_foul_events",
                                                                       "fouler_ids", "drawer_ids"})
    assert not any("foul_drawn" in c or c.startswith("y_") for c in frame.columns)
    foul_guard.assert_no_forbidden_predictors(frame.columns)
    predictors = [c for cols in foul_state.FEATURE_GROUPS.values() for c in cols]
    foul_guard.assert_no_forbidden_predictors(predictors)
    assert not {"game_id", "date", "season"} & set(predictors)
    for bad in ("outcome", "y_any", "counted_foul_events", "fouler_ids"):
        with pytest.raises((foul_state.StateError, foul_guard.ForbiddenPredictor)):
            foul_state.assert_state_columns([*frame.columns, bad])
    with pytest.raises(foul_state.StateError):
        foul_state.state_frame([{**built[0][0], "outcome": 1}])
    targets = foul_state.target_frame(built[1])
    assert tuple(targets.columns) == foul_state.TARGET_TABLE_COLUMNS
    assert frame["prev_end"].dtype.name == "category" and frame["clock"].dtype == "float64"
    assert frame["def_players"].iloc[0] is None and frame["recent_foul"].isna().iloc[0]


def test_prev_end_and_label_definitions():
    result = reconstruction(synthetic_game())
    by_n = {e.action_number: e for e in result.events}

    def category(n):
        return foul_state.prev_end_category(by_n[n], json.loads(by_n[n].raw_json))

    assert [category(n) for n in (3, 7, 9, 10, 12, 13, 15, 16, 20, 22, 2, 4, 5, 11)] == [
        "made_fg", "missed_fg", "turnover_live", "other", "other", "missed_ft_last", "offensive_foul",
        "offensive_foul", None, "turnover_dead", "jump_ball", None, None, None]
    assert category(408) == "made_ft_last" and category(8) == "other"
    for sub in ("defensive goaltending", "kicked ball", "lane", "jumpball"):   # never ends a possession itself
        violation = replace(by_n[3], kind="violation", subtype=sub, classification="control")
        assert foul_state.prev_end_category(violation, {}) is None
    assert foul_state.foul_label(by_n[11], json.loads(by_n[11].raw_json)) == "shooting"
    assert foul_state.foul_label(by_n[18], json.loads(by_n[18].raw_json)) == "nonshooting"


# ----------------------------------------------------------------------------- real 2020-21 game

def _real_game():
    try:
        verified = foul_cohort.verify_archive(ARCHIVE, ROOT)
    except foul_cohort.CohortError as exc:
        pytest.skip(f"2020-21 archive unavailable: {exc}")
    games, _sha = foul_cohort.load_metadata(ROOT / "research/foul_sources_2026_12_11/game_metadata.csv")
    meta = games[GID]
    assert meta["season"] in foul_archives.DEVELOPMENT
    with reconcile.verified_snapshot(verified["path"], verified["bytes"], verified["sha256"]) as snapshot:
        for gid, actions, _rows, _member in reconcile.archive_games(snapshot):
            if gid == GID:
                return actions, meta
    pytest.skip("game absent from the archive")


@pytest.fixture(scope="module")
def real_game():
    return _real_game()


def test_deletion_invariance_real_2020_21_game(real_game):
    actions, meta = real_game
    result = reconstruction(actions, meta)
    n = len(result.possessions)
    full, checked = assert_deletion_invariance(result, range(1, n + 1))
    assert checked == n > 150
    assert sum(s["lineup_known"] for s in full) > n / 2


def test_real_game_builds_and_matches_the_cohort(real_game):
    actions, meta = real_game
    rows, states = cohort_inputs(actions, meta)
    built = foul_state.build_game(actions, meta, rows, states)
    state, targets = built[0], built[1]
    assert [s["possession_number"] for s in state] == [r["possession_number"] for r in rows]
    assert [t["y_any"] for t in targets] == [r["outcome"] for r in rows]
    assert all(t["y_any"] == int(t["y_shooting"] or t["y_nonshooting"]) for t in targets)
    frame = foul_state.state_frame(state)
    assert frame["prev_end"].notna().all()
    audit = built[4][0]
    assert audit["audit_retro_fouler_in_def"] >= 0.95 * audit["audit_retro_def_known_fouls"] > 0


# ----------------------------------------------------------------------------- end to end

def _write_archive(path, games):
    columns = sorted({k for _gid, actions in games for a in actions for k in a} | {"gameId"})
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=columns)
    writer.writeheader()
    for gid, actions in games:
        writer.writerows({**a, "gameId": gid} for a in actions)
    raw = text.getvalue().encode()
    with tarfile.open(path, "w:xz") as archive:
        member = tarfile.TarInfo("events.csv")
        member.size = len(raw)
        archive.addfile(member, io.BytesIO(raw))
    return path.read_bytes()


def test_cli_end_to_end_on_a_synthetic_cohort(tmp_path):
    entry = foul_archives.ARCHIVES[ARCHIVE]
    cache = tmp_path / entry["cache"]
    cache.mkdir(parents=True)
    other = "0022000002"
    broken = synthetic_game()
    for a in broken:
        if a["actionNumber"] == 303:   # away basket while the home team has the ball: flagged, excluded
            a["possession"] = HOME
    data = _write_archive(cache / ARCHIVE, [(GID, synthetic_game()), (other, broken)])
    sha = hashlib.sha256(data).hexdigest()
    (tmp_path / entry["manifest"]).write_text(json.dumps([{"file": ARCHIVE, "bytes": len(data), "sha256": sha}]))
    metadata = tmp_path / "games.csv"
    with metadata.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(foul_cohort.METADATA_COLUMNS))
        writer.writeheader()
        for gid in (GID, other):
            writer.writerow({"game_id": gid, "season": "2020-21", "game_type": "regular_season", "postseason": 0,
                             "date": "2020-12-22", "home_team_id": HOME, "away_team_id": AWAY,
                             "home_tricode": "HOM", "away_tricode": "AWY", "archive": ARCHIVE,
                             "archive_sha256": sha})
    cohort = tmp_path / "cohort"
    assert foul_cohort.run(metadata, cohort, tmp_path, workers=1)["ok"]
    output = tmp_path / "state"
    receipt = foul_state.run(cohort, metadata, output, tmp_path, workers=1)
    assert receipt["ok"], receipt["failures"]
    assert (receipt["games_included"], receipt["games_built"], receipt["rows"]) == (1, 1, 18)
    # Only locked stores, the targets and the receipt: no per-archive part file survives or is written
    # (Stage 2 review spec-F4), and every outcome-bearing table is per season under locked/.
    assert sorted(p.name for p in output.iterdir()) == ["locked", "receipt.json", "targets"]
    assert sorted(p.name for p in (output / "locked").iterdir()) == sorted(foul_state.LOCKED_TABLES)
    for table in foul_state.LOCKED_TABLES:
        assert sorted(p.name for p in (output / "locked" / table).iterdir()) == ["2020-21.pkl", "manifest.json"]
    assert sorted(p.name for p in (output / "targets").iterdir()) == ["2020-21.pkl", "manifest.json"]
    foul_guard.install()
    try:
        with pytest.raises(foul_guard.TargetFileAccess):
            pd.read_pickle(output / "locked" / "state" / "2020-21.pkl")
        foul_guard.reset_violations()
        state = foul_lock.load_locked_frame(output, "state", ["2020-21"], purpose="unit test")
    finally:
        foul_guard.uninstall()
        foul_guard.reset_violations()
    targets = foul_lock.load_targets(output, ["2020-21"], purpose="unit test")
    assert tuple(targets.columns) == foul_state.TARGET_TABLE_COLUMNS
    assert receipt["targets"]["2020-21"]["rows"] == 18
    assert receipt["outputs"][foul_state.TARGETS_MANIFEST] == hashlib.sha256(
        (output / foul_state.TARGETS_MANIFEST).read_bytes()).hexdigest()
    assert tuple(state.columns) == foul_state.STATE_COLUMNS and len(state) == len(targets) == 18
    foul_state.assert_state_columns(state.columns)
    selected = [json.loads(line) for line in (cohort / "rows.selected.jsonl").read_text().splitlines()]
    assert targets["y_any"].tolist() == [r["outcome"] for r in selected]
    manifest = foul_state.TABLE_MANIFESTS["state"]
    assert receipt["outputs"][manifest] == hashlib.sha256((output / manifest).read_bytes()).hexdigest()
    assert "bytes" not in json.dumps(receipt["targets"]) and "bytes" not in (output / manifest).read_text()
    audit = receipt["lineup_audit"][0]
    assert audit["prefix_window_sides_checked"] > 0 and audit["prefix_window_check_agreement_rate"] == 1.0
    assert "retro_consistency_fouler_in_def_lineup_rate" in audit and "retro_fouler_in_def_lineup_rate" not in audit
    assert receipt["module_sha256"] == foul_state.module_hashes()
    assert not math.isnan(receipt["coverage"][0]["lineup_known_rate"])
    # Missingness that is itself a function of an outcome is never reported.
    assert "recent_foul" not in receipt["coverage"][0]["missing_rate"]
    assert "lag_1" in receipt["coverage"][0]["missing_rate"]
    with pytest.raises(FileExistsError):
        foul_state.run(cohort, metadata, output, tmp_path, workers=1)
    # Under the guard, as main() runs it: the Stage 1 cohort files hold every season's targets, so they are
    # read only through foul_lock (hashes; full rows for the registered readers in the workers).
    foul_guard.uninstall()
    foul_guard.reset_violations()
    try:
        assert foul_state.main(["--cohort", str(cohort), "--metadata", str(metadata), "--output",
                                str(tmp_path / "guarded"), "--root", str(tmp_path), "--workers", "1"]) == 0
        assert foul_guard.is_installed() and foul_guard.violations() == []
        for name in ("rows.selected.jsonl", "team_foul_states.jsonl"):
            with pytest.raises(foul_guard.CohortFileAccess):
                pd.read_json(cohort / name, lines=True)
        with pytest.raises(foul_guard.CohortFileAccess):  # the full-row reader is for foul_state's readers only
            foul_lock.open_cohort_file_for_build(cohort / "rows.selected.jsonl")
    finally:
        foul_guard.uninstall()
        foul_guard.reset_violations()
    guarded = json.loads((tmp_path / "guarded" / "receipt.json").read_text())
    assert guarded["targets"] == receipt["targets"] and guarded["outputs"] == receipt["outputs"]
    # A cohort file that differs from its receipt is refused before any work.
    (cohort / "team_foul_states.jsonl").write_text("")
    with pytest.raises(foul_state.StateError, match="differs from the cohort receipt"):
        foul_state.run(cohort, metadata, tmp_path / "again", tmp_path, workers=1)


def test_audit_explains_only_substitutions_inside_the_possession():
    from types import SimpleNamespace as E
    events = [E(kind="rebound", subtype="defensive", action_number=1),
              E(kind="substitution", subtype="out", action_number=2),
              E(kind="substitution", subtype="in", action_number=3),
              E(kind="foul", subtype="personal", action_number=4),
              E(kind="substitution", subtype="in", action_number=5)]
    raws = {2: {"personId": 7}, 3: {"personId": 9}, 5: {"personId": 11}}

    def raw_of(n):
        return raws.get(n, {})
    assert foul_state.subbed_in_between(events, 0, 3, 9, raw_of)        # entered before the foul
    assert not foul_state.subbed_in_between(events, 0, 3, 7, raw_of)    # left, never entered
    assert not foul_state.subbed_in_between(events, 0, 3, 11, raw_of)   # entered after the foul
    assert not foul_state.subbed_in_between(events, 3, 3, 9, raw_of)    # outside [start, foul)
    assert not foul_state.subbed_in_between(events, 0, 3, None, raw_of)


def test_window_audit_checks_every_actor_until_the_next_substitution():
    """Stage 2 review F3/spec-F6: a full-lineup check of the prefix lineups that is not circular."""
    result = reconstruction(synthetic_game())
    anchors, counted = anchors_of(result)
    states = foul_state.snapshot_pass(result.events, anchors, counted, HOME, AWAY)
    lineups = [{a.defense_team_id: st["def_players"], a.offense_team_id: st["off_players"]}
               for a, st in zip(anchors, states)]
    good = foul_state.window_lineup_audit(result.events, anchors, lineups, HOME, AWAY)
    assert good["audit_window_sides"] > 0 and good["audit_window_checks"] > 0
    assert good["audit_window_sides_consistent"] == good["audit_window_sides"]
    assert good["audit_window_checks_agree"] == good["audit_window_checks"]
    assert 0 < good["audit_window_members_confirmed"] <= 5 * good["audit_window_sides"]
    # Swap a lineup member who acts later in the window for a bench player: the check must notice.
    k = next(i for i, st in enumerate(states) if st["def_players"] is not None)
    wrong = [dict(x) for x in lineups]
    team = anchors[k].defense_team_id
    actors = {person for e in result.events[anchors[k].index:]
              for person, side, kind in foul_state.evidence(e, json.loads(e.raw_json), frozenset({HOME, AWAY}), {})
              if kind == "appear" and side == team and e.period == anchors[k].period}
    member = next(p for p in wrong[k][team] if p in actors)
    wrong[k][team] = tuple(sorted({*wrong[k][team]} - {member} | {999}))
    bad = foul_state.window_lineup_audit(result.events, anchors, wrong, HOME, AWAY)
    assert bad["audit_window_sides_consistent"] < good["audit_window_sides_consistent"]
    assert bad["audit_window_checks_agree"] < bad["audit_window_checks"]


def test_window_audit_stops_at_the_sides_next_substitution():
    from types import SimpleNamespace as E

    def ev(n, kind, team, period=1, subtype="", **raw):
        return E(kind=kind, subtype=subtype, team_id=team, period=period, action_number=n,
                 raw_json=json.dumps(raw), classification="", shot_result="")
    events = [ev(1, "rebound", HOME, subtype="defensive", personId=1),
              ev(2, "2pt", HOME, personId=2),
              ev(3, "substitution", HOME, subtype="out", personId=3),
              ev(4, "substitution", HOME, subtype="in", personId=9),
              ev(5, "2pt", HOME, personId=9)]               # after the sub: not checked against the start lineup
    anchors = [foul_state.Anchor(1, 0, 1, HOME, AWAY)]
    lineup = [{HOME: (1, 2, 3, 4, 5), AWAY: None}]
    out = foul_state.window_lineup_audit(events, anchors, lineup, HOME, AWAY)
    assert (out["audit_window_sides"], out["audit_window_checks"], out["audit_window_checks_agree"]) == (1, 3, 3)
    assert out["audit_window_members_confirmed"] == 3          # players 1, 2 and 3 (taken out at the sub)
    lineup = [{HOME: (1, 2, 4, 5, 9), AWAY: None}]             # 3 was on court, 9 was not
    out = foul_state.window_lineup_audit(events, anchors, lineup, HOME, AWAY)
    assert out["audit_window_sides_consistent"] == 0 and out["audit_window_checks_agree"] == 2
