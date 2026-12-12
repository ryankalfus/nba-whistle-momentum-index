"""Offline tests for the foul-predictor prior-rate and assembly pass (`foul-features-v4`).

Synthetic fixtures only: no archive, cohort or outcome file is read.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from whistle_research import foul_features as ff
from whistle_research import foul_guard, foul_lock, foul_state, plan_stage5

PRIOR_COLUMNS = [c for g in ("lineup_player_rates", "lineup_profiles", "referee_crew", "team_prior_rates",
                             "crew_pbp_sensitivity") for c in ff.FEATURE_GROUPS[g]]


# --- synthetic world -------------------------------------------------------------------------

def players(team):
    return [team * 100 + i for i in range(1, 6)]


def spec(gid, date, home, away, *, season="2020-21", postseason=0, crew=("11", "12", "13"), pbp=None, n_poss=4,
         lineup_known=True, crew_source=None):
    source = crew_source or ("assignments" if crew else "unknown")
    return {"gid": gid, "date": date, "home": home, "away": away, "season": season, "postseason": postseason,
            "crew": crew, "pbp": crew if pbp is None else pbp, "n": n_poss, "lineup_known": lineup_known,
            "crew_source": source}


def _stat(gid, pid, mod, salt):
    return float((int(gid[-3:]) * 7 + pid * 3 + salt) % mod)


def _state_value(col, gid, p):
    if col == "prev_end":
        return ["made_fg", "missed_fg", "turnover_live", "period_start"][p % 4]
    if col.startswith("lag_"):
        k = int(col[4:])
        return None if p <= k else float((int(gid[-2:]) + p + k) % 2)
    return float((int(gid[-2:]) * 3 + p * 5 + len(col)) % 9)


def _late_close(period, clock, margin):
    if clock is None or margin is None:
        return None
    return int(period >= 4 and clock <= 120 and abs(margin) <= 10)


def world(specs):
    """(meta, state, player_game, team_game, game, pbp crews) for a list of game specs."""
    meta, state, pg, tg, gm, pbp = [], [], [], [], [], {}
    for s in specs:
        gid, home, away = s["gid"], s["home"], s["away"]
        gtype = "playoffs" if s["postseason"] else "regular_season"
        meta.append({"game_id": gid, "season": s["season"], "game_type": gtype, "postseason": str(s["postseason"]),
                     "date": s["date"], "home_team_id": str(home), "away_team_id": str(away),
                     "crew": "|".join(s["crew"]) if s["crew"] else "", "crew_known": str(int(bool(s["crew"]))),
                     "crew_source": s["crew_source"],
                     "archive": "cdnnba_test.tar.xz"})
        pbp[gid] = tuple(s["pbp"]) if s["pbp"] and len(s["pbp"]) == 3 else None
        team_rows = {home: dict.fromkeys(("def_poss", "off_poss", "fouls_committed", "fouls_drawn"), 0.0),
                     away: dict.fromkeys(("def_poss", "off_poss", "fouls_committed", "fouls_drawn"), 0.0)}
        for p in range(1, s["n"] + 1):
            off, de = (home, away) if p % 2 else (away, home)
            period, clock, margin = 1 + (p - 1) // 2, (700.0 - 37 * p if p != 3 else None), 3 - (p * 3) % 7
            row = {"game_id": gid, "possession_number": p, "season": s["season"], "game_type": gtype,
                   "date": s["date"], "period": period, "clock": clock, "offense_margin": margin,
                   "offense_home": int(off == home), "offense_team_id": off, "defense_team_id": de,
                   "defense_team_fouls": p % 5, "offense_team_fouls": (p + 1) % 5,
                   "defense_in_penalty": int(p % 5 == 4), "offense_in_penalty": 0,
                   "late_close": _late_close(period, clock, margin),
                   "def_players": tuple(players(de)) if s["lineup_known"] else None,
                   "off_players": tuple(players(off)) if s["lineup_known"] else None,
                   "def_lineup_known": int(s["lineup_known"]), "off_lineup_known": int(s["lineup_known"]),
                   "lineup_known": int(s["lineup_known"]), "outcome": p % 2}
            for col in ff.STATE_FEATURES:
                if col not in row:
                    row[col] = _state_value(col, gid, p)
            state.append(row)
            team_rows[off]["off_poss"] += 1
            team_rows[de]["def_poss"] += 1
        for team in (home, away):
            for pid in players(team):
                fga = 5 + _stat(gid, pid, 9, 1)
                fta = _stat(gid, pid, 6, 2)
                rec = {"game_id": gid, "date": s["date"], "person_id": pid, "team_id": team,
                       "def_poss": team_rows[team]["def_poss"], "off_poss": team_rows[team]["off_poss"],
                       "fouls_committed": _stat(gid, pid, 3, 3), "fouls_drawn": _stat(gid, pid, 4, 4), "fga": fga,
                       "fga_rim": min(fga - 1, _stat(gid, pid, 5, 5)), "fga_distance_known": fga - 1,
                       "fg3a": _stat(gid, pid, 4, 6), "fta": fta,
                       "ftm": min(fta, _stat(gid, pid, 5, 7)), "oreb": _stat(gid, pid, 3, 8),
                       "dreb": _stat(gid, pid, 4, 9), "tov": _stat(gid, pid, 3, 10)}
                pg.append(rec)
                team_rows[team]["fouls_committed"] += rec["fouls_committed"]
                team_rows[team]["fouls_drawn"] += rec["fouls_drawn"]
        for team in (home, away):
            tg.append({"game_id": gid, "date": s["date"], "team_id": team, **team_rows[team]})
        gm.append({"game_id": gid, "date": s["date"], "possessions": float(s["n"]),
                   "counted_fouls": team_rows[home]["fouls_committed"] + team_rows[away]["fouls_committed"],
                   "home_counted_fouls": team_rows[home]["fouls_committed"],
                   "away_counted_fouls": team_rows[away]["fouls_committed"]})
    return (pd.DataFrame(meta), pd.DataFrame(state), pd.DataFrame(pg), pd.DataFrame(tg), pd.DataFrame(gm), pbp)


def build(specs, **kw):
    meta, state, pg, tg, gm, pbp = world(specs)
    return ff.build(state, pg, tg, gm, ff.prepare_metadata(meta), pbp, **kw)


def rows_of(features, gid):
    part = features[features["game_id"] == gid].sort_values("possession_number").reset_index(drop=True)
    return part


BASE = [
    spec("0022000001", "2020-12-22", 1, 2, crew=("11", "12", "13")),
    spec("0022000002", "2020-12-22", 3, 4, crew=("14", "15", "16")),
    spec("0022000003", "2020-12-24", 1, 3, crew=("11", "14", "17")),
    spec("0022000004", "2020-12-26", 2, 4, crew=("12", "15", "18")),
    spec("0022000005", "2020-12-27", 4, 1, crew=("13", "16", "17")),
    spec("0022000006", "2020-12-29", 3, 2, crew=("11", "15", "18")),
]


# --- arithmetic --------------------------------------------------------------------------------

def test_shrinkage_arithmetic():
    assert ff.shrunk(3, 10, 0.2, 5) == pytest.approx((3 + 5 * 0.2) / 15)
    assert ff.shrunk(0, 0, 0.17, 1000) == pytest.approx(0.17)  # no history -> the prior exactly
    assert ff.shrunk(1e6, 4e6, 0.17, 300) == pytest.approx(0.25, abs=1e-4)  # lots of history -> raw rate
    out = ff.shrunk(np.array([0.0, 2.0]), np.array([0.0, 10.0]), 0.1, 10)
    np.testing.assert_allclose(out, [0.1, (2 + 1) / 20])
    assert np.isnan(ff.shrunk(1, 2, np.nan, 5))
    assert ff._league(3, 12, 0.17) == pytest.approx(0.25)
    assert ff._league(0, 0, 0.17) == 0.17
    assert np.isnan(ff._league(0, 0, np.nan))


def test_first_date_uses_declared_constants_and_missing_profiles():
    features, _ = build(BASE)
    first = features[features["date"] == "2020-12-22"]
    assert (first["def_team_commit_rate"] == 0.17).all() and (first["off_team_draw_rate"] == 0.17).all()
    np.testing.assert_allclose(first["def_lineup_commit_sum"], 5 * ff.FIRST_DATE_PLAYER_RATE)
    np.testing.assert_allclose(first["def_lineup_commit_max"], ff.FIRST_DATE_PLAYER_RATE)
    np.testing.assert_allclose(first["crew_rate_mean"], 0.17)
    np.testing.assert_allclose(first["crew_defense_bias"], 0.0)
    for col in ("off_lineup_rim_share_mean", "off_lineup_ft_pct_min", "off_lineup_fta_rate_sum",
                "def_lineup_reb_share_max", "off_lineup_usage_max", "off_star", "def_star"):
        assert first[col].isna().all(), col
    later = features[features["date"] > "2020-12-22"]
    assert later["off_lineup_rim_share_mean"].notna().all()


def test_prior_rates_match_hand_computation():
    meta, state, pg, tg, gm, pbp = world(BASE)
    features, _ = build(BASE)
    target = rows_of(features, "0022000003")  # 2020-12-24: history = both 2020-12-22 games
    hist_t = tg[tg["date"] == "2020-12-22"]
    league = hist_t["fouls_committed"].sum() / hist_t["def_poss"].sum()
    league_draw = hist_t["fouls_drawn"].sum() / hist_t["off_poss"].sum()
    team1 = hist_t[hist_t["team_id"] == 1].iloc[0]
    team3 = hist_t[hist_t["team_id"] == 3].iloc[0]
    row = target.iloc[0]  # offense = home team 1, defense = team 3
    assert row["defense_team_id"] == 3 and row["offense_team_id"] == 1
    assert row["def_team_commit_rate"] == pytest.approx((team3.fouls_committed + 1000 * league) / (team3.def_poss + 1000))
    assert row["off_team_draw_rate"] == pytest.approx((team1.fouls_drawn + 1000 * league_draw) / (team1.off_poss + 1000))

    hist_p = pg[pg["date"] == "2020-12-22"].set_index("person_id")
    lp = hist_p["fouls_committed"].sum() / hist_p["def_poss"].sum()
    commit = [(hist_p.loc[p, "fouls_committed"] + 300 * lp) / (hist_p.loc[p, "def_poss"] + 300) for p in players(3)]
    assert row["def_lineup_commit_sum"] == pytest.approx(sum(commit))
    assert row["def_lineup_commit_max"] == pytest.approx(max(commit))
    lft = hist_p["ftm"].sum() / hist_p["fta"].sum()
    ft = [(hist_p.loc[p, "ftm"] + 50 * lft) / (hist_p.loc[p, "fta"] + 50) for p in players(1)]
    assert row["off_lineup_ft_pct_mean"] == pytest.approx(np.mean(ft))
    assert row["off_lineup_ft_pct_min"] == pytest.approx(min(ft))
    lrim = hist_p["fga_rim"].sum() / hist_p["fga_distance_known"].sum()
    rim = [(hist_p.loc[p, "fga_rim"] + 100 * lrim) / (hist_p.loc[p, "fga_distance_known"] + 100) for p in players(1)]
    assert row["off_lineup_rim_share_max"] == pytest.approx(max(rim))
    usage_num = hist_p["fga"] + 0.44 * hist_p["fta"] + hist_p["tov"]
    lusg = usage_num.sum() / hist_p["off_poss"].sum()
    usage = [(usage_num[p] + 300 * lusg) / (hist_p.loc[p, "off_poss"] + 300) for p in players(1)]
    assert row["off_lineup_usage_max"] == pytest.approx(max(usage))
    reb = hist_p["oreb"] + hist_p["dreb"]
    lreb = reb.sum() / (hist_p["def_poss"] + hist_p["off_poss"]).sum()
    rebs = [(reb[p] + 300 * lreb) / (hist_p.loc[p, "def_poss"] + hist_p.loc[p, "off_poss"] + 300) for p in players(3)]
    assert row["def_lineup_reb_share_max"] == pytest.approx(max(rebs))

    hist_g = gm[gm["date"] == "2020-12-22"].set_index("game_id")
    lg = hist_g["counted_fouls"].sum() / hist_g["possessions"].sum()
    lb = (hist_g["home_counted_fouls"] - hist_g["away_counted_fouls"]).sum() / hist_g["possessions"].sum()
    # crew of game 3 = 11 (worked game 1), 14 (worked game 2), 17 (no history)
    g1, g2 = hist_g.loc["0022000001"], hist_g.loc["0022000002"]
    rates = [(g1.counted_fouls + 2000 * lg) / (g1.possessions + 2000),
             (g2.counted_fouls + 2000 * lg) / (g2.possessions + 2000), lg]
    bias = [(g1.home_counted_fouls - g1.away_counted_fouls + 2000 * lb) / (g1.possessions + 2000),
            (g2.home_counted_fouls - g2.away_counted_fouls + 2000 * lb) / (g2.possessions + 2000), lb]
    assert row["crew_rate_mean"] == pytest.approx(np.mean(rates))
    assert row["crew_rate_max"] == pytest.approx(max(rates))
    assert row["crew_rate_min"] == pytest.approx(min(rates))
    # signed toward the current defense: + when the defense is home, - when it is away
    sign = 1.0 if row["offense_home"] == 0 else -1.0
    assert row["crew_defense_bias"] == pytest.approx(sign * np.mean(bias))
    both = target.drop_duplicates("offense_home")
    assert len(both) == 2 and both["crew_defense_bias"].sum() == pytest.approx(0.0)
    # every possession of a game shares the pre-game prior values
    for col in PRIOR_COLUMNS:
        if col.startswith(("def_", "off_", "crew_defense_bias")):
            continue
        assert target[col].nunique(dropna=False) == 1, col
    assert (target["crew_defense_bias"].abs().nunique() == 1)


# --- leakage: dates, postponements, same-date games, deletion -----------------------------------

POSTPONED = [  # P (0022000010) was scheduled on D1 = 2021-01-01 but played on D3 = 2021-01-04.
    spec("0022000005", "2020-12-28", 1, 9, crew=("21", "22", "23")),
    spec("0022000006", "2020-12-30", 2, 8, crew=("24", "25", "26")),
    spec("0022000020", "2021-01-03", 1, 3, crew=("21", "24", "27")),  # D2 game, shares team 1 and officials
    spec("0022000010", "2021-01-04", 1, 2, crew=("21", "25", "28")),  # P, actually played on D3
]


def test_postponed_game_uses_played_date_everywhere():
    full, _ = build(POSTPONED)
    without_p, _ = build([s for s in POSTPONED if s["gid"] != "0022000010"])
    d2_full, d2_without = rows_of(full, "0022000020"), rows_of(without_p, "0022000020")
    # The D2 game's player/team/crew rates exclude P's events (P has the lower id but a later played date).
    pd.testing.assert_frame_equal(d2_full, d2_without)
    # P's own rates include the D2 game.
    without_d2, _ = build([s for s in POSTPONED if s["gid"] != "0022000020"])
    p_full, p_without_d2 = rows_of(full, "0022000010"), rows_of(without_d2, "0022000010")
    for col in ("def_team_commit_rate", "crew_rate_mean", "off_lineup_draw_sum", "def_lineup_commit_sum"):
        assert not np.allclose(p_full[col], p_without_d2[col]), col
    # Rest days follow the played date D3, never the original D1.
    off_home = p_full[p_full["offense_team_id"] == 1].iloc[0]
    assert off_home["off_rest_days"] == 1.0 and off_home["off_b2b"] == 1.0  # team 1: D2 -> D3
    assert off_home["def_rest_days"] == 5.0 and off_home["def_b2b"] == 0.0  # team 2: 2020-12-30 -> 2021-01-04
    d2 = d2_full[d2_full["offense_team_id"] == 1].iloc[0]
    assert d2["off_rest_days"] == 6.0  # team 1: 2020-12-28 -> 2021-01-03, P not counted as previous


def test_tables_carrying_the_original_date_are_refused():
    meta, state, pg, tg, gm, pbp = world(POSTPONED)
    for name in ("state", "player_game", "team_game", "game"):
        tables = {"state": state.copy(), "player_game": pg.copy(), "team_game": tg.copy(), "game": gm.copy()}
        frame = tables[name]
        frame.loc[frame["game_id"] == "0022000010", "date"] = "2021-01-01"
        with pytest.raises(ff.FeatureError, match="date"):
            ff.build(tables["state"], tables["player_game"], tables["team_game"], tables["game"],
                     ff.prepare_metadata(meta), pbp)


def test_same_date_games_never_see_each_other():
    full, _ = build(BASE)
    alone, _ = build([s for s in BASE if s["gid"] != "0022000002"])
    pd.testing.assert_frame_equal(rows_of(full, "0022000001"), rows_of(alone, "0022000001"))
    # ...but the next date sees both (league mean moves).
    assert not np.allclose(rows_of(full, "0022000003")["def_team_commit_rate"],
                           rows_of(alone, "0022000003")["def_team_commit_rate"])


def _invariance_world():
    specs, teams = [], [1, 2, 3, 4, 5, 6]
    dates = ["2020-12-22", "2020-12-23", "2020-12-25", "2020-12-26", "2021-01-02", "2021-05-01", "2021-05-03",
             "2021-10-20", "2021-10-22"]
    gid = 100
    for k, d in enumerate(dates):
        season = "2020-21" if d < "2021-07-01" else "2021-22"
        post = int("2021-05-01" <= d < "2021-07-01")
        order = teams[k % 6:] + teams[:k % 6]
        for j in range(0, 6 if not post else 2, 2):
            gid += 1
            prefix = "00420" if post else ("00220" if season == "2020-21" else "00221")
            crew = (str(30 + (k + j) % 5), str(40 + (k * j) % 4), str(50 + k % 3))
            known = (k, j) != (3, 2)
            # Some current crews come from play-by-play (no assignments row): metadata, held fixed like the date.
            source = ("pbp" if (k + j) % 3 == 1 else "assignments") if known else "unknown"
            specs.append(spec(f"{prefix}{gid:05d}", d, order[j], order[j + 1], season=season, postseason=post,
                              crew=crew if known else None, n_poss=4 + (k + j) % 3,
                              lineup_known=(k, j) != (4, 0), crew_source=source))
    return specs


def test_deleting_later_games_leaves_earlier_features_unchanged():
    """Strict for every feature. The current game's crew identity is game metadata (like the date and home/away;
    owner crew rule, 2026-12-11), so it is part of the fixed input even where it comes from play-by-play."""
    specs = _invariance_world()
    assert {s["crew_source"] for s in specs} == {"assignments", "pbp", "unknown"}
    full, full_lineups = build(specs)
    for cut in sorted({s["date"] for s in specs})[:-1]:
        part, part_lineups = build([s for s in specs if s["date"] <= cut])
        expect = full[full["date"] <= cut].reset_index(drop=True)
        pd.testing.assert_frame_equal(part.reset_index(drop=True), expect)
        pd.testing.assert_frame_equal(part_lineups.reset_index(drop=True),
                                      full_lineups[full_lineups["date"] <= cut].reset_index(drop=True))


def test_features_do_not_change_when_current_outcomes_change():
    meta, state, pg, tg, gm, pbp = world(BASE)
    base, _ = ff.build(state, pg, tg, gm, ff.prepare_metadata(meta), pbp)
    state2 = state.copy()
    state2["outcome"] = 1 - state2["outcome"]
    last = gm["date"] == gm["date"].max()
    gm2, pg2 = gm.copy(), pg.copy()
    gm2.loc[last, "counted_fouls"] += 50  # the last date's outcomes cannot reach any feature
    pg2.loc[pg2["date"] == gm["date"].max(), "fouls_committed"] += 9
    alt, _ = ff.build(state2, pg2, tg, gm2, ff.prepare_metadata(meta), pbp)
    pd.testing.assert_frame_equal(base, alt)
    assert "outcome" not in base.columns


# --- missingness ---------------------------------------------------------------------------------

def test_missingness_is_explicit_never_zero_filled():
    specs = [spec("0022000001", "2020-12-22", 1, 2),
             spec("0022000002", "2020-12-24", 1, 2, crew=None, pbp=("11", "12", "13", "14"), lineup_known=False),
             spec("0042000101", "2021-05-22", 1, 2, postseason=1)]
    features, lineups = build(specs)
    unknown = rows_of(features, "0022000002")
    for col in ff.FEATURE_GROUPS["lineup_player_rates"] + ff.FEATURE_GROUPS["lineup_profiles"]:
        assert unknown[col].isna().all(), col
    for col in ff.FEATURE_GROUPS["referee_crew"] + ff.FEATURE_GROUPS["crew_pbp_sensitivity"]:
        assert unknown[col].isna().all(), col
    assert rows_of(lineups, "0022000002")[list(ff.LINEUP_COLUMNS)].isna().all().all()
    first = rows_of(features, "0022000001")
    # A season opener gets the rest cap in every season, the first data season included (review F6).
    assert (first["off_rest_days"] == ff.REST_CAP_DAYS).all() and (first["off_b2b"] == 0).all()
    assert (first["off_season_opener"] == 1).all()
    assert rows_of(features, "0022000001")["playoff_game_number"].isna().all()
    assert (rows_of(features, "0042000101")["playoff_game_number"] == 1).all()
    assert features["def_team_commit_rate"].notna().all()


def test_lineup_side_rules():
    vals = np.empty(4, dtype=object)
    vals[:] = [[5, 4, 3, 2, 1], [1, 2, 3, 4], [1, 1, 2, 3, 4], None]
    m = ff._lineup_matrix(vals, np.array([True, True, True, True]))
    assert m[0].tolist() == [1, 2, 3, 4, 5]
    assert (m[1:] == -1).all()
    m = ff._lineup_matrix(vals[:1], np.array([False]))
    assert (m == -1).all()


# --- schedule, crews, eras -------------------------------------------------------------------------

def test_schedule_features_rest_cap_opener_playoff_number_and_eras():
    specs = [spec("0022000001", "2020-12-22", 1, 2, season="2020-21"),
             spec("0022000002", "2021-01-15", 1, 3, season="2020-21"),
             spec("0042000101", "2021-05-22", 1, 2, season="2020-21", postseason=1),
             spec("0042000102", "2021-05-24", 2, 1, season="2020-21", postseason=1),
             spec("0042000111", "2021-05-23", 3, 4, season="2020-21", postseason=1),
             spec("0022100001", "2021-10-19", 1, 4, season="2021-22"),
             spec("0022300500", "2024-01-31", 1, 4, season="2023-24"),
             spec("0022300501", "2024-02-01", 2, 3, season="2023-24")]
    meta = ff.prepare_metadata(world(specs)[0])
    rest, setting = ff.schedule_features(meta)
    assert rest[("0022000001", 1)] == (7.0, 1)          # first game in the data: opener, cap (review F6)
    assert rest[("0022000002", 1)] == (7.0, 0)          # 24 days, capped
    assert rest[("0042000102", 1)] == (2.0, 0)
    assert rest[("0022100001", 1)] == (7.0, 1)          # new season: opener flag, cap
    assert all(not np.isnan(r) for r, _ in rest.values())
    assert setting.loc["0042000101", "playoff_game_number"] == 1
    assert setting.loc["0042000102", "playoff_game_number"] == 2
    assert setting.loc["0042000111", "playoff_game_number"] == 1
    assert np.isnan(setting.loc["0022000002", "playoff_game_number"])
    assert ff.playoff_number_id_check(setting)["id_digit_mismatches"] == []
    assert setting.loc["0022000001", ["era_2021", "era_2022", "era_2024b"]].tolist() == [0, 0, 0]
    assert setting.loc["0022100001", ["era_2021", "era_2022", "era_2024b"]].tolist() == [1, 0, 0]
    assert setting.loc["0022300500", ["era_2021", "era_2022", "era_2024b"]].tolist() == [1, 1, 0]
    assert setting.loc["0022300501", ["era_2021", "era_2022", "era_2024b"]].tolist() == [1, 1, 1]


def test_pbp_crew_rule_exactly_three():
    pbp = pd.DataFrame({"game_id": ["a", "b", "c", "d"], "crew_pbp": ["3|1|2", "1|2", "1|2|3|4", ""],
                        "n_pbp_officials": ["3", "2", "4", "0"]})
    crews = ff.pbp_crews(pbp)
    assert crews == {"a": ("3", "1", "2"), "b": None, "c": None, "d": None}
    with pytest.raises(ff.FeatureError):
        ff.pbp_crews(pd.DataFrame({"game_id": ["a"], "crew_pbp": ["1|2|3"], "n_pbp_officials": ["4"]}))


def test_metadata_crew_must_be_three_or_empty():
    assert ff._crew_tuple("") is None
    assert ff._crew_tuple("1|2|3") == ("1", "2", "3")
    with pytest.raises(ff.FeatureError):
        ff._crew_tuple("1|2")


def test_pbp_sensitivity_uses_pbp_crews_everywhere():
    specs = [spec("0022000001", "2020-12-22", 1, 2, crew=("11", "12", "13"), pbp=("11", "18", "19")),
             spec("0022000003", "2020-12-22", 3, 4, crew=("31", "32", "33"), n_poss=9),
             spec("0022000002", "2020-12-24", 1, 2, crew=("19", "18", "13"), pbp=("19", "18", "13"))]
    meta, state, pg, tg, gm, pbp = world(specs)
    features, _ = build(specs)
    later = rows_of(features, "0022000002").iloc[0]
    g = gm.set_index("game_id")
    league = g.loc[["0022000001", "0022000003"], "counted_fouls"].sum() / g.loc[["0022000001", "0022000003"],
                                                                                "possessions"].sum()
    r1 = (g.loc["0022000001", "counted_fouls"] + 2000 * league) / (g.loc["0022000001", "possessions"] + 2000)
    # Metadata crews: only 13 worked game 1. Play-by-play crews everywhere: 18 and 19 did, 13 did not.
    assert later["crew_rate_mean"] == pytest.approx((2 * league + r1) / 3)
    assert later["crew_rate_mean_pbp"] == pytest.approx((league + 2 * r1) / 3)
    assert later["crew_rate_mean"] != pytest.approx(later["crew_rate_mean_pbp"])


def test_star_requires_thirty_eligible_players_and_top_usage():
    specs = [spec("0022000001", "2020-12-24", 1, 2), spec("0022000002", "2020-12-26", 3, 4)]
    meta, state, pg, tg, gm, pbp = world(specs)
    # A history-only day with 40 heavy-minute players; team 1's player 101 has the top usage, team 2 the lowest.
    ids = [*players(1), *players(2), *range(9001, 9031)]
    usage = {pid: 10.0 + k for k, pid in enumerate(ids[10:])}
    usage.update({pid: 500.0 for pid in players(1)})
    usage.update({pid: 0.0 for pid in players(2)})
    hist = pd.DataFrame([{"game_id": "0022000000", "date": "2020-12-22", "person_id": pid, "team_id": 99,
                          "def_poss": 1000.0, "off_poss": 1000.0, "fouls_committed": 1.0, "fouls_drawn": 1.0,
                          "fga": usage[pid], "fga_rim": 0.0, "fga_distance_known": usage[pid], "fg3a": 0.0,
                          "fta": 0.0, "ftm": 0.0, "oreb": 0.0,
                          "dreb": 0.0, "tov": 0.0} for pid in ids])
    meta = pd.concat([meta, pd.DataFrame([{"game_id": "0022000000", "season": "2020-21",
                                           "game_type": "regular_season", "postseason": "0", "date": "2020-12-22",
                                           "home_team_id": "99", "away_team_id": "98", "crew": "",
                                           "crew_source": "unknown", "archive": "cdnnba_test.tar.xz"}])])
    gm = pd.concat([gm, pd.DataFrame([{"game_id": "0022000000", "date": "2020-12-22", "possessions": 200.0,
                                       "counted_fouls": 30.0, "home_counted_fouls": 15.0,
                                       "away_counted_fouls": 15.0}])])
    features, _ = ff.build(state, pd.concat([pg, hist]), tg, gm, ff.prepare_metadata(meta),
                           {**pbp, "0022000000": None})
    g1 = rows_of(features, "0022000001")
    assert (g1.loc[g1["offense_team_id"] == 1, "off_star"] == 1).all()
    assert (g1.loc[g1["offense_team_id"] == 2, "off_star"] == 0).all()
    assert (g1.loc[g1["defense_team_id"] == 1, "def_star"] == 1).all()
    # fewer than 30 eligible players on 2020-12-26? no: history persists, so stars stay defined.
    assert rows_of(features, "0022000002")["off_star"].notna().all()
    # Without the heavy-minute day nobody is eligible: star is missing, never 0.
    plain, _ = build(specs)
    assert plain["off_star"].isna().all() and plain["def_star"].isna().all()


# --- Stage 5 context, declarations, assembly guards ----------------------------------------------------

def test_stage5_context_equals_plan_stage5():
    meta, state, pg, tg, gm, pbp = world(BASE)
    state.loc[1, "offense_margin"] = None
    state.loc[2, "offense_home"] = None
    context = ff.stage5_context(state)
    assert list(context.columns) == [*plan_stage5.NUMERIC, *plan_stage5.CATEGORICAL]
    assert ff.check_stage5_context(state, context) == len(state)
    broken = context.copy()
    broken.loc[0, "late_close"] = 1 - (broken.loc[0, "late_close"] or 0)
    with pytest.raises(ff.FeatureError):
        ff.check_stage5_context(state, broken)


def test_feature_group_declarations():
    assert list(ff.FEATURE_GROUPS) == ["game_clock_score", "endgame_pressure", "team_fouls_bonus", "possession_start",
                                       "lineup_player_rates", "lineup_profiles", "player_foul_trouble", "game_flow",
                                       "referee_crew", "team_prior_rates", "schedule_setting", "team_identity",
                                       "history_lags", "crew_pbp_sensitivity"]
    main = set(ff.MAIN_TREE_FEATURES)
    for group in ("team_identity", "history_lags", "crew_pbp_sensitivity"):
        assert not main & set(ff.FEATURE_GROUPS[group]), group
    assert set(ff.STAGE5_CONTEXT) <= set(ff.FEATURE_COLUMNS)
    assert "offense_team_id" not in main and "defense_team_id" not in main
    assert not main & foul_guard.FORBIDDEN_PREDICTORS
    assert not set(ff.FEATURE_COLUMNS) & ff.TARGET_LIKE
    assert not {"game_id", "date", "season", "game_type", "archive"} & set(ff.FEATURE_COLUMNS)
    for pbp_col in ff.FEATURE_GROUPS["crew_pbp_sensitivity"]:
        assert pbp_col.removesuffix("_pbp") in ff.FEATURE_GROUPS["referee_crew"]
    assert "elimination_game" not in ff.FEATURE_COLUMNS
    assert len(ff.feature_list_sha256()) == 64


def test_feature_table_has_exact_columns_and_passes_state_through():
    meta, state, pg, tg, gm, pbp = world(BASE)
    features, lineups = ff.build(state, pg, tg, gm, ff.prepare_metadata(meta), pbp)
    assert list(features.columns) == [*ff.KEYS, *ff.FEATURE_COLUMNS]
    assert list(lineups.columns) == [*ff.KEYS, *ff.LINEUP_COLUMNS]
    merged = features.merge(state, on=["game_id", "possession_number"], suffixes=("", "_state"))
    for col in ff.STATE_FEATURES:
        left, right = merged[col], merged[col + "_state"]
        if col == "prev_end":
            assert (left == right).all()
        else:
            np.testing.assert_array_equal(left.to_numpy(float), pd.to_numeric(right).to_numpy(float))
    assert (features["archive"] == "cdnnba_test.tar.xz").all()  # filled from metadata
    lineup_rows = lineups.merge(state, on=["game_id", "possession_number"])
    assert [int(x) for x in lineup_rows.iloc[0][[f"def_player_{i}" for i in range(1, 6)]]] == \
        sorted(lineup_rows.iloc[0]["def_players"])
    assert ff.content_digest(features) == ff.content_digest(features.sample(frac=1, random_state=1))


def test_state_overlap_with_plan_stage5():
    meta, state, pg, tg, gm, pbp = world(BASE)
    state = ff.prepare_state(state, ff.prepare_metadata(meta))
    context = ff.stage5_context(state)
    ff.check_state_overlap(state, context)
    nan_rows = context["late_close"].isna()
    assert nan_rows.any()
    ff.check_state_overlap(state.assign(late_close=state["late_close"].where(~nan_rows, 0)), context)
    with pytest.raises(ff.FeatureError, match="late_close"):
        ff.check_state_overlap(state.assign(late_close=state["late_close"].where(~nan_rows, 1)), context)
    with pytest.raises(ff.FeatureError, match="defense_team_fouls"):
        ff.check_state_overlap(state.assign(defense_team_fouls=state["defense_team_fouls"] + 1), context)


def test_declarations_follow_foul_state():
    foul_state = pytest.importorskip("whistle_research.foul_state")
    theirs = {g: tuple(c) for g, c in foul_state.FEATURE_GROUPS.items() if g != "lineup"}
    assert dict(ff.STATE_GROUPS) == theirs
    assert set(ff.PLAYER_GAME_COLUMNS) <= set(foul_state.PLAYER_COLUMNS)
    assert set(ff.TEAM_GAME_COLUMNS) <= set(foul_state.TEAM_COLUMNS)
    assert set(ff.GAME_COLUMNS) <= set(foul_state.GAME_COLUMNS)
    assert set(foul_state.TARGET_COLUMNS) <= ff.TARGET_LIKE
    assert set(ff.DEFINITIONS) <= {*ff.KEYS, *ff.FEATURE_COLUMNS}
    entries = ff.data_dictionary()
    assert [e["column"] for e in entries] == [*ff.KEYS, *ff.FEATURE_COLUMNS]
    assert all(e["definition"] and e["availability"] and e["missing_rule"] for e in entries)
    assert {e["column"] for e in entries if e["main_tree_feature"]} == set(ff.MAIN_TREE_FEATURES)


@pytest.mark.parametrize("mutate, message", [
    (lambda s: s.assign(offense_team_id=s["offense_team_id"].where(s.index != 0, 77)), "home/away"),
    (lambda s: s.assign(offense_home=1 - s["offense_home"]), "offense_home"),
    (lambda s: pd.concat([s, s.iloc[:1]]), "duplicate"),
    (lambda s: s.drop(columns=[ff.STATE_FEATURES[0]]), "lacks"),
    (lambda s: s.assign(season=s["season"].where(s.index != 0, "2021-22")), "season"),
    (lambda s: s.assign(archive="cdnnba_other.tar.xz"), "archive"),
    (lambda s: s.assign(def_players=s["def_players"].map(lambda x: x and (None, *x[1:]))), "malformed lineup"),
])
def test_state_inconsistencies_are_refused(mutate, message):
    meta, state, pg, tg, gm, pbp = world(BASE)
    with pytest.raises(ff.FeatureError, match=message):
        ff.build(mutate(state), pg, tg, gm, ff.prepare_metadata(meta), pbp)


def test_missing_per_game_keys_come_from_metadata():
    meta, state, pg, tg, gm, pbp = world(BASE)
    full, _ = ff.build(state, pg, tg, gm, ff.prepare_metadata(meta), pbp)
    slim, _ = ff.build(state.drop(columns=["season", "game_type", "date"]), pg, tg, gm,
                       ff.prepare_metadata(meta), pbp)
    pd.testing.assert_frame_equal(full, slim)


def test_history_games_absent_from_metadata_are_refused():
    meta, state, pg, tg, gm, pbp = world(BASE)
    extra = gm.iloc[:1].assign(game_id="0029999999")
    with pytest.raises(ff.FeatureError, match="absent from metadata"):
        ff.build(state, pg, tg, pd.concat([gm, extra]), ff.prepare_metadata(meta), pbp)


# --- CLI ----------------------------------------------------------------------------------------------

def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_receipt(sdir, **changes):
    receipt = {"ok": True, "schema_version": foul_state.STATE_VERSION,
               "outputs": {n: _sha(sdir / n) for n in (*ff.STATE_MANIFESTS, foul_state.TARGETS_MANIFEST)}, **changes}
    (sdir / "receipt.json").write_text(json.dumps(receipt))


def _write_inputs(tmp_path, specs, targets=None):
    meta, state, pg, tg, gm, pbp = world(specs)
    sdir = tmp_path / "b1"
    sdir.mkdir()
    season = dict(zip(meta["game_id"], meta["season"]))
    for table, frame in (("state", state), ("player_game", pg), ("team_game", tg), ("game", gm)):
        if "season" not in frame:
            frame = frame.assign(season=frame["game_id"].map(season))
        foul_lock.write_locked_frame(frame, sdir, table)  # B1 stores every table through the lock
    if targets is None:
        targets = state[[*foul_lock.KEY_COLUMNS, "outcome"]].rename(columns={"outcome": "y_any"})
    foul_lock.write_targets(targets, sdir)
    _write_receipt(sdir)
    meta.to_csv(tmp_path / "games.csv", index=False)
    pd.DataFrame([{"game_id": g, "season": "2020-21", "game_type": "regular_season",
                   "crew_pbp": "|".join(c) if c else "", "n_pbp_officials": len(c) if c else 0}
                  for g, c in pbp.items()]).to_csv(tmp_path / "pbp.csv", index=False)
    return sdir


def test_run_writes_outputs_and_refuses_existing_dir(tmp_path):
    specs = [*BASE, spec("0022100001", "2021-10-19", 1, 2, season="2021-22")]
    sdir = _write_inputs(tmp_path, specs)
    out = tmp_path / "stage2" / "features_v1"
    receipt = ff.run(sdir, tmp_path / "games.csv", tmp_path / "pbp.csv", out)
    assert receipt["ok"] and receipt["counts"]["rows"] == sum(s["n"] for s in specs)
    assert {s: v["rows"] for s, v in receipt["targets"].items()} == {"2020-21": 24, "2021-22": 4}
    assert sorted(p.name for p in (out / "targets").iterdir()) == ["2020-21.pkl", "2021-22.pkl", "manifest.json"]
    # The feature and lineup tables are locked per season (review L1; lineups: second review): foul_lock only.
    assert sorted(p.name for p in out.iterdir()) == ["data_dictionary.json", "locked", "receipt.json", "targets"]
    for table in (ff.FEATURE_TABLE, ff.LINEUP_TABLE):
        assert sorted(p.name for p in (out / "locked" / table).iterdir()) == ["2020-21.pkl", "2021-22.pkl",
                                                                             "manifest.json"]
    lineups = foul_lock.load_locked_frame(out, ff.LINEUP_TABLE, ["2020-21", "2021-22"], purpose="unit test")
    assert list(lineups.columns) == [*ff.KEYS, *ff.LINEUP_COLUMNS]
    assert ff.content_digest(lineups) == receipt["lineups_content_sha256"]
    assert receipt["lineups_manifest_sha256"] == foul_lock.locked_manifest_sha256(out, ff.LINEUP_TABLE)
    assert set(receipt["files_sha256"]) == {"data_dictionary.json"}
    features = foul_lock.load_locked_frame(out, ff.FEATURE_TABLE, ["2020-21", "2021-22"], purpose="unit test")
    assert list(features.columns) == [*ff.KEYS, *ff.FEATURE_COLUMNS]
    assert receipt["features_manifest_sha256"] == foul_lock.locked_manifest_sha256(out, ff.FEATURE_TABLE)
    assert all(set(v) == {"season", "sha256", "rows"} for v in receipt["features_files"].values())
    assert ff.content_digest(features) == receipt["features_content_sha256"]
    dictionary = json.loads((out / "data_dictionary.json").read_text())
    assert [e["column"] for e in dictionary] == [*ff.KEYS, *ff.FEATURE_COLUMNS]
    assert all(e["definition"] and e["availability"] and e["missing_rule"] for e in dictionary)
    assert all(set(v) == {"file", "sha256", "rows"} for v in receipt["targets"].values())  # no outcome-scaled size
    assert "outcome" in receipt["state_columns_not_used"]  # listed by name only, never copied
    assert "outcome" not in features.columns
    with pytest.raises(FileExistsError):
        ff.run(sdir, tmp_path / "games.csv", tmp_path / "pbp.csv", out)


def test_target_files_are_refused_to_this_module_under_the_guard(tmp_path):
    sdir = _write_inputs(tmp_path, BASE)
    out = tmp_path / "run"
    ff.run(sdir, tmp_path / "games.csv", tmp_path / "pbp.csv", out)
    foul_guard.install()
    try:
        with pytest.raises(foul_guard.LegacyOutcomeAccess):
            pd.read_pickle(out / "targets" / "2020-21.pkl")
        with pytest.raises(foul_guard.TargetFileAccess):  # the feature table reproduces the targets
            pd.read_pickle(out / "locked" / "features" / "2020-21.pkl")
        with pytest.raises(foul_guard.TargetFileAccess):  # B1's tables too
            pd.read_pickle(sdir / "locked" / "game" / "2020-21.pkl")
        with pytest.raises(foul_guard.TargetFileAccess):  # every season only for the registered builder
            foul_lock.load_locked_frame_for_build(out, ff.FEATURE_TABLE)
        foul_guard.reset_violations()
        ff.run(sdir, tmp_path / "games.csv", tmp_path / "pbp.csv", tmp_path / "guarded")  # the builder may
        assert foul_guard.violations() == []
    finally:
        foul_guard.uninstall()
        foul_guard.reset_violations()


def test_targets_must_match_feature_rows(tmp_path):
    _, state, *_ = world(BASE)
    good = state[[*foul_lock.KEY_COLUMNS, "outcome"]].rename(columns={"outcome": "y_any"})
    for n, bad in enumerate((good.iloc[1:], good.assign(date="2020-12-23"), good.assign(game_type="playoffs"),
                             good.drop(columns="y_any"))):
        root = tmp_path / f"case{n}"
        root.mkdir()
        sdir = _write_inputs(root, BASE, targets=bad)
        with pytest.raises(ff.FeatureError, match="B1 targets"):
            ff.run(sdir, root / "games.csv", root / "pbp.csv", root / "out")
        assert not (root / "out" / "targets").exists()


def test_b1_directory_must_be_hash_bound_and_ok(tmp_path):
    sdir = _write_inputs(tmp_path, BASE)
    run = lambda name: ff.run(sdir, tmp_path / "games.csv", tmp_path / "pbp.csv", tmp_path / name)  # noqa: E731
    _write_receipt(sdir, ok=False)
    with pytest.raises(ff.FeatureError, match="not ok"):
        run("a")
    _write_receipt(sdir, schema_version="foul-state-v0")
    with pytest.raises(ff.FeatureError, match="schema"):
        run("b")
    _write_receipt(sdir)
    path = sdir / "locked" / "game" / "2020-21.pkl"
    path.write_bytes(path.read_bytes() + b"\0")
    with pytest.raises(ff.FeatureError, match="B1 game.*sha256"):
        run("c")
    manifest = sdir / foul_state.TABLE_MANIFESTS["game"]
    manifest.write_text(manifest.read_text() + " ")
    with pytest.raises(ff.FeatureError, match="manifest.json differs"):
        run("c2")
    (sdir / "receipt.json").unlink()
    with pytest.raises(ff.FeatureError, match="receipt"):
        run("d")


def test_outcome_dependent_missingness_is_never_reported(tmp_path):
    sdir = _write_inputs(tmp_path, BASE)
    receipt = ff.run(sdir, tmp_path / "games.csv", tmp_path / "pbp.csv", tmp_path / "out")
    assert set(ff.MISSINGNESS_NOT_REPORTED) == {"recent_foul"}
    for entry in receipt["coverage"].values():
        assert "recent_foul" not in entry["non_missing_share"] and "lag_1" in entry["non_missing_share"]
    assert set(receipt["coverage_not_reported"]) == {"recent_foul", *ff.MISSINGNESS_NOT_REPORTED_PROTECTED}
    for cell, entry in receipt["coverage"].items():  # development seasons keep the pbp crew coverage
        assert cell.split("/")[0] in ff.COVERAGE_REPORTED_SEASONS
        assert set(ff.MISSINGNESS_NOT_REPORTED_PROTECTED) <= set(entry["non_missing_share"])


def test_pbp_crew_missingness_is_withheld_for_protected_seasons():
    """Second review L5: a pbp crew is the set of officials who made a call, so its missingness depends on calls."""
    from whistle_research import foul_stage2
    assert set(ff.MISSINGNESS_NOT_REPORTED_PROTECTED) == set(ff.FEATURE_GROUPS["crew_pbp_sensitivity"])
    rows = [{"game_id": f"g{i}", "season": season, "game_type": "regular_season"}
            for i, season in enumerate(("2021-22", "2022-23", "2025-26", "2023-24"))]
    frame = pd.DataFrame(rows)
    for column in ff.FEATURE_COLUMNS:
        frame[column] = 1.0
    cover = ff.coverage(frame)
    assert set(ff.MISSINGNESS_NOT_REPORTED_PROTECTED) <= set(cover["2021-22/regular_season"]["non_missing_share"])
    for season in ("2022-23", "2023-24", "2025-26"):
        shares = cover[f"{season}/regular_season"]["non_missing_share"]
        assert not set(ff.MISSINGNESS_NOT_REPORTED_PROTECTED) & set(shares) and "recent_foul" not in shares
        assert "crew_rate_mean" in shares  # the pre-game (assignment) crew coverage is not call-derived
    assert ff.coverage_columns("2019-20") == ff.coverage_columns("2025-26")  # unknown seasons: protected rule
    table = foul_stage2.coverage_table({"coverage": cover})
    assert not ((table["season"] == "2023-24") & table["feature"].isin(ff.MISSINGNESS_NOT_REPORTED_PROTECTED)).any()
    leaky = {"coverage": {"2023-24/regular_season": {"rows": 1, "games": 1,
                                                     "non_missing_share": {"crew_rate_mean_pbp": 1.0}}}}
    with pytest.raises(foul_stage2.Stage2Error, match="2023-24"):
        foul_stage2.coverage_table(leaky)


def test_categorical_prev_end_is_preserved_with_fixed_categories():
    foul_state = pytest.importorskip("whistle_research.foul_state")
    specs = _invariance_world()
    meta, state, pg, tg, gm, pbp = world(specs)
    state["prev_end"] = pd.Categorical(state["prev_end"], categories=list(foul_state.PREV_END))
    full, _ = ff.build(state, pg, tg, gm, ff.prepare_metadata(meta), pbp)
    assert list(full["prev_end"].cat.categories) == list(foul_state.PREV_END)
    cut = sorted(set(meta["date"]))[2]
    keep = meta["date"] <= cut
    part, _ = ff.build(state[state["date"] <= cut], pg[pg["date"] <= cut], tg[tg["date"] <= cut],
                       gm[gm["date"] <= cut], ff.prepare_metadata(meta[keep]), pbp)
    pd.testing.assert_frame_equal(part, full[full["date"] <= cut].reset_index(drop=True))


def test_cup_finals_count_for_rest_only():
    """Stage 2 review F5: the NBA Cup finals (no archive, no metadata) shorten the next game's rest."""
    specs = [spec("0022300100", "2023-12-07", 1610612754, 1, season="2023-24"),
             spec("0022300101", "2023-12-11", 1610612754, 2, season="2023-24"),     # IND, final on 12-09
             spec("0022300102", "2023-12-11", 3, 4, season="2023-24")]
    meta = ff.prepare_metadata(world(specs)[0])
    rest, _ = ff.schedule_features(meta)
    assert rest[("0022300101", 1610612754)] == (2.0, 0) and rest[("0022300101", 2)] == (7.0, 1)
    without, _ = ff.schedule_features(meta, cup_finals=())
    assert without[("0022300101", 1610612754)] == (4.0, 0)
    assert not any(str(g).startswith("cup_final") for g, _t in rest)
    with pytest.raises(ff.FeatureError, match="absent"):
        ff.check_cup_finals(meta)                       # LAL (a finalist) is not in this metadata
    ff.check_cup_finals(meta, cup_finals=(("2023-12-09", 1610612754, 1),))
    with pytest.raises(ff.FeatureError, match="same day"):
        ff.check_cup_finals(meta, cup_finals=(("2023-12-11", 1610612754, 1),))
    with pytest.raises(ff.FeatureError, match="two games"):
        ff.schedule_features(meta, cup_finals=(("2023-12-11", 1610612754, 1),))
    assert [c[0] for c in ff.CUP_FINALS] == ["2023-12-09", "2024-12-17", "2025-12-16"]


def test_current_crew_is_the_metadata_crew():
    """Owner crew rule (2026-12-11): the current game's crew is the metadata crew whatever its source (the
    assignment, else exactly three play-by-play officials); an unknown crew leaves the crew features missing
    (never partial). The source is never a feature."""
    specs = [spec("0022000001", "2020-12-22", 1, 2, crew=("11", "12", "13"), crew_source="pbp"),
             spec("0022000002", "2020-12-24", 1, 2, crew=("11", "12", "14")),
             spec("0022000003", "2020-12-26", 1, 2, crew=("11", "12", "13"), crew_source="pbp"),
             spec("0022000004", "2020-12-28", 1, 2, crew=None)]
    meta, state, pg, tg, gm, pbp = world(specs)
    assert ff.metadata_crews(ff.prepare_metadata(meta)) == {
        "0022000001": ("11", "12", "13"), "0022000002": ("11", "12", "14"), "0022000003": ("11", "12", "13"),
        "0022000004": None}
    features, _ = build(specs)
    crew_cols = list(ff.FEATURE_GROUPS["referee_crew"])
    # The source does not matter: the same crews given as assignments give identical features.
    as_assigned, _ = build([{**s, "crew_source": "assignments"} if s["crew_source"] == "pbp" else s for s in specs])
    pd.testing.assert_frame_equal(features, as_assigned)
    for gid in ("0022000001", "0022000002", "0022000003"):
        assert rows_of(features, gid)[crew_cols].notna().all().all(), gid
    assert rows_of(features, "0022000004")[crew_cols].isna().all().all()
    assert (rows_of(features, "0022000001")["crew_rate_mean"] == ff.FIRST_DATE_FOUL_RATE).all()  # first date
    second = rows_of(features, "0022000002").iloc[0]
    g = gm.set_index("game_id").loc["0022000001"]
    league = g["counted_fouls"] / g["possessions"]
    worked = (g["counted_fouls"] + 2000 * league) / (g["possessions"] + 2000)
    assert second["crew_rate_mean"] == pytest.approx((2 * worked + league) / 3)  # 11 and 12 worked game 1
    assert not {"crew", "crew_source", "crew_known"} & set(ff.FEATURE_COLUMNS)
    bad = meta.assign(crew_source="assignments")
    bad.loc[0, "crew"] = ""
    with pytest.raises(ff.FeatureError, match="unknown"):
        ff.prepare_metadata(bad)
    with pytest.raises(ff.FeatureError, match="crew_source"):
        ff.prepare_metadata(meta.assign(crew_source="x"))


def test_recent_foul_is_history_not_main():
    """Stage 3 (2026-12-11): recent_foul and lag_1..lag_10 form the history group, outside the main model."""
    assert ff.FEATURE_GROUPS["history_lags"] == ("recent_foul", *(f"lag_{k}" for k in range(1, 11)))
    assert "recent_foul" not in ff.FEATURE_GROUPS["game_flow"]
    assert not set(ff.FEATURE_GROUPS["history_lags"]) & set(ff.MAIN_TREE_FEATURES)
    assert ff.STATE_GROUPS["game_flow"][-1] == "recent_foul"  # foul_state's own grouping is unchanged


def test_pbp_columns_are_refused_outside_the_sensitivity_group():
    """Stage 2 review L5: the predictor guard refuses every *_pbp column unless the caller opts in."""
    assert set(ff.FEATURE_GROUPS["crew_pbp_sensitivity"]) <= set(ff.FEATURE_COLUMNS)
    with pytest.raises(foul_guard.ForbiddenPredictor):
        foul_guard.assert_no_forbidden_predictors(ff.FEATURE_COLUMNS)
    foul_guard.assert_no_forbidden_predictors(ff.FEATURE_COLUMNS, allow_pbp_sensitivity=True)
    foul_guard.assert_no_forbidden_predictors(ff.MAIN_TREE_FEATURES)
