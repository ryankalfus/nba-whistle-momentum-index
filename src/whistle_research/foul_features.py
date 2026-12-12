"""Prior-rate and assembly pass (B2) of the foul-predictor feature table (`foul-features-v4`).

Stage 2 of ``docs/FOUL_PREDICTOR_PLAN.html`` (sections 7, 8 and 12). The in-game pass (B1,
``whistle_research.foul_state``) snapshots each possession's state immediately before its
start event and writes per-game counting tables. This module:

* walks games in (actually-played date, game_id) order and attaches player, team and
  referee rates built only from games on STRICTLY earlier dates: every game of a date is
  featurized from the history before that date, and the date's counts are added only after
  all its games are processed (same-date games never see each other);
* shrinks every rate toward the running league mean with pseudo-counts (players 300
  possessions, teams 1,000, referees 2,000; rim share 100 distance-known FGA; FT% 50 FTA). Before any
  league history exists (the first study date) the foul-rate prior is the declared constant
  ``FIRST_DATE_FOUL_RATE`` (0.17); profile rates without a declared constant are missing;
* adds schedule/setting features from the outcome-free metadata (rest days on played
  dates, with the NBA Cup finals that no archive holds, back-to-backs, playoff game number,
  rule eras) and the Stage 5 reference context columns exactly as ``plan_stage5`` defines them;
* takes the current game's crew from the Stage 1 metadata crew (owner rule, 2026-12-11): the
  official pre-game assignment where ``assignments.csv`` has a row for the game, otherwise the
  play-by-play ``officialId`` set when it has exactly three officials, else unknown (missing,
  never partial). Crew identity is a pre-game fact (assignments are published before tip-off);
  the play-by-play set is a measurement of it (exact agreement with the assignments on
  6,352 of 6,396 games with both, 0.9931). It is game metadata, like the date and home/away, so
  the deletion-invariance rule treats the current game's crew identity as given and stays strict
  for everything else. No crew-source flag is a feature. The ``crew_pbp_sensitivity`` group uses
  play-by-play crews everywhere (history and current game);
* writes ``locked/features/<season>.pkl`` (keys + features, no target column, but the history
  features reproduce the targets, so it is stored and read only through ``foul_lock``),
  ``locked/lineups/<season>.pkl`` (prefix lineups: a lineup that changes or becomes known between
  consecutive possessions marks a dead ball or a player named on an event, such as a foul, so it is
  locked too; second review, 2026-12-11), one ``targets/<season>.pkl`` per season (B1's locked
  targets re-stored row-aligned to the feature rows by ``foul_lock.copy_targets``; no target value
  passes through this module), ``data_dictionary.json`` and ``receipt.json``.

The B1 directory is accepted only if its receipt is ok, has B1's schema and lists the sha256 of
every table manifest and of the target manifest read here. B1's tables are read with
``foul_lock.load_locked_frame_for_build``, which only ``run`` may call.

Outcome lock (phase 1): nothing here prints or summarizes targets, foul counts or foul-based
rates. The receipt holds row/game counts and feature coverage (non-missing shares) only, without
columns whose missingness depends on recorded calls: ``recent_foul`` for every season and the
play-by-play crew columns for the protected seasons (``MISSINGNESS_NOT_REPORTED_PROTECTED``).
Team identity is kept only for the logistic baseline; game ids, dates and season labels are
keys, never predictors (rule-era indicators are allowed).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from collections import OrderedDict
from datetime import date as _date
from pathlib import Path

import numpy as np
import pandas as pd

from whistle_research import foul_archives, foul_guard, foul_lock, foul_state, plan_stage5

SCHEMA = "foul-features-v4"
KEYS = ("game_id", "possession_number", "season", "game_type", "date", "archive")
STATE_TABLES = ("state", "player_game", "team_game", "game")
FEATURE_TABLE = "features"
LINEUP_TABLE = "lineups"
# Missingness that is itself a function of a recorded outcome; never reported (foul_state rule).
MISSINGNESS_NOT_REPORTED = foul_state.MISSINGNESS_NOT_REPORTED
# Missingness that depends on recorded calls in the protected seasons: a play-by-play crew is the set of
# officials who made a recorded call, so whether it has three officials depends on the calls (second
# review, 2026-12-11). Reported for the development seasons only.
MISSINGNESS_NOT_REPORTED_PROTECTED = ("crew_rate_mean_pbp", "crew_rate_max_pbp", "crew_rate_min_pbp",
                                      "crew_defense_bias_pbp")
COVERAGE_REPORTED_SEASONS = tuple(foul_archives.DEVELOPMENT)
# Per-game tallies written by foul_state (B1); only the columns used here are required.
PLAYER_GAME_COLUMNS = ("game_id", "date", "person_id", "team_id", "def_poss", "off_poss", "fouls_committed",
                       "fouls_drawn", "fga", "fga_rim", "fga_distance_known", "fg3a", "fta", "ftm", "oreb", "dreb",
                       "tov")
TEAM_GAME_COLUMNS = ("game_id", "date", "team_id", "def_poss", "off_poss", "fouls_committed", "fouls_drawn")
GAME_COLUMNS = ("game_id", "date", "possessions", "counted_fouls", "home_counted_fouls", "away_counted_fouls")
METADATA_COLUMNS = ("game_id", "season", "game_type", "postseason", "date", "home_team_id", "away_team_id", "crew",
                    "crew_source", "archive")
CREW_SOURCES = ("assignments", "pbp", "unknown")
# Current-game crew rule (owner, 2026-12-11): the metadata crew, whatever its source; never a feature.
CURRENT_CREW_RULE = ("metadata crew (Stage 1 games.csv): the official pre-game assignment where assignments.csv "
                     "has a row, otherwise the play-by-play officialId set with exactly 3 officials, else unknown; "
                     "crew identity is game metadata (like date and home/away)")
PBP_COLUMNS = ("game_id", "crew_pbp", "n_pbp_officials")
# State fields the Stage 5 reference context is derived from (plan_stage5.context uses
# score_difference = -offense_margin and home_defense = 1 - offense_home).
STAGE5_BASE = ("period", "clock", "offense_margin", "offense_home", "offense_team_id", "defense_team_id",
               "defense_team_fouls", "offense_team_fouls", "defense_in_penalty", "offense_in_penalty")
# Columns that carry the current possession's outcome; never copied into the feature table.
TARGET_LIKE = frozenset({"outcome", "y_any", "y_shooting", "y_nonshooting", "n_counted", "fouler_ids", "drawer_ids",
                         "counted_foul_events", "counted_events", "defense_counted_fouls", "foul_drawn_ids",
                         "previous_foul_1", "previous_foul_2"})

# --- declared constants (decided before any data was examined) -------------
FIRST_DATE_FOUL_RATE = 0.17          # league fouls per possession before any history (plan §10 base rate)
FIRST_DATE_PLAYER_RATE = FIRST_DATE_FOUL_RATE / 5  # five on-court players share each team possession
FIRST_DATE_HOME_BIAS = 0.0           # no home/away difference assumed before any history
K_PLAYER = 300.0                     # player pseudo-count, on-court possessions (plan §7)
K_TEAM = 1000.0                      # team pseudo-count, possessions (plan §7)
K_REFEREE = 2000.0                   # referee pseudo-count, possessions (plan §7)
K_RIM_FGA = 100.0                    # rim-share pseudo-count, field-goal attempts with a known distance
K_FTA = 50.0                         # free-throw-percentage pseudo-count, free-throw attempts
USAGE_FTA_WEIGHT = 0.44              # usage = (FGA + 0.44 FTA + TOV) per offensive possession
STAR_TOP_N = 30                      # league top-N usage among eligible players
STAR_MIN_OFF_POSS = 1000             # eligibility: prior offensive possessions on court
REST_CAP_DAYS = 7
# NBA Cup championship games: played, but in no archive and no metadata (game ids 006...), and outside the
# regular-season standings. They count for rest only (Stage 2 review, 2026-12-11). Outcome-free schedule facts.
CUP_FINALS = (
    ("2023-12-09", 1610612747, 1610612754),   # LAL v IND, In-Season Tournament championship, Las Vegas
    ("2024-12-17", 1610612749, 1610612760),   # MIL v OKC, Emirates NBA Cup championship, Las Vegas
    ("2025-12-16", 1610612752, 1610612759),   # NYK v SAS, NBA Cup championship, Las Vegas
)
CUP_FINALS_SOURCE = (
    "NBA.com Pacers 'Rewind' (Saturday, Dec. 9 [2023], T-Mobile Arena) and NBC News (Lakers win the first "
    "In-Season Tournament, 2023-12-09); ESPN recap 401734908 and CBS Sports (Bucks beat Thunder in the NBA Cup "
    "final, 2024-12-17); NBC News and ESPN recap 401809839 (Knicks beat Spurs in the NBA Cup final, Las Vegas, "
    "2025-12-16). Read 2026-12-11.")
ERA_2021_FIRST_SEASON = "2021-22"    # non-basketball-move emphasis
ERA_2022_FIRST_SEASON = "2022-23"    # transition take-foul rule
ERA_2024B_DATE = "2024-02-01"        # 2023-24 mid-season foul/free-throw drop (sources below)
ERA_2024B_SOURCE = (
    "Decided from published reports before any data was examined (2026-12-11). Seth Partnow (Dunc'd On "
    "Prime), reported by NBC Sports/ProBasketballTalk on 2024-03-14 ('Scoring, free throw rates are down "
    "after the All-Star break; did the NBA tweak its rules?'), measured 5.2 fewer free-throw attempts per "
    "game after Feb. 1, 2024 than before; NBC Sports, 2024-03-15 ('NBA tells teams in memo it did not tell "
    "referees to reduce scoring') dates the scoring drop 'since Feb. 1'. The NBA denied any directive, so "
    "there is no official date; the documented measurement start 2024-02-01 is used. The fallback named "
    "in the task, the first game day after the 2024 All-Star break (2024-02-22), is a natural sensitivity "
    "alternative.")
ELIMINATION_GAME_SKIPPED = (
    "elimination_game is not built: whether a team can be eliminated depends on the series state, which "
    "is derivable only from earlier games' winners (scores). Scores of the protected seasons may not be "
    "read under outcome-lock phase 1, and the outcome-free metadata carries no winners.")

# --- feature groups ----------------------------------------------------------
STAGE5_CONTEXT = (*plan_stage5.NUMERIC, *plan_stage5.CATEGORICAL)

# Columns snapshotted by foul_state (B1) strictly before the possession's start event, grouped exactly
# as foul_state.FEATURE_GROUPS (a test keeps the two in step; its "lineup" group is input, not features).
STATE_GROUPS = OrderedDict([
    ("game_clock_score", ("period", "clock", "game_seconds_left", "is_overtime", "offense_margin", "offense_home")),
    ("endgame_pressure", ("endgame_window", "defense_trailing_late", "deficit_possessions", "possessions_left_est",
                          "deficit_vs_time", "foul_up_3", "late_close")),
    ("team_fouls_bonus", ("defense_team_fouls", "offense_team_fouls", "defense_in_penalty", "offense_in_penalty",
                          "fouls_to_give_defense", "defense_last2min_foul")),
    ("possession_start", ("prev_end", "after_timeout", "prev_possession_seconds")),
    ("player_foul_trouble", ("def_max_pf", "def_sum_pf", "def_in_trouble", "off_max_pf", "off_in_trouble")),
    ("game_flow", ("game_possessions_so_far", "game_foul_rate_so_far", "def_committed_so_far",
                   "off_committed_so_far", "foul_differential", "recent_foul")),
    ("history_lags", tuple(f"lag_{k}" for k in range(1, 11))),
    ("team_identity", ("offense_team_id", "defense_team_id")),
])
CATEGORICAL_FEATURES = ("prev_end", "offense_team_id", "defense_team_id")

FEATURE_GROUPS = OrderedDict([
    ("game_clock_score", (*STATE_GROUPS["game_clock_score"], "clock_squared", "margin_squared")),
    ("endgame_pressure", STATE_GROUPS["endgame_pressure"]),
    ("team_fouls_bonus", STATE_GROUPS["team_fouls_bonus"]),
    ("possession_start", STATE_GROUPS["possession_start"]),
    ("lineup_player_rates", ("def_lineup_commit_sum", "def_lineup_commit_max", "off_lineup_draw_sum",
                             "off_lineup_draw_max")),
    ("lineup_profiles", ("off_lineup_rim_share_mean", "off_lineup_rim_share_max", "off_lineup_ft_pct_mean",
                         "off_lineup_ft_pct_min", "off_lineup_fta_rate_sum", "def_lineup_reb_share_max",
                         "off_lineup_reb_share_max", "off_lineup_usage_max", "off_star", "def_star")),
    ("player_foul_trouble", STATE_GROUPS["player_foul_trouble"]),
    # recent_foul (a foul in either of the last two possessions) is recent-possession history: it joins the lags
    # in history_lags (Stage 3, 2026-12-11) and stays out of the main model; analysis L tests it. The cumulative
    # in-game counts stay in game_flow.
    ("game_flow", tuple(c for c in STATE_GROUPS["game_flow"] if c != "recent_foul")),
    ("referee_crew", ("crew_rate_mean", "crew_rate_max", "crew_rate_min", "crew_defense_bias")),
    ("team_prior_rates", ("def_team_commit_rate", "off_team_draw_rate")),
    ("schedule_setting", ("off_rest_days", "def_rest_days", "off_season_opener", "def_season_opener", "off_b2b",
                          "def_b2b", "playoff", "playoff_game_number", "era_2021", "era_2022", "era_2024b")),
    ("team_identity", STATE_GROUPS["team_identity"]),
    ("history_lags", ("recent_foul", *STATE_GROUPS["history_lags"])),
    ("crew_pbp_sensitivity", ("crew_rate_mean_pbp", "crew_rate_max_pbp", "crew_rate_min_pbp",
                              "crew_defense_bias_pbp")),
])
NON_MAIN_GROUPS = ("team_identity", "history_lags", "crew_pbp_sensitivity")
MAIN_GROUPS = tuple(g for g in FEATURE_GROUPS if g not in NON_MAIN_GROUPS)
MAIN_TREE_FEATURES = tuple(c for g in MAIN_GROUPS for c in FEATURE_GROUPS[g])
FEATURE_COLUMNS = tuple(dict.fromkeys(c for cols in FEATURE_GROUPS.values() for c in cols))
LINEUP_COLUMNS = (*(f"def_player_{i}" for i in range(1, 6)), *(f"off_player_{i}" for i in range(1, 6)))
STATE_FEATURES = tuple(c for cols in STATE_GROUPS.values() for c in cols)


class FeatureError(ValueError):
    """Fail-closed refusal: inputs are inconsistent or would leak."""


def _check_declarations() -> None:
    columns = [c for cols in FEATURE_GROUPS.values() for c in cols]
    if len(columns) != len(set(columns)):
        raise FeatureError("a feature column is declared in more than one group")
    missing = set(STAGE5_CONTEXT) - set(columns)
    if missing:
        raise FeatureError(f"Stage 5 context columns not declared: {sorted(missing)}")
    foul_guard.assert_no_forbidden_predictors(MAIN_TREE_FEATURES)
    foul_guard.assert_no_forbidden_predictors(columns, allow_pbp_sensitivity=True)
    pbp_guarded = set(FEATURE_GROUPS["crew_pbp_sensitivity"])
    for column in pbp_guarded:  # every sensitivity column must be one the guard refuses by default
        try:
            foul_guard.assert_no_forbidden_predictors([column])
        except foul_guard.ForbiddenPredictor:
            continue
        raise FeatureError(f"sensitivity column {column} is not refused by the predictor guard")
    if TARGET_LIKE & set(columns):
        raise FeatureError(f"target-like feature columns: {sorted(TARGET_LIKE & set(columns))}")
    if {"offense_team_id", "defense_team_id"} & set(MAIN_TREE_FEATURES):
        raise FeatureError("team identity must not enter the tree features")


_check_declarations()


# --- arithmetic ----------------------------------------------------------------

def shrunk(num, den, prior, k):
    """Shrunk rate (num + k * prior) / (den + k); NaN when the prior is NaN."""
    num, den = np.asarray(num, dtype=float), np.asarray(den, dtype=float)
    return (num + k * prior) / (den + k)


def _league(num: float, den: float, first: float) -> float:
    """Running league mean, or the declared first-date constant (NaN: none declared)."""
    return num / den if den > 0 else first


def _iso(values) -> np.ndarray:
    series = pd.Series(values)
    if pd.api.types.is_datetime64_any_dtype(series):
        return series.dt.strftime("%Y-%m-%d").to_numpy(dtype=object)
    out = series.astype(str).to_numpy(dtype=object)
    for value in set(out):
        try:
            if _date.fromisoformat(value).isoformat() != value:
                raise ValueError
        except ValueError:
            raise FeatureError(f"date is not ISO YYYY-MM-DD: {value!r}") from None
    return out


def _season_start(season: str) -> int:
    if not (len(season) == 7 and season[4] == "-" and season[:4].isdigit()):
        raise FeatureError(f"unrecognised season label {season!r}")
    return int(season[:4])


def _require(frame: pd.DataFrame, columns, name: str) -> None:
    missing = [c for c in columns if c not in frame.columns]
    if missing:
        raise FeatureError(f"{name} lacks required columns {missing}")


# --- metadata and crews ----------------------------------------------------------

def load_metadata(path) -> pd.DataFrame:
    """Outcome-free study metadata (games.csv); one row per archive game."""
    meta = pd.read_csv(path, dtype=str, keep_default_na=False)
    _require(meta, METADATA_COLUMNS, "metadata")
    return prepare_metadata(meta)


def prepare_metadata(meta: pd.DataFrame) -> pd.DataFrame:
    meta = meta.loc[:, list(METADATA_COLUMNS)].copy()
    meta["game_id"] = meta["game_id"].astype(str)
    if meta["game_id"].duplicated().any():
        raise FeatureError("metadata has duplicate game ids")
    meta["date"] = _iso(meta["date"])
    meta["home_team_id"] = meta["home_team_id"].astype("int64")
    meta["away_team_id"] = meta["away_team_id"].astype("int64")
    meta["postseason"] = meta["postseason"].astype(str).map({"1": 1, "0": 0})
    if meta["postseason"].isna().any():
        raise FeatureError("metadata postseason must be 0/1")
    expected = np.where(meta["postseason"] == 1, "playoffs", "regular_season")
    if (meta["game_type"].astype(str).to_numpy() != expected).any():
        raise FeatureError("metadata game_type disagrees with postseason")
    meta["crew"] = meta["crew"].fillna("").astype(str)
    meta["crew_source"] = meta["crew_source"].fillna("").astype(str)
    if not meta["crew_source"].isin(CREW_SOURCES).all():
        raise FeatureError(f"metadata crew_source must be one of {CREW_SOURCES}")
    if ((meta["crew"] == "") != (meta["crew_source"] == "unknown")).any():
        raise FeatureError("metadata crew must be empty exactly where crew_source is unknown")
    for season in set(meta["season"]):
        _season_start(str(season))
    return meta.reset_index(drop=True)


def _crew_tuple(text: str):
    ids = tuple(x.strip() for x in str(text or "").split("|") if x.strip())
    if not ids:
        return None
    if len(ids) != 3 or len(set(ids)) != 3:
        raise FeatureError(f"a crew must have exactly three distinct officials, got {text!r}")
    return ids


def metadata_crews(meta: pd.DataFrame) -> dict:
    """game_id -> three official ids (the Stage 1 crew rule, ``CURRENT_CREW_RULE``), or None when unknown.

    Used for the current game and for the referee history. The crew is game metadata: assigned before
    tip-off; where ``assignments.csv`` has no row (all of 2025-26 and 18 late 2024-25 playoff games) the
    play-by-play set of exactly three officials measures the same crew (0.9931 exact agreement where both
    exist). ``crew_source`` never becomes a feature.
    """
    return {g: _crew_tuple(c) for g, c in zip(meta["game_id"], meta["crew"])}


def load_pbp_crews(path) -> dict:
    """game_id -> play-by-play crew: exactly three distinct officials (replays ignored upstream), else None."""
    pbp = pd.read_csv(path, dtype=str, keep_default_na=False)
    _require(pbp, PBP_COLUMNS, "pbp officials diagnostics")
    return pbp_crews(pbp)


def pbp_crews(pbp: pd.DataFrame) -> dict:
    out = {}
    for gid, crew, n in zip(pbp["game_id"].astype(str), pbp["crew_pbp"], pbp["n_pbp_officials"]):
        if gid in out:
            raise FeatureError(f"duplicate pbp officials row for {gid}")
        ids = tuple(x.strip() for x in str(crew or "").split("|") if x.strip())
        if str(n).strip() != str(len(ids)):
            raise FeatureError(f"n_pbp_officials disagrees with crew_pbp for {gid}")
        out[gid] = ids if len(ids) == 3 and len(set(ids)) == 3 else None
    return out


# --- schedule and setting ----------------------------------------------------------

def _cup_final_rows(meta: pd.DataFrame, cup_finals) -> pd.DataFrame:
    """Rest-only schedule rows for the NBA Cup finals inside the metadata's date range (metadata teams only;
    ``check_cup_finals`` makes sure, on the real metadata, that both finalists are there)."""
    lo, hi = meta["date"].min(), meta["date"].max()
    teams = set(meta["home_team_id"].astype("int64")) | set(meta["away_team_id"].astype("int64"))
    rows = []
    for day, a, b in cup_finals:
        if not lo <= day <= hi:
            continue
        year = int(day[:4]) if int(day[5:7]) >= 7 else int(day[:4]) - 1
        season = f"{year}-{(year + 1) % 100:02d}"
        rows += [(f"cup_final_{day}_{t}", t, day, season) for t in (a, b) if t in teams]
    return pd.DataFrame(rows, columns=["game_id", "team_id", "date", "season"])


def check_cup_finals(meta: pd.DataFrame, cup_finals=CUP_FINALS) -> None:
    """Every NBA Cup final inside the metadata's date range names two metadata teams, neither of which has a
    metadata game that day (run on the real metadata; catches a mistyped team id or date)."""
    lo, hi = meta["date"].min(), meta["date"].max()
    teams = set(meta["home_team_id"].astype("int64")) | set(meta["away_team_id"].astype("int64"))
    for day, a, b in cup_finals:
        if not lo <= day <= hi:
            continue
        if {a, b} - teams:
            raise FeatureError(f"NBA Cup final {day} names a team absent from the metadata")
        same_day = meta[meta["date"] == day]
        if {a, b} & (set(same_day["home_team_id"].astype("int64")) | set(same_day["away_team_id"].astype("int64"))):
            raise FeatureError(f"NBA Cup final {day}: a finalist has a metadata game the same day")


def schedule_features(meta: pd.DataFrame, cup_finals=CUP_FINALS) -> tuple[dict, pd.DataFrame]:
    """Per (game, team) rest and per-game setting from every metadata game, on played dates.

    Rest days = days since the team's previous game, capped at ``REST_CAP_DAYS``. Previous games are
    every metadata game plus the NBA Cup finals (``cup_finals``; in no archive or metadata). A season
    opener (no earlier game in the same season) gets the cap: an off-season always exceeds it, so the
    value never depends on whether the previous season is in the data (checked wherever it is).
    season_opener = 1 for that game. playoff_game_number = order of the game among the same two teams'
    games in that postseason (NaN in the regular season). Each value uses only games on earlier dates.
    """
    days = pd.to_datetime(meta["date"]).to_numpy(dtype="datetime64[D]")
    cup = _cup_final_rows(meta, cup_finals)
    long = pd.DataFrame({
        "game_id": np.concatenate([meta["game_id"].to_numpy(object)] * 2 + [cup["game_id"].to_numpy(object)]),
        "team_id": np.concatenate([meta["home_team_id"].to_numpy(np.int64), meta["away_team_id"].to_numpy(np.int64),
                                   cup["team_id"].to_numpy(np.int64)]),
        "day": np.concatenate([days, days, pd.to_datetime(cup["date"]).to_numpy(dtype="datetime64[D]")]),
        "season": np.concatenate([meta["season"].to_numpy(object)] * 2 + [cup["season"].to_numpy(object)]),
    }).sort_values(["team_id", "day", "game_id"], kind="mergesort").reset_index(drop=True)
    same_team = long["team_id"].eq(long["team_id"].shift())
    gap = (long["day"] - long["day"].shift()).dt.days.where(same_team)
    if (gap == 0).any():
        raise FeatureError("a team has two games (metadata or NBA Cup final) on one date")
    opener = ~(same_team & long["season"].eq(long["season"].shift()))
    if (opener & (gap < REST_CAP_DAYS)).any():
        raise FeatureError("a season opener follows the team's previous game by less than the rest cap")
    if (long["game_id"].str.startswith("cup_final_") & opener).any():
        raise FeatureError("an NBA Cup final would be a team's first game of its season")
    rest = {(g, int(t)): (float(REST_CAP_DAYS) if o else float(min(d, REST_CAP_DAYS)), int(o))
            for g, t, d, o in zip(long["game_id"], long["team_id"], gap.to_numpy(float), opener)
            if not g.startswith("cup_final_")}

    setting = meta[["game_id", "season", "date", "postseason", "home_team_id", "away_team_id"]].copy()
    setting["playoff"] = setting["postseason"].astype(float)
    starts = setting["season"].map(_season_start)
    setting["era_2021"] = (starts >= _season_start(ERA_2021_FIRST_SEASON)).astype(float)
    setting["era_2022"] = (starts >= _season_start(ERA_2022_FIRST_SEASON)).astype(float)
    setting["era_2024b"] = (setting["date"] >= ERA_2024B_DATE).astype(float)
    setting["playoff_game_number"] = np.nan
    po = setting[setting["postseason"] == 1].copy()
    if len(po):
        po["pair"] = [tuple(sorted((int(h), int(a)))) for h, a in zip(po["home_team_id"], po["away_team_id"])]
        po = po.sort_values(["season", "pair", "date", "game_id"], kind="mergesort")
        po["n"] = po.groupby(["season", "pair"], sort=False).cumcount() + 1
        setting.loc[po.index, "playoff_game_number"] = po["n"].astype(float)
    return rest, setting.drop(columns=["postseason", "home_team_id", "away_team_id"]).set_index("game_id")


def playoff_number_id_check(setting: pd.DataFrame) -> dict:
    """Integrity check (not a predictor): NBA playoff ids end in the game number of the series."""
    po = setting[setting["playoff_game_number"].notna()]
    digits = np.array([int(str(g)[-1]) for g in po.index])
    mismatched = sorted(str(g) for g, d, n in zip(po.index, digits, po["playoff_game_number"]) if d != n)
    return {"playoff_games": int(len(po)), "id_digit_mismatches": mismatched}


# --- inputs from B1 ------------------------------------------------------------------

def _lineup_matrix(values, flags) -> np.ndarray:
    """(n, 5) int64 player ids sorted ascending; -1 rows when the side is unknown."""
    out = np.full((len(values), 5), -1, dtype=np.int64)
    for i, (players, known) in enumerate(zip(values, flags)):
        if not known or players is None or (isinstance(players, float) and np.isnan(players)):
            continue
        try:
            listed = [int(p) for p in players]
        except (TypeError, ValueError):
            raise FeatureError(f"malformed lineup at state row {i}: {players!r}") from None
        ids = sorted(set(listed))
        if len(ids) == 5 and len(listed) == 5 and ids[0] > 0:
            out[i] = ids
    return out


def _side_flags(state: pd.DataFrame, side: str) -> np.ndarray:
    for name in (f"{side}_lineup_known", "lineup_known"):
        if name in state.columns:
            flags = state[name]
            if flags.isna().any():
                raise FeatureError(f"{name} has missing values")
            return flags.astype(bool).to_numpy()
    return np.ones(len(state), dtype=bool)


def _check_dates(frame: pd.DataFrame, meta_date: dict, name: str) -> None:
    unknown = sorted(set(frame["game_id"]) - set(meta_date))
    if unknown:
        raise FeatureError(f"{name}: {len(unknown)} games absent from metadata, e.g. {unknown[:3]}")
    played = frame["game_id"].map(meta_date).to_numpy(object)
    bad = frame["game_id"].to_numpy(object)[played != frame["date"].to_numpy(object)]
    if len(bad):
        raise FeatureError(f"{name}: dates differ from the actually-played metadata date for "
                           f"{len(set(bad))} games, e.g. {sorted(set(bad))[:3]}")


def _prepare_history(frame: pd.DataFrame, columns, name: str, meta_date: dict, key) -> pd.DataFrame:
    _require(frame, columns, name)
    frame = frame.loc[:, list(columns)].copy()
    frame["game_id"] = frame["game_id"].astype(str)
    frame["date"] = _iso(frame["date"])
    _check_dates(frame, meta_date, name)
    if frame.duplicated(list(key)).any():
        raise FeatureError(f"{name} has duplicate {key} rows")
    for c in columns:
        if c in ("game_id", "date"):
            continue
        if frame[c].isna().any():
            raise FeatureError(f"{name}.{c} has missing values")
        frame[c] = frame[c].astype("int64" if c in ("person_id", "team_id") else float)
    return frame


def prepare_state(state: pd.DataFrame, meta: pd.DataFrame) -> pd.DataFrame:
    """Validate B1 state rows against metadata; per-game keys absent from state come from metadata."""
    _require(state, ("game_id", "possession_number", *STAGE5_BASE, *STATE_FEATURES, "def_players", "off_players"),
             "state")
    state = state.copy()
    state["game_id"] = state["game_id"].astype(str)
    if state.duplicated(["game_id", "possession_number"]).any():
        raise FeatureError("state has duplicate (game_id, possession_number) rows")
    unknown = sorted(set(state["game_id"]) - set(meta["game_id"]))
    if unknown:
        raise FeatureError(f"state: {len(unknown)} games absent from metadata, e.g. {unknown[:3]}")
    meta_i = meta.set_index("game_id")
    for col in ("season", "game_type", "date", "archive"):
        if col not in state.columns:
            state[col] = state["game_id"].map(meta_i[col])
    state["date"] = _iso(state["date"])
    _check_dates(state, dict(zip(meta["game_id"], meta["date"])), "state")
    for col in ("season", "game_type", "archive"):
        if (state[col].astype(str).to_numpy() != state["game_id"].map(meta_i[col]).astype(str).to_numpy()).any():
            raise FeatureError(f"state {col} disagrees with metadata")
    for col in ("offense_team_id", "defense_team_id"):
        if state[col].isna().any():
            raise FeatureError(f"state {col} has missing values")
        state[col] = state[col].astype("int64")
    home = state["game_id"].map(meta_i["home_team_id"]).to_numpy()
    away = state["game_id"].map(meta_i["away_team_id"]).to_numpy()
    off, de = state["offense_team_id"].to_numpy(), state["defense_team_id"].to_numpy()
    if not (((off == home) & (de == away)) | ((off == away) & (de == home))).all():
        raise FeatureError("state offense/defense teams disagree with metadata home/away")
    oh = pd.to_numeric(state["offense_home"], errors="coerce").to_numpy(float)
    known = ~np.isnan(oh)
    if (known & ((oh == 1) != (off == home))).any():
        raise FeatureError("state offense_home disagrees with metadata home team")
    return state.sort_values(["date", "game_id", "possession_number"], kind="mergesort").reset_index(drop=True)


# --- prior rates -----------------------------------------------------------------------

_PLAYER_STATS = ("def_poss", "off_poss", "fouls_committed", "fouls_drawn", "fga", "fga_rim", "fga_distance_known",
                 "fta", "ftm", "reb", "usage_num")
_TEAM_STATS = ("def_poss", "off_poss", "fouls_committed", "fouls_drawn")
_REF_STATS = ("fouls", "poss", "home_minus_away")


def _deltas_by_date(frame: pd.DataFrame, index: dict, id_col: str, stats) -> dict:
    """date -> (entity indices, stat matrix) summed per entity within the date."""
    frame = frame.assign(_i=frame[id_col].map(index).astype("int64"))
    grouped = frame.groupby(["date", "_i"], sort=True)[list(stats)].sum()
    out = {}
    for d, part in grouped.groupby(level=0, sort=False):
        out[d] = (part.index.get_level_values(1).to_numpy(), part.to_numpy(float))
    return out


def _ref_deltas(game: pd.DataFrame, crews: dict, ref_index: dict) -> dict:
    rows = []
    for gid, d, fouls, poss, hm in zip(game["game_id"], game["date"], game["counted_fouls"], game["possessions"],
                                       game["home_counted_fouls"] - game["away_counted_fouls"]):
        for ref in crews.get(gid) or ():
            rows.append((d, ref_index[ref], fouls, poss, hm))
    if not rows:
        return {}
    frame = pd.DataFrame(rows, columns=["date", "_i", *_REF_STATS])
    grouped = frame.groupby(["date", "_i"], sort=True)[list(_REF_STATS)].sum()
    return {d: (part.index.get_level_values(1).to_numpy(), part.to_numpy(float))
            for d, part in grouped.groupby(level=0, sort=False)}


def _crew_index(crews: dict, game_ids) -> tuple[dict, np.ndarray]:
    refs = sorted({r for gid in game_ids for r in (crews.get(gid) or ())} |
                  {r for c in crews.values() for r in (c or ())})
    return {r: i for i, r in enumerate(refs)}, np.array(refs, dtype=object)


def _lineup_stats(values: np.ndarray, lineup: np.ndarray, known: np.ndarray, how: str) -> np.ndarray:
    out = np.full(len(lineup), np.nan)
    if known.any():
        v = values[lineup[known]]
        out[known] = {"sum": v.sum(1), "max": v.max(1), "min": v.min(1), "mean": v.mean(1),
                      "any": v.max(1)}[how]
    return out


def prior_rates(state: pd.DataFrame, def_lineup: np.ndarray, off_lineup: np.ndarray, player_game: pd.DataFrame,
                team_game: pd.DataFrame, game: pd.DataFrame, crews: dict, crews_pbp: dict,
                crews_current: dict | None = None) -> pd.DataFrame:
    """Shrunk prior rates for every state row (state sorted by date, game_id, possession_number).

    ``def_lineup``/``off_lineup`` are ``_lineup_matrix`` outputs aligned with ``state``.
    ``player_game``/``team_game``/``game`` are the per-game counting tables of every history game
    (dates already checked against metadata). For a row on date d only games with date < d count.
    ``crews`` gives the officials of history games; ``crews_current`` (default ``crews``, as ``build``
    uses it) the current game's crew. The ``_pbp`` sensitivity group uses ``crews_pbp`` for both. ``crew_defense_bias`` signs the crew's home bias toward the current defense: + when the
    defense is home, - when it is away.
    """
    crews_current = crews if crews_current is None else crews_current
    pg = player_game.assign(reb=player_game["oreb"] + player_game["dreb"],
                            usage_num=player_game["fga"] + USAGE_FTA_WEIGHT * player_game["fta"]
                            + player_game["tov"])
    players = np.unique(np.concatenate([pg["person_id"].to_numpy(np.int64), def_lineup[def_lineup > 0],
                                        off_lineup[off_lineup > 0]]))
    p_index = {int(p): i for i, p in enumerate(players)}
    def_known, off_known = def_lineup[:, 0] > 0, off_lineup[:, 0] > 0
    def_li = np.where(def_known[:, None], np.searchsorted(players, def_lineup), 0)
    off_li = np.where(off_known[:, None], np.searchsorted(players, off_lineup), 0)
    teams = np.unique(np.concatenate([team_game["team_id"].to_numpy(np.int64),
                                      state["offense_team_id"].to_numpy(np.int64),
                                      state["defense_team_id"].to_numpy(np.int64)]))
    t_index = {int(t): i for i, t in enumerate(teams)}
    off_ti = state["offense_team_id"].map(t_index).to_numpy()
    toward_defense = 1.0 - 2.0 * pd.to_numeric(state["offense_home"], errors="raise").to_numpy(float)
    def_ti = state["defense_team_id"].map(t_index).to_numpy()
    r_index, _ = _crew_index({**crews, **{g: c for g, c in crews_current.items() if c}}, state["game_id"])
    q_index, _ = _crew_index(crews_pbp, state["game_id"])

    p_delta = _deltas_by_date(pg, p_index, "person_id", _PLAYER_STATS)
    t_delta = _deltas_by_date(team_game, t_index, "team_id", _TEAM_STATS)
    g_delta = {d: part[["possessions", "counted_fouls", "home_counted_fouls", "away_counted_fouls"]].sum()
               .to_numpy(float)
               for d, part in game.groupby("date", sort=True)}
    r_delta = _ref_deltas(game, crews, r_index)
    q_delta = _ref_deltas(game, crews_pbp, q_index)

    P = np.zeros((len(players), len(_PLAYER_STATS)))
    T = np.zeros((len(teams), len(_TEAM_STATS)))
    R = np.zeros((len(r_index), len(_REF_STATS)))
    Q = np.zeros((len(q_index), len(_REF_STATS)))
    # League totals are running sums of per-date totals (never re-summed over entities), so a value
    # depends only on earlier dates' rows, bit for bit, whatever later games exist.
    league_p, league_t = np.zeros(len(_PLAYER_STATS)), np.zeros(len(_TEAM_STATS))
    league_game = np.zeros(4)  # possessions, counted fouls, home counted, away counted
    ps = {k: i for i, k in enumerate(_PLAYER_STATS)}
    ts = {k: i for i, k in enumerate(_TEAM_STATS)}

    n = len(state)
    names = [c for g in ("lineup_player_rates", "lineup_profiles", "referee_crew", "team_prior_rates",
                         "crew_pbp_sensitivity") for c in FEATURE_GROUPS[g]]
    out = {c: np.full(n, np.nan) for c in names}
    row_dates = state["date"].to_numpy(object)
    bounds = {}
    if n:
        change = np.flatnonzero(row_dates[1:] != row_dates[:-1]) + 1
        starts, ends = np.r_[0, change], np.r_[change, n]
        bounds = {row_dates[a]: (a, b) for a, b in zip(starts, ends)}
    game_ids = state["game_id"].to_numpy(object)
    all_dates = sorted(set(bounds) | set(p_delta) | set(t_delta) | set(g_delta))

    for d in all_dates:
        if d in bounds:
            a, b = bounds[d]
            sl = slice(a, b)
            tot = league_p
            l_commit = _league(tot[ps["fouls_committed"]], tot[ps["def_poss"]], FIRST_DATE_PLAYER_RATE)
            l_draw = _league(tot[ps["fouls_drawn"]], tot[ps["off_poss"]], FIRST_DATE_PLAYER_RATE)
            l_rim = _league(tot[ps["fga_rim"]], tot[ps["fga_distance_known"]], np.nan)
            l_ft = _league(tot[ps["ftm"]], tot[ps["fta"]], np.nan)
            l_ftar = _league(tot[ps["fta"]], tot[ps["off_poss"]], np.nan)
            l_reb = _league(tot[ps["reb"]], tot[ps["def_poss"]] + tot[ps["off_poss"]], np.nan)
            l_usg = _league(tot[ps["usage_num"]], tot[ps["off_poss"]], np.nan)
            commit = shrunk(P[:, ps["fouls_committed"]], P[:, ps["def_poss"]], l_commit, K_PLAYER)
            draw = shrunk(P[:, ps["fouls_drawn"]], P[:, ps["off_poss"]], l_draw, K_PLAYER)
            rim = shrunk(P[:, ps["fga_rim"]], P[:, ps["fga_distance_known"]], l_rim, K_RIM_FGA)
            ft = shrunk(P[:, ps["ftm"]], P[:, ps["fta"]], l_ft, K_FTA)
            ftar = shrunk(P[:, ps["fta"]], P[:, ps["off_poss"]], l_ftar, K_PLAYER)
            reb = shrunk(P[:, ps["reb"]], P[:, ps["def_poss"]] + P[:, ps["off_poss"]], l_reb, K_PLAYER)
            usage = shrunk(P[:, ps["usage_num"]], P[:, ps["off_poss"]], l_usg, K_PLAYER)
            eligible = P[:, ps["off_poss"]] >= STAR_MIN_OFF_POSS
            if eligible.sum() >= STAR_TOP_N and not np.isnan(l_usg):
                cut = np.sort(usage[eligible])[-STAR_TOP_N]
                star = (eligible & (usage >= cut)).astype(float)
            else:
                star = np.full(len(players), np.nan)
            dk, ok = def_known[sl], off_known[sl]
            dl, ol = def_li[sl], off_li[sl]
            for col, values, lineup, known, how in (
                    ("def_lineup_commit_sum", commit, dl, dk, "sum"), ("def_lineup_commit_max", commit, dl, dk, "max"),
                    ("off_lineup_draw_sum", draw, ol, ok, "sum"), ("off_lineup_draw_max", draw, ol, ok, "max"),
                    ("off_lineup_rim_share_mean", rim, ol, ok, "mean"), ("off_lineup_rim_share_max", rim, ol, ok, "max"),
                    ("off_lineup_ft_pct_mean", ft, ol, ok, "mean"), ("off_lineup_ft_pct_min", ft, ol, ok, "min"),
                    ("off_lineup_fta_rate_sum", ftar, ol, ok, "sum"),
                    ("def_lineup_reb_share_max", reb, dl, dk, "max"), ("off_lineup_reb_share_max", reb, ol, ok, "max"),
                    ("off_lineup_usage_max", usage, ol, ok, "max"),
                    ("off_star", star, ol, ok, "any"), ("def_star", star, dl, dk, "any")):
                out[col][sl] = _lineup_stats(values, lineup, known, how)

            ttot = league_t
            l_tc = _league(ttot[ts["fouls_committed"]], ttot[ts["def_poss"]], FIRST_DATE_FOUL_RATE)
            l_td = _league(ttot[ts["fouls_drawn"]], ttot[ts["off_poss"]], FIRST_DATE_FOUL_RATE)
            t_commit = shrunk(T[:, ts["fouls_committed"]], T[:, ts["def_poss"]], l_tc, K_TEAM)
            t_draw = shrunk(T[:, ts["fouls_drawn"]], T[:, ts["off_poss"]], l_td, K_TEAM)
            out["def_team_commit_rate"][sl] = t_commit[def_ti[sl]]
            out["off_team_draw_rate"][sl] = t_draw[off_ti[sl]]

            l_rate = _league(league_game[1], league_game[0], FIRST_DATE_FOUL_RATE)
            l_bias = _league(league_game[2] - league_game[3], league_game[0], FIRST_DATE_HOME_BIAS)
            for suffix, table, index, crew_map in (("", R, r_index, crews_current), ("_pbp", Q, q_index, crews_pbp)):
                rate = shrunk(table[:, 0], table[:, 1], l_rate, K_REFEREE)
                bias = shrunk(table[:, 2], table[:, 1], l_bias, K_REFEREE)
                gids = game_ids[sl]
                for gid in dict.fromkeys(gids):
                    crew = crew_map.get(gid)
                    if crew is None:
                        continue
                    rows = np.flatnonzero(gids == gid) + a
                    idx = [index[r] for r in crew]
                    out[f"crew_rate_mean{suffix}"][rows] = float(np.mean(rate[idx]))
                    out[f"crew_rate_max{suffix}"][rows] = float(np.max(rate[idx]))
                    out[f"crew_rate_min{suffix}"][rows] = float(np.min(rate[idx]))
                    out[f"crew_defense_bias{suffix}"][rows] = float(np.mean(bias[idx])) * toward_defense[rows]
        # This date's counts become visible only to strictly later dates.
        if d in p_delta:
            i, m = p_delta[d]
            np.add.at(P, i, m)
            league_p += m.sum(0)
        if d in t_delta:
            i, m = t_delta[d]
            np.add.at(T, i, m)
            league_t += m.sum(0)
        if d in g_delta:
            league_game += g_delta[d]
        if d in r_delta:
            i, m = r_delta[d]
            np.add.at(R, i, m)
        if d in q_delta:
            i, m = q_delta[d]
            np.add.at(Q, i, m)
    return pd.DataFrame(out, index=state.index)


# --- Stage 5 context ------------------------------------------------------------------------

def stage5_context(state: pd.DataFrame) -> pd.DataFrame:
    """Reference context exactly as ``plan_stage5.context`` / ``CATEGORICAL`` define it (vectorized).

    foul_state's ``offense_margin`` equals ``-score_difference`` and its clock/period/team fouls equal
    the cohort row (foul_state fails a game otherwise); ``offense_home`` is checked against metadata.
    """
    num = {c: pd.to_numeric(state[c], errors="coerce").astype(float) for c in
           ("period", "clock", "offense_margin", "offense_home", "defense_team_fouls", "offense_team_fouls",
            "defense_in_penalty", "offense_in_penalty")}
    clock, margin = num["clock"], num["offense_margin"]
    late = ((num["period"] >= 4) & (clock <= plan_stage5.LATE_CLOSE_SECONDS)
            & (margin.abs() <= plan_stage5.LATE_CLOSE_MARGIN)).astype(float)
    late[clock.isna() | margin.isna()] = np.nan
    frame = pd.DataFrame({
        "offense_home": num["offense_home"], "period": num["period"], "clock": clock, "offense_margin": margin,
        "clock_squared": clock * clock, "margin_squared": margin * margin,
        "playoff": (state["game_type"].astype(str) == "playoffs").astype(float),
        "defense_team_fouls": num["defense_team_fouls"], "offense_team_fouls": num["offense_team_fouls"],
        "defense_in_penalty": num["defense_in_penalty"], "offense_in_penalty": num["offense_in_penalty"],
        "late_close": late, "offense_team_id": state["offense_team_id"].astype("int64"),
        "defense_team_id": state["defense_team_id"].astype("int64"),
    }, index=state.index)
    return frame[list(STAGE5_CONTEXT)]


def _plan_row(values: dict) -> dict:
    """The cohort-row fields ``plan_stage5.context`` reads, rebuilt from foul_state columns."""
    def val(x):
        return None if x is None or x is pd.NA or (isinstance(x, float) and np.isnan(x)) else x

    row = {k: val(v) for k, v in values.items()}
    margin, home = row.pop("offense_margin"), row.pop("offense_home")
    row["score_difference"] = None if margin is None else -margin
    row["home_defense"] = None if home is None else 1 - home
    return row


def check_stage5_context(state: pd.DataFrame, context: pd.DataFrame) -> int:
    """Fail closed unless every row equals ``plan_stage5.context`` called on that row (NaN == NaN)."""
    cols = ["clock", "offense_margin", "offense_home", "period", "game_type", "defense_team_fouls",
            "offense_team_fouls", "defense_in_penalty", "offense_in_penalty"]
    block = context[list(plan_stage5.NUMERIC)].to_numpy(float)
    for i, values in enumerate(zip(*(state[c].tolist() for c in cols))):
        row = _plan_row(dict(zip(cols, values)))
        ref = np.array(plan_stage5.context(row, row), dtype=float)
        if not np.array_equal(ref, block[i], equal_nan=True):
            raise FeatureError(f"Stage 5 context mismatch at row {i}: {ref} vs {block[i]}")
    return len(state)


def check_state_overlap(state: pd.DataFrame, context: pd.DataFrame) -> None:
    """Columns foul_state also writes must equal the Stage 5 context. Only documented difference:
    foul_state sets late_close = 0 outside the late window even when the margin is missing, where
    plan_stage5 gives NaN; the table keeps the plan_stage5 value."""
    for col in context.columns:
        if col not in state.columns:
            continue
        mine = context[col].to_numpy(float)
        theirs = pd.to_numeric(state[col], errors="coerce").to_numpy(float)
        same = (mine == theirs) | (np.isnan(mine) & np.isnan(theirs))
        if col == "late_close":
            same |= np.isnan(mine) & ((theirs == 0) | np.isnan(theirs))
        if not same.all():
            raise FeatureError(f"foul_state column {col} disagrees with the plan_stage5 definition "
                               f"in {int((~same).sum())} rows")


# --- assembly --------------------------------------------------------------------------------

def _int_or_nan(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").astype(float)


def build(state: pd.DataFrame, player_game: pd.DataFrame, team_game: pd.DataFrame, game: pd.DataFrame,
          meta: pd.DataFrame, crews_pbp: dict, *, check_context: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Assemble (features, lineups) for every state row. Inputs are B1 tables and prepared metadata."""
    meta_date = dict(zip(meta["game_id"], meta["date"]))
    state = prepare_state(state, meta)
    pg = _prepare_history(player_game, PLAYER_GAME_COLUMNS, "player_game", meta_date, ("game_id", "person_id"))
    tg = _prepare_history(team_game, TEAM_GAME_COLUMNS, "team_game", meta_date, ("game_id", "team_id"))
    gm = _prepare_history(game, GAME_COLUMNS, "game", meta_date, ("game_id",))
    crews = metadata_crews(meta)  # current game and history (owner crew rule, CURRENT_CREW_RULE)
    absent = sorted((set(state["game_id"]) | set(gm["game_id"])) - set(crews_pbp))
    if absent:
        raise FeatureError(f"{len(absent)} games lack a play-by-play officials row, e.g. {absent[:3]}")
    def_lineup = _lineup_matrix(state["def_players"].to_numpy(object), _side_flags(state, "def"))
    off_lineup = _lineup_matrix(state["off_players"].to_numpy(object), _side_flags(state, "off"))
    rates = prior_rates(state, def_lineup, off_lineup, pg, tg, gm, crews, crews_pbp)
    context = stage5_context(state)
    if check_context:
        check_stage5_context(state, context)
    check_state_overlap(state, context)

    rest, setting = schedule_features(meta)
    sched = pd.DataFrame(index=state.index)
    for side, team_col in (("off", "offense_team_id"), ("def", "defense_team_id")):
        pairs = [rest[(g, int(t))] for g, t in zip(state["game_id"], state[team_col])]
        sched[f"{side}_rest_days"] = np.array([p[0] for p in pairs], dtype=float)
        sched[f"{side}_season_opener"] = np.array([p[1] for p in pairs], dtype=float)
        sched[f"{side}_b2b"] = np.where(np.isnan(sched[f"{side}_rest_days"]), np.nan,
                                        (sched[f"{side}_rest_days"] == 1).astype(float))
    per_game = setting.loc[state["game_id"]]
    for col in ("playoff_game_number", "era_2021", "era_2022", "era_2024b"):
        sched[col] = per_game[col].to_numpy(float)
    if not np.array_equal(per_game["playoff"].to_numpy(float), context["playoff"].to_numpy(float)):
        raise FeatureError("metadata postseason disagrees with the row game_type")

    passthrough = pd.DataFrame(index=state.index)
    for col in STATE_FEATURES:
        if col in context.columns:
            continue
        if col == "prev_end":  # foul_state stores a Categorical with its fixed PREV_END categories
            passthrough[col] = (state[col].copy() if isinstance(state[col].dtype, pd.CategoricalDtype)
                                else state[col].astype(object).where(state[col].notna(), None))
        else:
            passthrough[col] = _int_or_nan(state[col])

    parts = pd.concat([state[list(KEYS)], context, passthrough, rates, sched], axis=1)
    features = parts[[*KEYS, *FEATURE_COLUMNS]].copy()
    features["possession_number"] = features["possession_number"].astype("int64")
    for key in ("game_id", "season", "game_type", "date", "archive"):
        features[key] = features[key].astype(str)

    lineups = state[list(KEYS)].copy()
    for j in range(5):
        lineups[f"def_player_{j + 1}"] = pd.array(np.where(def_lineup[:, j] > 0, def_lineup[:, j], None),
                                                  dtype="Int64")
        lineups[f"off_player_{j + 1}"] = pd.array(np.where(off_lineup[:, j] > 0, off_lineup[:, j], None),
                                                  dtype="Int64")
    lineups = lineups[[*KEYS, *LINEUP_COLUMNS]]
    for key in ("game_id", "season", "game_type", "date", "archive"):
        lineups[key] = lineups[key].astype(str)
    assert_feature_table(features)
    return features, lineups


def assert_feature_table(features: pd.DataFrame) -> None:
    """Fail closed unless the table is exactly keys + declared features, with no target-like column."""
    if list(features.columns) != [*KEYS, *FEATURE_COLUMNS]:
        raise FeatureError("feature table columns differ from the declared keys + FEATURE_GROUPS")
    foul_guard.assert_no_forbidden_predictors(FEATURE_COLUMNS, allow_pbp_sensitivity=True)
    if TARGET_LIKE & set(features.columns):
        raise FeatureError("feature table carries a target-like column")


# --- dictionary, digests, receipt --------------------------------------------------------------

_PRIOR = ("Prior-date: uses only games whose actually-played date (metadata `date`) is strictly earlier than "
          "this game's date; same-date games never see each other.")
_START = "Possession start: state snapshotted by foul_state immediately before the start event (excluded)."
_PREGAME = "Pre-game: outcome-free metadata (played dates, home/away, postseason, season label)."
_LINEUP_NAN = "NaN when that side's reconstructed lineup is unknown (not exactly 5 known players)."
_CREW_AVAILABILITY = (_PRIOR + " Crew identity (current game and history): the metadata crew, game metadata like "
                      "the date and home/away (owner rule, 2026-12-11): the pre-game assignment where "
                      "assignments.csv has a row, otherwise the play-by-play officialId set when it has exactly 3 "
                      "officials (all of 2025-26 and 18 late 2024-25 playoff games; 0.9931 exact agreement where "
                      "both exist). In those play-by-play games the crew is measured from the whole game's recorded "
                      "calls; the owner's rule accepts that measurement of a pre-game fact, and it is the only "
                      "exemption from the deletion-invariance test.")
_CREW_MISSING = ("NaN for the 15 metadata games with an unknown crew, never partial: 8 whose assignments row has "
                 "fewer than 3 officials (3 included) and 7 play-by-play playoff games in which a 4th official (the "
                 "alternate) has a recorded call (2 included, one each in the 2024-25 and 2025-26 playoffs). In "
                 "play-by-play games missingness therefore depends on calls; it is reported because the committed "
                 "Stage 1 game_metadata.csv already records crew_known per game.")
_PBP_AVAILABILITY = ("Sensitivity only (analysis J(iv)): the play-by-play officialId set in every game, current game "
                     "and history, including games with a pre-game assignment (where the main crew uses the "
                     "assignment). The set is observed from the whole game's recorded calls, so whether it has "
                     "exactly 3 officials depends on the calls: its coverage is reported for 2020-21 and 2021-22 "
                     "only. foul_guard refuses these columns unless the caller opts into the sensitivity analysis.")

DEFINITIONS = {
    "game_id": ("key", "NBA game id (key, never a predictor).", _PREGAME, "never missing"),
    "possession_number": ("key", "Possession number within the game (key).", _START, "never missing"),
    "season": ("key", "Season label (key, never a predictor).", _PREGAME, "never missing"),
    "game_type": ("key", "regular_season or playoffs (key; the predictor is `playoff`).", _PREGAME, "never missing"),
    "date": ("key", "Actually-played America/New_York date (key, never a predictor).", _PREGAME, "never missing"),
    "archive": ("key", "Source play-by-play archive (key).", _PREGAME, "never missing"),
    "clock_squared": ("numeric", "clock squared (plan_stage5).", _START, "NaN when clock is NaN"),
    "margin_squared": ("numeric", "offense_margin squared (plan_stage5).", _START, "NaN when offense_margin is NaN"),
    "late_close": ("numeric", "1 if period >= 4, clock <= 120 and |offense_margin| <= 10, exactly as plan_stage5 "
                   "(verified per row against foul_state's late_close).", _START,
                   "NaN when clock or offense_margin is NaN (plan_stage5 rule; foul_state writes 0 there outside "
                   "the late window)"),
    "playoff": ("numeric", "1 for playoff games (plan_stage5: game_type == playoffs; equals metadata postseason).",
                _PREGAME, "never missing"),
    "offense_team_id": ("categorical", "Offense team id; logistic baseline / Stage 5 reference only, never in trees.",
                        _PREGAME, "never missing"),
    "defense_team_id": ("categorical", "Defense team id; logistic baseline / Stage 5 reference only, never in trees.",
                        _PREGAME, "never missing"),
    "def_lineup_commit_sum": ("numeric", "Sum over the 5 defenders of shrunk prior fouls committed per on-court "
                              "defensive possession, k=300 toward the running league player rate.", _PRIOR, _LINEUP_NAN),
    "def_lineup_commit_max": ("numeric", "Max over the 5 defenders of the same shrunk commit rate.", _PRIOR,
                              _LINEUP_NAN),
    "off_lineup_draw_sum": ("numeric", "Sum over the 5 offensive players of shrunk prior fouls drawn per on-court "
                            "offensive possession, k=300.", _PRIOR, _LINEUP_NAN),
    "off_lineup_draw_max": ("numeric", "Max over the 5 offensive players of the same shrunk draw rate.", _PRIOR,
                            _LINEUP_NAN),
    "off_lineup_rim_share_mean": ("numeric", "Mean over the 5 offensive players of shrunk prior share of FGA within "
                                  "4 ft, k=100 FGA toward the league share.", _PRIOR,
                                  _LINEUP_NAN + " NaN on the first study date (no league share yet)."),
    "off_lineup_rim_share_max": ("numeric", "Max over the 5 offensive players of the same rim share.", _PRIOR,
                                 _LINEUP_NAN + " NaN on the first study date."),
    "off_lineup_ft_pct_mean": ("numeric", "Mean over the 5 offensive players of shrunk prior FT% (FTM/FTA), k=50 FTA "
                               "toward the league FT%.", _PRIOR, _LINEUP_NAN + " NaN on the first study date."),
    "off_lineup_ft_pct_min": ("numeric", "Min over the 5 offensive players of the same FT% (hack-a-player proxy).",
                              _PRIOR, _LINEUP_NAN + " NaN on the first study date."),
    "off_lineup_fta_rate_sum": ("numeric", "Sum over the 5 offensive players of shrunk prior FTA per on-court offensive "
                                "possession, k=300.", _PRIOR, _LINEUP_NAN + " NaN on the first study date."),
    "def_lineup_reb_share_max": ("numeric", "Max over the 5 defenders of shrunk prior rebounds (OREB+DREB) per on-court "
                                 "possession (offense + defense), k=300 ('bigs' proxy).", _PRIOR,
                                 _LINEUP_NAN + " NaN on the first study date."),
    "off_lineup_reb_share_max": ("numeric", "Max over the 5 offensive players of the same rebound rate.", _PRIOR,
                                 _LINEUP_NAN + " NaN on the first study date."),
    "off_lineup_usage_max": ("numeric", "Max over the 5 offensive players of shrunk prior usage "
                             "(FGA + 0.44 FTA + TOV) per on-court offensive possession, k=300.", _PRIOR,
                             _LINEUP_NAN + " NaN on the first study date."),
    "off_star": ("numeric", "1 if any offensive player is a 'star': shrunk prior usage in the league top 30 (ties "
                 "included) among players with >= 1,000 prior on-court offensive possessions at that date.", _PRIOR,
                 _LINEUP_NAN + " NaN while fewer than 30 players are eligible (early 2020-21)."),
    "def_star": ("numeric", "1 if any defender is a 'star' by the same usage rule.", _PRIOR,
                 _LINEUP_NAN + " NaN while fewer than 30 players are eligible."),
    "crew_rate_mean": ("numeric", "Mean over the crew's 3 officials of shrunk prior game fouls per possession (counted "
                       "fouls of games they worked / possessions), k=2000 toward the league rate; first-date prior "
                       "0.17.", _CREW_AVAILABILITY, _CREW_MISSING),
    "crew_rate_max": ("numeric", "Max over the 3 officials of the same shrunk rate.", _CREW_AVAILABILITY,
                      _CREW_MISSING),
    "crew_rate_min": ("numeric", "Min over the 3 officials of the same shrunk rate.", _CREW_AVAILABILITY,
                      _CREW_MISSING),
    "crew_defense_bias": ("numeric", "Mean over the 3 officials of shrunk prior (home counted fouls - away counted "
                          "fouls) per possession, k=2000 toward the league value (first-date prior 0), signed toward "
                          "the current defense: x(+1) when the defense is home, x(-1) when it is away. Positive: "
                          "the crew has called more fouls on the side the defense is on.", _CREW_AVAILABILITY,
                          _CREW_MISSING),
    "def_team_commit_rate": ("numeric", "Defense team's shrunk prior fouls committed per defensive possession, k=1000 "
                             "toward the league team rate; first-date prior 0.17.", _PRIOR, "never missing"),
    "off_team_draw_rate": ("numeric", "Offense team's shrunk prior fouls drawn per offensive possession, k=1000; "
                           "first-date prior 0.17.", _PRIOR, "never missing"),
    "off_rest_days": ("numeric", "Days since the offense team's previous game (metadata games and the three NBA Cup "
                      "finals, played dates), capped at 7; 7 for a season opener (an off-season always exceeds "
                      "the cap, in every season). Play-in games are absent from every archive and the metadata, so "
                      "rest is overstated after a play-in game.", _PREGAME, "never missing"),
    "def_rest_days": ("numeric", "Days since the defense team's previous game (as off_rest_days), capped at 7; 7 for "
                      "a season opener.", _PREGAME, "never missing"),
    "off_season_opener": ("numeric", "1 if the offense team has no earlier metadata game in the same season.",
                          _PREGAME, "never missing"),
    "def_season_opener": ("numeric", "1 if the defense team has no earlier metadata game in the same season.",
                          _PREGAME, "never missing"),
    "off_b2b": ("numeric", "1 if off_rest_days == 1 (back-to-back).", _PREGAME, "never missing"),
    "def_b2b": ("numeric", "1 if def_rest_days == 1.", _PREGAME, "never missing"),
    "playoff_game_number": ("numeric", "Game number within the playoff series: order of the game among the same two "
                            "teams' games in that postseason by (played date, game_id).", _PREGAME,
                            "NaN in the regular season"),
    "era_2021": ("numeric", "1 if season >= 2021-22 (non-basketball-move emphasis).", _PREGAME, "never missing"),
    "era_2022": ("numeric", "1 if season >= 2022-23 (transition take-foul rule).", _PREGAME, "never missing"),
    "era_2024b": ("numeric", f"1 if the played date is on/after {ERA_2024B_DATE} (2023-24 foul/free-throw drop). "
                  f"Source: {ERA_2024B_SOURCE}", _PREGAME, "never missing"),
    "crew_rate_mean_pbp": ("numeric", "SENSITIVITY ONLY. crew_rate_mean with play-by-play crews everywhere (history "
                           "and current game): exactly 3 distinct non-replay officialIds, else unknown.",
                           _PBP_AVAILABILITY, "NaN when the play-by-play crew is not exactly 3 (an in-game fact)"),
    "crew_rate_max_pbp": ("numeric", "SENSITIVITY ONLY. crew_rate_max with play-by-play crews everywhere.",
                          _PBP_AVAILABILITY, "NaN when not exactly 3"),
    "crew_rate_min_pbp": ("numeric", "SENSITIVITY ONLY. crew_rate_min with play-by-play crews everywhere.",
                          _PBP_AVAILABILITY, "NaN when not exactly 3"),
    "crew_defense_bias_pbp": ("numeric", "SENSITIVITY ONLY. crew_defense_bias with play-by-play crews everywhere.",
                              _PBP_AVAILABILITY, "NaN when not exactly 3"),
}
STATE_CATEGORICAL = frozenset({"prev_end"})
_STAGE5_NOTE = " Equals the plan_stage5 context column (checked on every row)."


def data_dictionary() -> list[dict]:
    """One entry per key and feature column, in table order. State columns take foul_state.COLUMN_NOTES."""
    from whistle_research import foul_state  # B1 owns the definitions of the columns it writes

    group_of = {c: g for g, cols in FEATURE_GROUPS.items() for c in cols}
    entries = []
    for col in (*KEYS, *FEATURE_COLUMNS):
        if col in DEFINITIONS:
            kind, definition, availability, missing = DEFINITIONS[col]
        elif col in STATE_FEATURES and col in foul_state.COLUMN_NOTES:
            kind = "categorical" if col in STATE_CATEGORICAL else "numeric"
            definition = foul_state.COLUMN_NOTES[col] + (_STAGE5_NOTE if col in STAGE5_CONTEXT else "")
            availability, missing = _START, "NaN where foul_state records the value as unknown (see definition)"
        else:
            raise FeatureError(f"no definition for column {col}")
        entries.append({"column": col, "group": group_of.get(col, "key"), "dtype": kind, "definition": definition,
                        "availability": availability, "missing_rule": missing,
                        "main_tree_feature": col in MAIN_TREE_FEATURES})
    return entries


def feature_list_sha256() -> str:
    payload = json.dumps({g: list(c) for g, c in FEATURE_GROUPS.items()}, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def content_digest(frame: pd.DataFrame) -> str:
    """sha256 over rows sorted by (game_id, possession_number) and columns sorted by name."""
    frame = frame.sort_values(["game_id", "possession_number"], kind="mergesort").reset_index(drop=True)
    h = hashlib.sha256()
    for col in sorted(frame.columns):
        h.update(col.encode() + b"\x00")
        series = frame[col]
        if pd.api.types.is_numeric_dtype(series) and not isinstance(series.dtype, pd.CategoricalDtype):
            values = series.to_numpy(dtype=float, na_value=np.nan)
            values = np.where(np.isnan(values), np.nan, values)  # canonical NaN
            h.update(np.ascontiguousarray(values, dtype="<f8").tobytes())
        else:
            h.update("\x1f".join("\x00" if v is None or v is pd.NA or (isinstance(v, float) and np.isnan(v))
                                 else str(v) for v in series.tolist()).encode())
        h.update(b"\x1e")
    return h.hexdigest()


def coverage_columns(season: str) -> list[str]:
    """Feature columns whose non-missing share may be reported for ``season``.

    ``MISSINGNESS_NOT_REPORTED`` is left out for every season (``recent_foul`` is missing at the second
    possession only when the first had no counted foul); ``MISSINGNESS_NOT_REPORTED_PROTECTED`` (the
    play-by-play crew columns, missing when fewer than three officials made a recorded call) for every
    season but 2020-21 and 2021-22. Unknown seasons get the protected treatment.
    """
    hidden = set(MISSINGNESS_NOT_REPORTED)
    if season not in COVERAGE_REPORTED_SEASONS:
        hidden |= set(MISSINGNESS_NOT_REPORTED_PROTECTED)
    return [c for c in FEATURE_COLUMNS if c not in hidden]


def coverage(features: pd.DataFrame) -> dict:
    """Non-missing share per feature column by season and game type (not outcome-based; see ``coverage_columns``)."""
    out = {}
    for (season, gtype), part in features.groupby(["season", "game_type"], sort=True):
        out[f"{season}/{gtype}"] = {"rows": int(len(part)), "games": int(part["game_id"].nunique()),
                                    "non_missing_share": {c: round(float(part[c].notna().mean()), 6)
                                                          for c in coverage_columns(str(season))}}
    return out


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _module_hashes() -> dict:
    here = Path(__file__).resolve().parent
    names = ("foul_features", "foul_guard", "foul_archives", "plan_stage5", "foul_state", "foul_lock")
    return {n: _sha_file(here / f"{n}.py") for n in names if (here / f"{n}.py").is_file()}


# --- B1 inputs and targets ------------------------------------------------------------------

STATE_MANIFESTS = tuple(foul_state.TABLE_MANIFESTS[t] for t in STATE_TABLES)


def verify_state(state_dir: Path) -> dict:
    """Refuse a B1 directory whose receipt is missing, not ok, of another schema, or not hash-bound.

    The receipt must list the sha256 of every table manifest and of the target manifest; each manifest
    binds its per-season files' sha256, which ``foul_lock`` checks on every read.
    """
    path = state_dir / "receipt.json"
    if not path.is_file():
        raise FeatureError("B1 state directory lacks receipt.json")
    receipt = json.loads(path.read_text(encoding="utf-8"))
    if receipt.get("ok") is not True:
        raise FeatureError("B1 receipt is not ok")
    if receipt.get("schema_version") != foul_state.STATE_VERSION:
        raise FeatureError(f"B1 schema is {receipt.get('schema_version')!r}, not {foul_state.STATE_VERSION}")
    outputs = receipt.get("outputs") or {}
    for name in (*STATE_MANIFESTS, foul_state.TARGETS_MANIFEST):
        if not (state_dir / name).is_file():
            raise FeatureError(f"B1 state directory lacks {name}")
        if outputs.get(name) != _sha_file(state_dir / name):
            raise FeatureError(f"{name} differs from the B1 receipt")
    return receipt



def copy_targets(state_dir: Path, features: pd.DataFrame, output: Path) -> dict:
    """Re-store B1's locked targets under ``<output>/targets`` row-aligned to ``features``.

    ``foul_lock.copy_targets`` fails closed unless the stored rows match the feature rows 1:1 on
    (game_id, possession_number) and agree on season, game type and date. Returns per-season
    file/sha256/row counts only (no file size); no target value reaches this module.
    """
    keys = features.loc[:, list(foul_lock.KEY_COLUMNS)].copy()
    keys["date"] = _iso(keys["date"])
    try:
        manifest = foul_lock.copy_targets(state_dir, output, keys)
    except foul_lock.TargetsError as exc:
        raise FeatureError(f"B1 targets: {exc}") from None
    # File sizes are not reported: pickled foul-identity lists make them grow with the foul count.
    return {season: {k: info[k] for k in ("file", "sha256", "rows")}
            for season, info in sorted(manifest["files"].items())}


# --- CLI -------------------------------------------------------------------------------------

def run(state_dir: Path, metadata: Path, pbp_officials: Path, output: Path, *, check_context: bool = True) -> dict:
    state_dir, output = Path(state_dir), Path(output)
    state_receipt = verify_state(state_dir)
    output.mkdir(parents=True, exist_ok=False)
    modules_before = _module_hashes()
    inputs = {n: _sha_file(state_dir / n) for n in (*STATE_MANIFESTS, foul_state.TARGETS_MANIFEST, "receipt.json")}
    meta = load_metadata(metadata)
    crews_pbp = load_pbp_crews(pbp_officials)
    tables = {}
    for table in STATE_TABLES:  # B1 is a build input: every season, through the lock's builder reader
        try:
            tables[table] = foul_lock.load_locked_frame_for_build(state_dir, table)
        except foul_lock.TargetsError as exc:
            raise FeatureError(f"B1 {table}: {exc}") from None
    check_cup_finals(meta)
    _, setting = schedule_features(meta)
    id_check = playoff_number_id_check(setting)
    if id_check["id_digit_mismatches"]:
        raise FeatureError(f"playoff game numbers disagree with game ids: {id_check['id_digit_mismatches'][:5]}")
    features, lineups = build(tables["state"], tables["player_game"], tables["team_game"],
                              tables["game"], meta, crews_pbp, check_context=check_context)
    feature_manifest = foul_lock.write_locked_frame(features, output, FEATURE_TABLE)
    lineup_manifest = foul_lock.write_locked_frame(lineups, output, LINEUP_TABLE)
    targets = copy_targets(state_dir, features, output)
    dictionary = data_dictionary()
    (output / "data_dictionary.json").write_text(json.dumps(dictionary, indent=2) + "\n", encoding="utf-8")
    if _module_hashes() != modules_before:
        raise FeatureError("a module changed during the run")
    unused = sorted(set(tables["state"].columns) - set(KEYS) - set(FEATURE_COLUMNS) - set(STAGE5_BASE)
                    - {"def_players", "off_players"})
    receipt = {
        "schema": SCHEMA, "ok": True,
        "inputs": {"state_dir_files_sha256": inputs, "state_schema_version": state_receipt["schema_version"],
                   "metadata_sha256": _sha_file(metadata),
                   "pbp_officials_sha256": _sha_file(pbp_officials)},
        "module_sha256": modules_before,
        "constants": {"first_date_foul_rate": FIRST_DATE_FOUL_RATE, "first_date_player_rate": FIRST_DATE_PLAYER_RATE,
                      "first_date_home_bias": FIRST_DATE_HOME_BIAS, "k_player": K_PLAYER, "k_team": K_TEAM,
                      "k_referee": K_REFEREE, "k_rim_fga": K_RIM_FGA, "k_fta": K_FTA,
                      "usage_fta_weight": USAGE_FTA_WEIGHT, "star_top_n": STAR_TOP_N,
                      "star_min_off_poss": STAR_MIN_OFF_POSS, "rest_cap_days": REST_CAP_DAYS,
                      "era_2021_first_season": ERA_2021_FIRST_SEASON, "era_2022_first_season": ERA_2022_FIRST_SEASON,
                      "era_2024b_date": ERA_2024B_DATE, "era_2024b_source": ERA_2024B_SOURCE,
                      "cup_finals": [list(c) for c in CUP_FINALS], "cup_finals_source": CUP_FINALS_SOURCE,
                      "current_crew_rule": CURRENT_CREW_RULE},
        "skipped_features": {"elimination_game": ELIMINATION_GAME_SKIPPED},
        "feature_groups": {g: list(c) for g, c in FEATURE_GROUPS.items()},
        "main_tree_features": list(MAIN_TREE_FEATURES), "stage5_context": list(STAGE5_CONTEXT),
        "feature_list_sha256": feature_list_sha256(),
        "features_content_sha256": content_digest(features),
        "lineups_content_sha256": content_digest(lineups),
        "files_sha256": {n: _sha_file(output / n) for n in ("data_dictionary.json",)},
        # The feature and lineup tables are locked: per-season padded files bound by these manifests (sha256,
        # rows and the padding record only).
        "features_manifest_sha256": foul_lock.locked_manifest_sha256(output, FEATURE_TABLE),
        "features_files": {name: {k: e[k] for k in ("season", "sha256", "rows")}
                           for name, e in sorted(feature_manifest["files"].items())},
        "lineups_manifest_sha256": foul_lock.locked_manifest_sha256(output, LINEUP_TABLE),
        "lineups_files": {name: {k: e[k] for k in ("season", "sha256", "rows")}
                          for name, e in sorted(lineup_manifest["files"].items())},
        "targets": targets,
        "targets_manifest_sha256": _sha_file(output / "targets" / "manifest.json"),
        "counts": {"rows": int(len(features)), "games": int(features["game_id"].nunique()),
                   "history_games": {"player_game": int(tables["player_game"]["game_id"].nunique()),
                                     "team_game": int(tables["team_game"]["game_id"].nunique()),
                                     "game": int(tables["game"]["game_id"].nunique())},
                   "metadata_games": int(len(meta))},
        "coverage": coverage(features),
        "coverage_not_reported": {
            **{c: "missingness is a function of an earlier possession's outcome" for c in MISSINGNESS_NOT_REPORTED},
            **{c: (f"reported for {list(COVERAGE_REPORTED_SEASONS)} only: missing when fewer than three officials "
                   "made a recorded call") for c in MISSINGNESS_NOT_REPORTED_PROTECTED}},
        "playoff_game_number_id_check": {"playoff_games": id_check["playoff_games"], "mismatches": 0},
        "state_columns_not_used": unused,
        "environment": {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__},
        "outcome_lock": ("phase 1: no target, foul count or foul-based rate is summarized here; the feature table "
                         "is stored per season through foul_lock and read with foul_lock.load_locked_frame"),
    }
    with (output / "receipt.json").open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")
    return receipt


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", type=Path, required=True, help="B1 output directory (foul_state)")
    parser.add_argument("--metadata", type=Path, required=True, help="study games.csv (metadata_v2)")
    parser.add_argument("--pbp-officials", type=Path, required=True, help="pbp_officials_diagnostics.csv")
    parser.add_argument("--output", type=Path, required=True, help="new directory under output/foul-study/stage2/")
    args = parser.parse_args(argv)
    receipt = run(args.state, args.metadata, args.pbp_officials, args.output)
    # Counts only: never targets, foul counts or foul-based rates.
    print(json.dumps({"ok": receipt["ok"], "rows": receipt["counts"]["rows"], "games": receipt["counts"]["games"],
                      "targets": receipt["targets"], "feature_list_sha256": receipt["feature_list_sha256"]},
                     sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
