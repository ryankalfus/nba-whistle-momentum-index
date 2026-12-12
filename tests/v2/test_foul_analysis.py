"""Offline tests of the foul-predictor secondary analyses (``foul_analysis``) on synthetic data only.

Software behaviour and the declared mechanics (streams, samples, rules) of spec ``foul-predictor-v1`` section 10, not
scientific validity.
"""

import json
import math
import warnings

import numpy as np
import pandas as pd
import pytest
from scipy import special

from whistle_research import foul_analysis as fa
from whistle_research import foul_eval, foul_features, foul_guard, foul_lock, foul_spec

DEV = "2020-21"


@pytest.fixture(autouse=True)
def _restore_guard():
    """The CLI installs foul_guard; later test modules must not inherit it."""
    installed = foul_guard.is_installed()
    yield
    if not installed and foul_guard.is_installed():
        foul_guard.uninstall()


@pytest.fixture(autouse=True)
def _no_git(monkeypatch):
    """No git or network in tests: the lock stays in phase 1 (2022-23..2025-26 locked)."""
    monkeypatch.setattr(foul_lock, "_git", lambda *args, **kwargs: None)


def _need_lightgbm():
    try:
        import lightgbm  # noqa: F401
    except Exception as exc:  # ImportError or a missing OpenMP runtime (OSError)
        pytest.skip(f"lightgbm unavailable: {exc!r}")


def _games(n_games, per_game, season=DEV, prefix="G"):
    rows = np.repeat(np.arange(n_games), per_game)
    return pd.DataFrame({"game_id": [f"{prefix}{g:05d}" for g in rows], "season": season,
                         "possession_number": np.tile(np.arange(1, per_game + 1), n_games)})


def _context_frame(n_games=120, per_game=60, seed=3, season=DEV):
    rng = np.random.default_rng(seed)
    frame = _games(n_games, per_game, season)
    n = len(frame)
    frame["period"] = np.minimum(1 + (frame["possession_number"] - 1) * 4 // per_game, 4).astype(float)
    frame.loc[rng.random(n) < 0.03, "period"] = 5.0
    frame["clock"] = rng.uniform(0, 720, n)
    frame["offense_margin"] = rng.normal(0, 8, n).round()
    frame["offense_home"] = (frame["possession_number"] % 2).astype(float)
    frame["game_type"] = np.where(frame["game_id"].str[-1].isin(["0", "1"]), "playoffs", "regular_season")
    frame["clock_squared"] = frame["clock"] ** 2
    frame["margin_squared"] = frame["offense_margin"] ** 2
    frame["playoff"] = (frame["game_type"] == "playoffs").astype(float)
    frame["defense_team_fouls"] = rng.integers(0, 6, n).astype(float)
    frame["offense_team_fouls"] = rng.integers(0, 6, n).astype(float)
    frame["defense_in_penalty"] = (frame["defense_team_fouls"] >= 5).astype(float)
    frame["offense_in_penalty"] = (frame["offense_team_fouls"] >= 5).astype(float)
    frame["late_close"] = ((frame["period"] >= 4) & (frame["clock"] <= 120)
                           & (frame["offense_margin"].abs() <= 10)).astype(float)
    start = pd.Timestamp(f"{season[:4]}-11-01")
    game_number = frame["game_id"].str[1:].astype(int)
    frame["date"] = (start + pd.to_timedelta(game_number, unit="D")).dt.strftime("%Y-%m-%d")
    frame["era_2021"] = float(season >= "2021-22")
    frame["era_2022"] = float(season >= "2022-23")
    frame["era_2024b"] = (frame["date"] >= foul_spec.ERA_SHIFT_DATE).astype(float)
    return frame


# --- outcome lock and constants ------------------------------------------------------------------------------------

def test_protected_seasons_raise_before_any_summary():
    y, p, games = np.array([0, 1, 0, 1.0]), np.full(4, 0.4), np.array(["a", "a", "b", "b"])
    for season in ("2022-23", "2023-24", "2024-25", "2025-26", ("2020-21", "2024-25")):
        with pytest.raises(foul_lock.OutcomeLocked):
            fa.paired_comparison(season, y, p, p, games)
    with pytest.raises(foul_lock.OutcomeLocked):
        fa.drop_group_table("2024-25", y, games, p, {g: p for g in fa.ABLATION_GROUPS})
    with pytest.raises(foul_lock.OutcomeLocked):
        fa.learning_curve("2023-24", pd.DataFrame({"n": [1.0], "fraction": [1.0], "seed": [0], "skill": [0.1],
                                                   "season": "2023-24"}))
    with pytest.raises(foul_lock.OutcomeLocked):
        fa.guard("1999-00")


def test_frames_with_undeclared_seasons_are_refused():
    frame = _context_frame(n_games=4, per_game=10)
    frame.loc[frame.index[:10], "season"] = "2021-22"
    y = np.zeros(len(frame))
    with pytest.raises(foul_lock.OutcomeLocked):
        fa.subset_metrics(DEV, frame, y, np.full(len(y), 0.2), np.full(len(y), 0.2), 0.2, source="test")
    frame.loc[frame.index[:10], "season"] = "2022-23"
    with pytest.raises(foul_lock.OutcomeLocked):
        fa.guard((DEV, "2021-22"), frame)
    assert fa.guard((DEV, "2021-22"), _context_frame(n_games=2, per_game=4)) == (DEV, "2021-22")


def test_season_index_is_foul_spec_k():
    assert fa.season_index("2021-22") == foul_eval.season_key("2021-22") == 0
    assert fa.season_index(("2021-22", "2020-21")) == 0  # pooled training seasons: k = 0
    assert foul_eval.season_key("2024-25") == 1 and foul_eval.season_key("2025-26") == 2


def test_constants_come_from_foul_spec():
    values = fa.constants()
    json.dumps(values, allow_nan=False)
    assert values["ablation_groups"] == list(foul_spec.MAIN_GROUPS) and len(values["ablation_groups"]) == 11
    assert values["resamples"] == 2000 and values["levels"] == [0.95, 0.995]
    assert (fa.SHAP_SAMPLE, fa.SHAP_INTERACTION_SAMPLE, fa.PD_SAMPLE, fa.SHAP_TOP_PAIRS) == (50_000, 5_000, 20_000, 5)
    assert fa.PLAYER_LAMBDA_GRID == foul_spec.PLAYER_LAMBDA_GRID == (10.0, 30.0, 100.0, 300.0, 1000.0, 3000.0,
                                                                      10000.0)
    assert (fa.PLAYER_BOOTSTRAP, fa.HISTORY_BOOTSTRAP, fa.LC_BOOTSTRAP) == (200, 200, 200)
    assert fa.REF_VB_PRIORS == {"vcp_p": 2.0, "fe_p": 2.0} and fa.LC_C_BOUNDS == (1e-6, 5.0)
    assert fa.MIN_BINARY_GAMES == 30 and fa.HACK_CLOCK_SECONDS == 120.0
    assert fa.HISTORY_MODELS == {"stage5_comparable": ("foul_differential", "recent_foul"),
                                 "lags": ("foul_differential", *(f"lag_{j}" for j in range(1, 11)))}
    assert fa.NAMED_PAIRS[:4] == foul_spec.SHAP_INTERACTION_PAIRS
    assert fa.NAMED_PAIRS[4] == ("off_lineup_ft_pct_min", "endgame_window")
    for a, b in fa.NAMED_PAIRS:
        assert a in foul_features.MAIN_TREE_FEATURES and b in foul_features.MAIN_TREE_FEATURES, (a, b)


# --- [A] [B] paired tables ------------------------------------------------------------------------------------------

def _paired_data(seed=5, n_games=80, per_game=50):
    rng = np.random.default_rng(seed)
    frame = _games(n_games, per_game)
    p_true = special.expit(rng.normal(-1.6, 0.6, len(frame)))
    y = (rng.random(len(frame)) < p_true).astype(float)
    return frame["game_id"].to_numpy(), y, p_true


def test_drop_group_table_detects_a_harmful_drop_and_holm_adjusts():
    games, y, p_full = _paired_data()
    rng = np.random.default_rng(1)
    dropped = {g: np.clip(p_full + rng.normal(0, 1e-4, len(p_full)), 1e-3, 1 - 1e-3) for g in fa.ABLATION_GROUPS}
    dropped["game_clock_score"] = np.full(len(p_full), p_full.mean())   # losing this group destroys the signal
    plan = foul_eval.GameBootstrap(games, (0,), resamples=400)
    result = fa.drop_group_table(DEV, y, games, p_full, dropped, plan=plan)
    table = {r["group"]: r for r in result["table"]}
    assert result["holm_family"] == list(fa.ABLATION_GROUPS) and len(table) == 11
    hit = table["game_clock_score"]
    assert hit["mean_delta_log_loss"] > 0 and hit["interval_99_5"][0] > 0
    assert hit["p_value"] == pytest.approx(2 / 401) and hit["p_holm"] == pytest.approx(11 * 2 / 401)  # never 0
    for row in table.values():
        assert row["p_holm"] >= row["p_value"]
        assert row["interval_99_5"][0] <= row["interval_95"][0] <= row["interval_95"][1] <= row["interval_99_5"][1]
    with pytest.raises(fa.AnalysisError):
        fa.drop_group_table(DEV, y, games, p_full, {"game_clock_score": p_full}, plan=plan)
    direct = foul_eval.paired_log_loss(y, dropped["game_clock_score"], p_full, games, 0, plan=plan)
    assert direct["interval_95"] == hit["interval_95"]
    default = fa.drop_group_table(DEV, y, games, p_full, dropped)  # no plan: stream('primary_bootstrap', k)
    assert default["bootstrap"]["season_index"] == [0] and default["bootstrap"]["resamples"] == 2000
    tuning = foul_eval.GameBootstrap(games, foul_eval.tuning_stream(), resamples=50)
    assert fa.drop_group_table(DEV, y, games, p_full, dropped, plan=tuning)["bootstrap"]["season_index"] == [0, 9000]


def test_add_one_table_signs_and_groups():
    games, y, p_true = _paired_data(seed=6)
    context = np.full(len(y), y.mean())
    added = {g: context.copy() for g in fa.ADD_ONE_GROUPS}
    added["referee_crew"] = p_true
    plan = foul_eval.GameBootstrap(games, (0,), resamples=300)
    result = fa.add_one_table(DEV, y, games, context, added, plan=plan)
    table = {r["group"]: r for r in result["table"]}
    assert set(table) == set(fa.ADD_ONE_GROUPS) and "game_clock_score" not in table
    assert table["referee_crew"]["mean_delta_log_loss"] < 0 and table["referee_crew"]["interval_95"][1] < 0
    assert table["schedule_setting"]["mean_delta_log_loss"] == 0 and "p_holm" not in table["schedule_setting"]


# --- [C] permutation importance -------------------------------------------------------------------------------------

def test_grouped_permutation_importance_uses_one_generator_per_season():
    rng = np.random.default_rng(2)
    frame = _games(40, 50)
    frame["clock"] = rng.normal(size=len(frame))
    frame["period"] = rng.normal(size=len(frame))
    frame["crew_rate_mean"] = rng.normal(size=len(frame))

    def predict(X):
        return special.expit(-1.5 + 1.2 * X["clock"].to_numpy())

    y = (rng.random(len(frame)) < predict(frame)).astype(float)
    features = ["clock", "period", "crew_rate_mean"]
    result = fa.grouped_permutation_importance(DEV, predict, frame, features, y, expected_p=predict(frame))
    table = {r["group"]: r for r in result["table"]}
    assert set(table) == {"game_clock_score", "referee_crew"}
    assert table["game_clock_score"]["columns"] == ["period", "clock"]
    assert table["game_clock_score"]["mean_increase"] > 0.05 and table["referee_crew"]["mean_increase"] == 0
    assert len(table["game_clock_score"]["increases"]) == fa.PERMUTATION_REPEATS
    assert fa.grouped_permutation_importance(DEV, predict, frame, features, y)["table"] == result["table"]
    # stream('permutation_importance', k) = [SEED, k, 2000]: groups in MAIN_GROUPS order, then repeats
    rng = np.random.default_rng(foul_spec.stream("permutation_importance", 0))
    orders = [rng.permutation(len(frame)) for _ in range(2 * fa.PERMUTATION_REPEATS)]
    base = foul_eval.mean_log_loss(y, predict(frame))
    shuffled = frame[features].copy()
    for col in ("period", "clock"):
        shuffled[col] = frame[col].to_numpy()[orders[1]]  # game_clock_score is first: its repeat 1 is draw 1
    assert table["game_clock_score"]["increases"][1] == pytest.approx(foul_eval.mean_log_loss(y, predict(shuffled))
                                                                       - base)
    preview = fa.grouped_permutation_importance(DEV, predict, frame, features, y, k=0)
    assert preview["table"] == result["table"] and "[20261211, 0, 2000]" in preview["rng"]
    with pytest.raises(fa.AnalysisError, match="sorted"):
        fa.grouped_permutation_importance(DEV, predict, frame.iloc[::-1], features, y[::-1])
    with pytest.raises(fa.AnalysisError):
        fa.grouped_permutation_importance(DEV, predict, frame, features, y, expected_p=predict(frame) + 0.01)


# --- [D] SHAP -------------------------------------------------------------------------------------------------------

PREV = list(foul_features.foul_state.PREV_END) if hasattr(foul_features, "foul_state") else [
    "made_fg", "made_ft_last", "missed_fg", "missed_ft_last", "turnover_live", "turnover_dead", "offensive_foul",
    "jump_ball", "period_start", "other"]
INDICATORS = [f"prev_end={c}" for c in PREV]
DESIGN = ["clock", "offense_margin", "defense_in_penalty", "endgame_window", "off_lineup_ft_pct_min",
          *INDICATORS, "foul_differential"]


def _tree_data(seed=0, n_games=100, per_game=40):
    rng = np.random.default_rng(seed)
    frame = _games(n_games, per_game)
    n = len(frame)
    frame["clock"] = rng.uniform(0, 720, n)
    frame["offense_margin"] = rng.normal(0, 8, n)
    frame["defense_in_penalty"] = rng.integers(0, 2, n).astype(float)
    frame["endgame_window"] = (rng.random(n) < 0.1).astype(float)
    frame["off_lineup_ft_pct_min"] = rng.uniform(0.5, 0.9, n)
    frame.loc[rng.random(n) < 0.08, "off_lineup_ft_pct_min"] = np.nan
    frame["foul_differential"] = rng.integers(-3, 4, n).astype(float)
    code = rng.integers(0, len(PREV), n)
    for i, column in enumerate(INDICATORS):
        frame[column] = (code == i).astype(float)
    late = (frame["clock"] < 120).to_numpy() & (np.abs(frame["offense_margin"].to_numpy()) < 6)
    eta = (-1.7 + 1.5 * late + 0.6 * frame["defense_in_penalty"] + np.linspace(-0.8, 0.8, len(PREV))[code]
           - 2.0 * frame["endgame_window"] * np.nan_to_num(frame["off_lineup_ft_pct_min"] - 0.7))
    y = (rng.random(n) < special.expit(eta)).astype(int)
    return frame, y


@pytest.fixture(scope="module")
def hgb():
    """The production coding: prev_end as 0/1 indicator columns, numeric, NaN allowed, no categorical splits."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    frame, y = _tree_data()
    model = HistGradientBoostingClassifier(max_iter=60, max_leaf_nodes=15, random_state=0,
                                           categorical_features=None).fit(frame[DESIGN].to_numpy(), y)
    return model, frame, y


def test_sample_positions_are_sorted_choices_of_the_declared_streams():
    frame = _games(30, 10).sample(frac=1.0, random_state=3).reset_index(drop=True)  # rows in any order
    ordered = frame.sort_values(["game_id", "possession_number"], kind="mergesort").index.to_numpy()
    for stream, size in (("shap_sample", 50), ("shap_interaction_sample", 20), ("pd_sample", 40)):
        chosen = np.sort(np.random.default_rng(foul_spec.stream(stream, 2)).choice(300, size, replace=False))
        assert np.array_equal(fa.sample_positions(frame, 2, stream, size), ordered[chosen])
    assert len(fa.sample_positions(frame, 0, "shap_sample", 10_000)) == 300  # all rows if fewer
    with pytest.raises(fa.AnalysisError):
        fa.sample_positions(frame, 0, "other", 10)


def test_hgb_shap_values_are_shap_tree_explainer_and_additive(hgb):
    shap = pytest.importorskip("shap")
    model, frame, _ = hgb
    X = frame[DESIGN].iloc[:500]
    result = fa.tree_shap_values(model, X)
    assert result["additivity_error"] <= fa.SHAP_ADDITIVITY_TOL and result["method"].startswith("shap.TreeExplainer")
    np.testing.assert_allclose(result["values"], np.asarray(shap.TreeExplainer(model).shap_values(X.to_numpy())))
    np.testing.assert_allclose(result["values"].sum(axis=1) + result["expected_value"],
                               model.decision_function(X.to_numpy()), atol=1e-9)


def test_lightgbm_shap_values_come_from_pred_contrib():
    _need_lightgbm()
    import lightgbm as lgb

    frame, y = _tree_data(seed=1)
    booster = lgb.train({"objective": "binary", "verbosity": -1, "num_threads": 2, "seed": 1, "num_leaves": 15},
                        lgb.Dataset(frame[DESIGN].to_numpy(), label=y), num_boost_round=40)
    X = frame[DESIGN].iloc[:300]
    result = fa.tree_shap_values(booster, X)
    contrib = booster.predict(X.to_numpy(), pred_contrib=True)
    assert result["method"].startswith("lightgbm") and np.array_equal(result["values"], contrib[:, :-1])
    inter = fa.tree_shap_interaction_values(booster, X.iloc[:60], workers=1)
    assert inter["row_sum_error"] <= fa.SHAP_ADDITIVITY_TOL


def test_interaction_values_check_rows_against_shap_values(hgb):
    pytest.importorskip("shap")
    model, frame, _ = hgb
    X = frame[DESIGN].iloc[:200]
    inter = fa.tree_shap_interaction_values(model, X, workers=1)
    assert inter["row_sum_error"] <= fa.SHAP_ADDITIVITY_TOL
    np.testing.assert_allclose(inter["values"].sum(axis=2), fa.tree_shap_values(model, X)["values"], atol=1e-9)
    pooled = fa.tree_shap_interaction_values(model, frame[DESIGN].iloc[:fa.SHAP_CHUNK_ROWS + 20], workers=2)
    np.testing.assert_array_equal(pooled["values"][:200], inter["values"])  # results do not depend on workers


def test_shap_is_withheld_when_additivity_fails(hgb, monkeypatch):
    pytest.importorskip("shap")
    model, frame, _ = hgb
    monkeypatch.setattr(fa, "raw_margin", lambda model, X: np.zeros(len(X)))
    with pytest.raises(fa.SHAPWithheld, match="additive"):
        fa.shap_importance(DEV, model, frame, DESIGN)
    with pytest.raises(fa.SHAPWithheld):
        fa.shap_interactions(DEV, model, frame.iloc[:300], DESIGN, workers=1)


def test_shap_importance_and_interactions(hgb):
    pytest.importorskip("shap")
    model, frame, _ = hgb
    importance = fa.shap_importance(DEV, model, frame, DESIGN, return_values=True)
    table = importance["table"]
    declared = ["clock", "offense_margin", "defense_in_penalty", "endgame_window", "off_lineup_ft_pct_min",
                "prev_end", "foul_differential"]
    assert importance["rows"] == len(frame) and {r["feature"] for r in table} == set(declared)
    assert importance["declared"] == declared
    j = [i for i, c in enumerate(DESIGN) if c.startswith("prev_end=")]
    np.testing.assert_allclose(importance["declared_values"][:, declared.index("prev_end")],
                               importance["values"][:, j].sum(axis=1))  # prev_end = the sum over its indicators
    assert np.array_equal(importance["positions"], fa.shap_sample(frame, 0))
    assert fa.shap_importance(DEV, model, frame, DESIGN)["table"] == table
    inter = fa.shap_interactions(DEV, model, frame, DESIGN, workers=1)
    assert inter["rows"] == min(len(frame), fa.SHAP_INTERACTION_SAMPLE)
    named = {(r["feature_a"], r["feature_b"]): r for r in inter["named"]}
    assert set(named) == set(fa.NAMED_PAIRS)
    declared_set = set(declared)
    assert all(r["available"] == (a in declared_set and b in declared_set) for (a, b), r in named.items())
    assert named[("off_lineup_ft_pct_min", "endgame_window")]["available"]
    top = [(r["feature_a"], r["feature_b"]) for r in inter["top_pairs"]]
    assert len(top) == fa.SHAP_TOP_PAIRS
    named_sets = {frozenset(p) for p in fa.NAMED_PAIRS}
    assert not {frozenset(p) for p in top} & named_sets  # the named pairs are excluded from the ranking
    assert all(a != b for a, b in top) and ("prev_end", "prev_end") not in top
    values = [r["mean_abs_interaction"] for r in inter["top_pairs"]]
    assert values == sorted(values, reverse=True)
    with pytest.raises(foul_lock.OutcomeLocked):
        fa.shap_importance("2024-25", model, frame.assign(season="2024-25"), DESIGN)


# --- [E] partial dependence -----------------------------------------------------------------------------------------

def _view(model):
    from sklearn.base import BaseEstimator, ClassifierMixin

    class View(ClassifierMixin, BaseEstimator):
        def fit(self, X=None, y=None):
            self.classes_ = np.array([0, 1])
            return self

        def predict_proba(self, X):
            return model.predict_proba(np.asarray(X, dtype=float))

    return View().fit()


def test_partial_dependence_uses_pd_grid_the_missing_point_and_centred_ice(hgb):
    model, frame, _ = hgb
    view = _view(model)
    result = fa.partial_dependence_table(DEV, view, frame, DESIGN, ["defense_in_penalty", "prev_end",
                                                                    "off_lineup_ft_pct_min", "clock"])
    positions = fa.pd_sample(frame, 0)
    assert result["rows"] == len(positions) == min(len(frame), fa.PD_SAMPLE)
    by_name = {f["feature"]: f for f in result["features"]}
    penalty = by_name["defense_in_penalty"]["grid"]
    assert [g["value"] for g in penalty] == [0.0, 1.0] and penalty[1]["pd"] > penalty[0]["pd"]
    X = frame.iloc[positions][DESIGN].reset_index(drop=True)
    assert [g["value"] for g in by_name["clock"]["grid"]] == pytest.approx(foul_spec.pd_grid(X["clock"]))
    prev = by_name["prev_end"]
    assert prev["categorical"] and [g["value"] for g in prev["grid"]] == PREV
    Xc = X.copy()
    Xc[INDICATORS] = 0.0
    Xc["prev_end=made_ft_last"] = 1.0
    assert prev["grid"][1]["pd"] == pytest.approx(model.predict_proba(Xc.to_numpy())[:, 1].mean())
    ft = by_name["off_lineup_ft_pct_min"]
    assert ft["missing_rows"] == int(X["off_lineup_ft_pct_min"].isna().sum()) > 0
    Xm = X.copy()
    Xm["off_lineup_ft_pct_min"] = np.nan
    assert ft["missing_value"]["pd"] == pytest.approx(model.predict_proba(Xm.to_numpy())[:, 1].mean())
    assert all(not math.isnan(g["value"]) for g in ft["grid"])  # missing is never a grid point
    for row in penalty:
        assert row["centred_ice_q10"] <= row["centred_ice_q50"] <= row["centred_ice_q90"]
    assert penalty[0]["centred_ice_q50"] == 0.0  # centred at the first grid value
    calibrated = fa.partial_dependence_table(DEV, view, frame, DESIGN, ["defense_in_penalty"], platt=(0.3, 1.2))
    raw0 = model.predict_proba(X.assign(defense_in_penalty=0.0).to_numpy())[:, 1]
    assert calibrated["features"][0]["grid"][0]["pd"] == pytest.approx(foul_spec.platt_map(raw0, 0.3, 1.2).mean())


def test_partial_dependence_reads_filter_the_e_sample(hgb):
    model, frame, _ = hgb
    view = _view(model)
    hack = (frame["clock"] > fa.HACK_CLOCK_SECONDS).to_numpy()
    positions = fa.pd_sample(frame, 0)
    result = fa.partial_dependence_table(DEV, view, frame, DESIGN, ["off_lineup_ft_pct_min"], row_mask=hack,
                                         label="hack")
    assert result["rows"] == int(hack[positions].sum()) and result["subset"] == "hack"
    filtered = frame.iloc[positions[hack[positions]]]["off_lineup_ft_pct_min"]
    assert [g["value"] for g in result["features"][0]["grid"]] == pytest.approx(foul_spec.pd_grid(filtered))
    empty = fa.partial_dependence_table(DEV, view, frame.assign(off_lineup_ft_pct_min=np.nan), DESIGN,
                                        ["off_lineup_ft_pct_min"], row_mask=hack)
    assert empty["features"][0]["available"] is False and empty["features"][0]["empty"] is True


# --- [G] subsets ----------------------------------------------------------------------------------------------------

def test_subset_metrics_cover_declared_subsets_and_both_base_rates():
    frame = pd.concat([_context_frame(season="2020-21"), _context_frame(season="2021-22", seed=4)],
                      ignore_index=True)
    frame["game_id"] = frame["season"].str[:4] + frame["game_id"]
    rng = np.random.default_rng(0)
    p_ref = np.full(len(frame), 0.2)
    p_model = special.expit(-1.4 + 0.002 * (720 - frame["clock"].to_numpy()) * (frame["period"] >= 4))
    y = (rng.random(len(frame)) < p_model).astype(float)
    rates = fa.subset_base_rates(frame, y)
    result = fa.subset_metrics(("2020-21", "2021-22"), frame, y, p_model, p_ref, 0.2, source="out_of_fold", k=0,
                               subset_rates=rates, by_season=True, training_seasons=["2020-21", "2021-22"])
    table = {r["subset"]: r for r in result["table"]}
    assert set(table) == {"all", *fa.SUBSETS, "season:2020-21", "season:2021-22"}
    assert table["all"]["rows"] == len(frame) and table["era_2022_23_to_shift"]["available"] is False
    assert table["era_2020_21"]["rows"] == table["season:2020-21"]["rows"]
    assert table["era_2021_22"]["rows"] == table["season:2021-22"]["rows"]
    j = fa.SUBSETS.index("endgame")
    assert table["endgame"]["bootstrap"]["season_index"] == [0, 1000 + j]  # stream('training_subset_bootstrap', j)
    assert table["season:2021-22"]["bootstrap"]["season_index"] == [0, 1101]  # [SEED, 0, 1100 + i]
    allrow = table["all"]
    assert allrow["mcfadden_model"] == pytest.approx(
        foul_eval.mcfadden(allrow["ll_model"], foul_eval.base_rate_log_loss(y, 0.2)))
    end = table["endgame"]
    mask = foul_eval.endgame_mask(frame["period"], frame["clock"])
    assert end["training_subset_rate"] == pytest.approx(y[mask].mean())
    assert end["mcfadden_model_subset_rate"] == pytest.approx(
        foul_eval.mcfadden(end["ll_model"], foul_eval.base_rate_log_loss(y[mask], y[mask].mean())))
    assert table["period_4"]["delta_log_loss"] < 0
    scored = _context_frame(season="2021-22", seed=8)
    y2 = (rng.random(len(scored)) < 0.2).astype(float)
    test = fa.subset_metrics("2021-22", scored, y2, np.full(len(y2), 0.21), np.full(len(y2), 0.2), 0.2,
                             source="test", k=2)
    po = next(r for r in test["table"] if r["subset"] == "playoffs")
    assert po["bootstrap"]["season_index"] == [2, 1008]  # O: [SEED, 2, 1008]


# --- [H] [I-ii] [N] -------------------------------------------------------------------------------------------------

def test_foul_type_profile_and_calibration_tables():
    rng = np.random.default_rng(7)
    n = 3000
    p = special.expit(rng.normal(-1.6, 0.7, n))
    y = (rng.random(n) < p).astype(float)
    types = fa.foul_type_summary(DEV, {"y_shooting": y, "y_nonshooting": 1 - y},
                                 {"y_shooting": p, "y_nonshooting": 1 - p},
                                 {"y_shooting": 0.18, "y_nonshooting": 0.82},
                                 shap_by_type={"y_shooting": {"table": [{"feature": "clock", "mean_abs_shap": 0.2},
                                                                        {"feature": "period", "mean_abs_shap": 0.1}]},
                                               "y_nonshooting": {"withheld": True, "reason": "additivity"}})
    assert [r["feature"] for r in types["table"][0]["top_features"]] == ["clock", "period"]
    assert types["table"][0]["mcfadden"] > 0 and types["table"][1]["top_features"]["withheld"] is True
    X = pd.DataFrame({"off_lineup_ft_pct_min": rng.uniform(0.5, 0.9, n), "off_star": rng.integers(0, 2, n) * 1.0,
                      "season": DEV})
    endgame = rng.random(n) < 0.1
    phi = np.c_[np.where(endgame, -(X["off_lineup_ft_pct_min"] - 0.7), 0.0), 0.1 * X["off_star"]]
    profile = fa.feature_profile_summary(DEV, phi, X[["off_lineup_ft_pct_min", "off_star"]],
                                         ["off_lineup_ft_pct_min", "off_star", "missing_feature"], endgame)
    with pytest.raises(foul_lock.OutcomeLocked):
        fa.feature_profile_summary(DEV, phi, X.assign(season="2024-25"), ["off_star"], endgame)
    rows = {r["feature"]: r for r in profile["table"]}
    assert rows["off_lineup_ft_pct_min"]["mean_abs_shap_other"] == 0 and rows["missing_feature"]["available"] is False
    report = fa.calibration_report(DEV, y, p, 0.18, np.where(endgame, 4.0, 2.0), np.where(endgame, 100.0, 400.0),
                                   threshold=0.3)
    assert report["all"]["available"] and report["all"]["classification"]["threshold"] == 0.3
    assert len(report["all"]["reliability"]["equal_count"]) == 10 and abs(report["all"]["calibration"]["slope"] - 1) < 0.2


# --- [I-i] players --------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def players_data():
    return fa.synthetic_players(games=260, possessions=100, players_per_team=10, teams=12, effect_sd=0.3, seed=5)


def test_player_effects_recover_planted_effects(players_data):
    d = players_data
    result = fa.player_effects(DEV, d["lineups"], d["y"], d["p_offset"], minimum=500, bootstrap=8)
    table = pd.DataFrame(result["table"])
    assert result["players"]["def"] > 50 and result["players"]["off"] > 50
    assert result["penalty"]["lambda"] in fa.PLAYER_LAMBDA_GRID and result["penalty"]["folds"] == 5
    for side, truth in (("def", d["def_effects"]), ("off", d["off_effects"])):
        part = table[table["side"] == side]
        assert np.corrcoef(part["effect"], part["person_id"].map(truth))[0, 1] > 0.6
    assert len(result["ranked"]["def"]["top"]) == fa.PLAYER_TOP and result["bootstrap"]["converged"] == 8
    assert "[20261211, 0, 4000]" in result["bootstrap"]["rng"]  # stream('player_bootstrap', 0)
    test = fa.player_effects("2021-22", d["lineups"].assign(season="2021-22"), d["y"], d["p_offset"], k=2,
                             minimum=500, bootstrap=2, penalty=result["penalty"]["lambda"])
    assert "[20261211, 2, 4000]" in test["bootstrap"]["rng"] and test["penalty"]["source"].startswith("given")


def test_player_replication_correlates_two_samples_of_the_same_effects(players_data):
    d = players_data
    rng = np.random.default_rng(1)
    eta = sum(d["lineups"][f"def_player_{i}"].map(d["def_effects"]).to_numpy(float) for i in range(1, 6))
    eta += sum(d["lineups"][f"off_player_{i}"].map(d["off_effects"]).to_numpy(float) for i in range(1, 6))
    y2 = (rng.random(len(eta)) < special.expit(fa._logit(d["p_offset"]) + eta)).astype(float)
    second = d["lineups"].assign(season="2021-22")
    a = fa.player_effects(DEV, d["lineups"], d["y"], d["p_offset"], minimum=500, bootstrap=0)
    b = fa.player_effects("2021-22", second, y2, d["p_offset"], minimum=500, bootstrap=0,
                          penalty=a["penalty"]["lambda"])  # the test season reuses the training lambda
    counts = fa.eligibility_counts(d["lineups"], second, minimum=500)
    assert counts["def"]["season_rule"] == a["players"]["def"] == counts["def"]["both_rules"]
    rep = fa.player_replication(("2020-21", "2021-22"), a, b)
    sides = {r["side"]: r for r in rep["table"]}
    assert sides["def"]["players"] > 50 and sides["def"]["pearson"] > 0.4 and sides["off"]["spearman"] > 0.4
    with pytest.raises(foul_lock.OutcomeLocked):
        fa.player_replication(DEV, a, b)


def test_ridge_offset_matches_unpenalized_glm_at_tiny_penalty():
    import statsmodels.api as sm
    from scipy import sparse

    rng = np.random.default_rng(3)
    X = (rng.random((4000, 3)) < 0.3).astype(float)
    offset = rng.normal(-1.5, 0.3, 4000)
    y = (rng.random(4000) < special.expit(offset + 0.2 + X @ [0.5, -0.4, 0.1])).astype(float)
    ours = fa._ridge_logistic(sparse.csr_matrix(X), y, offset, 1e-8)
    glm = sm.GLM(y, sm.add_constant(X), family=sm.families.Binomial(), offset=offset).fit()
    np.testing.assert_allclose(ours["theta"], glm.params, atol=1e-4)


# --- [J] officials --------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def officials_data():
    d = fa.synthetic_officials(games=260, possessions=120, officials=30, official_sd=0.25, game_sd=0.08, seed=4)
    d["crews"] = dict(d["crews"])
    d["crews"][d["frame"]["game_id"].iloc[0]] = ""          # a game with an unknown crew is excluded, not imputed
    return d


def test_official_variance_and_effects_by_laplace_with_vb_cross_check(officials_data):
    d = officials_data
    result = fa.official_effects(DEV, d["frame"], d["y"], d["p_offset"], d["crews"])
    official = result["components"]["official"]
    realized = float(np.std(list(d["effects"].values())))
    assert result["method"].startswith("Laplace") and result["converged"]
    assert result["excluded_games_unknown_crew"] == 1 and result["excluded_rows_unknown_crew"] == 120
    assert official["sd_interval_95"][0] < realized < official["sd_interval_95"][1]
    assert abs(official["sd"] - realized) < 0.08
    game = result["components"]["game"]
    share = 3 * official["sd"] ** 2 / (3 * official["sd"] ** 2 + game["sd"] ** 2)
    assert result["official_share_of_between_game_variance"] == pytest.approx(share)
    table = pd.DataFrame(result["table"])
    assert np.corrcoef(table["effect_mode"], table["official_id"].map(d["effects"]))[0, 1] > 0.8
    assert (table["effect_sd"] > 0).all() and (table["effect_sd"] < official["sd"]).all()
    assert len(result["top"]) == fa.REF_TOP and result["top"][0]["effect_mode"] >= result["bottom"][0]["effect_mode"]
    vb = result["vb_cross_check"]
    assert vb["priors"] == {"vcp_p": 2.0, "fe_p": 2.0} and "offset" in vb["method"] and vb["official_sd"] > 0.05
    design = fa.official_design(["g1", "g2"], {"g1": "1|2", "g2": "1|2|3"})  # an incomplete crew is unknown
    assert design["excluded_games"] == 1 and design["games"] == ["g2"]


def test_vb_cross_check_adds_the_offset_to_the_linear_predictor():
    rng = np.random.default_rng(9)
    from scipy import sparse

    n = 6000
    z = sparse.csr_matrix((np.ones(n), (np.arange(n), rng.integers(0, 5, n))), shape=(n, 5))
    offset = rng.normal(-1.2, 0.8, n)
    y = (rng.random(n) < special.expit(offset)).astype(float)
    with_offset = fa.vb_cross_check(y, offset, z)
    without = fa.vb_cross_check(y, np.zeros(n), z)
    assert abs(with_offset["intercept"]) < 0.15 and abs(without["intercept"] - y.mean()) > 0.2


def test_laplace_share_reports_the_game_bound_flag():
    d = fa.synthetic_officials(games=200, possessions=100, officials=30, official_sd=0.0, game_sd=0.1, seed=8)
    result = fa.official_effects(DEV, d["frame"], d["y"], d["p_offset"], d["crews"], cross_check=False)
    official = result["components"]["official"]
    assert official["sd_interval_95"][0] == 0.0 and official["sd"] < 0.06
    assert isinstance(result["components"]["game"]["at_lower_bound"], bool)
    assert result["official_share_of_between_game_variance"] is not None and "lower bound" in result["share_note"]


def test_laplace_matches_glm_with_fixed_effects_when_variance_is_large():
    import statsmodels.api as sm
    from scipy import sparse

    rng = np.random.default_rng(5)
    n, k = 6000, 4
    z = sparse.csr_matrix((np.ones(n), (np.arange(n), rng.integers(0, k, n))), shape=(n, k))
    offset = rng.normal(-1.2, 0.3, n)
    y = (rng.random(n) < special.expit(offset + z @ np.array([0.5, -0.5, 0.2, 0.0]))).astype(float)
    mode = fa._Laplace(y, offset, z, None).mode(50.0, 0.0)
    effects = 50.0 * mode["theta"][1:] + mode["theta"][0]
    glm = sm.GLM(y, z.toarray(), family=sm.families.Binomial(), offset=offset).fit()
    np.testing.assert_allclose(effects, glm.params, atol=2e-3)


def test_laplace_is_maximum_likelihood_with_random_effect_log_determinant_only():
    """Review finding STAT-1: glmer's Laplace term covers the random effects only (b0 at the joint mode, never
    integrated); the conditional variances hold b0 fixed. Checked against a dense brute-force computation."""
    from scipy import sparse

    rng = np.random.default_rng(21)
    n, k, g = 900, 6, 40
    games = rng.integers(0, g, n)
    crew = np.stack([rng.choice(k, 3, replace=False) for _ in range(g)])
    rows, cols = np.repeat(np.arange(n), 3), crew[games].ravel()
    z_off = sparse.csr_matrix((np.ones(3 * n), (rows, cols)), shape=(n, k))
    z_game = sparse.csr_matrix((np.ones(n), (np.arange(n), games)), shape=(n, g))
    offset = rng.normal(-1.4, 0.4, n)
    y = (rng.random(n) < special.expit(offset + z_off @ rng.normal(0, 0.3, k))).astype(float)
    so, sg = 0.3, 0.2
    model = fa._Laplace(y, offset, z_off, z_game)
    mode = model.mode(so, sg)
    theta = mode["theta"]
    design = np.hstack([np.ones((n, 1)), so * z_off.toarray(), sg * z_game.toarray()])
    eta = offset + design @ theta
    mu = special.expit(eta)
    f = float(np.sum(y * eta - np.logaddexp(0.0, eta)) - 0.5 * theta[1:] @ theta[1:])
    hessian = design.T @ (design * (mu * (1 - mu))[:, None]) + np.diag([0.0, *np.ones(k + g)])
    h_vv = hessian[1:, 1:]                                   # random effects only (official and game blocks)
    with np.errstate(all="ignore"):                          # spurious BLAS floating-point flags on some builds
        sign, logdet_vv = np.linalg.slogdet(h_vv)
        _, logdet_all = np.linalg.slogdet(hessian)            # the REML-type variant must differ
    assert sign > 0
    assert mode["loglik"] == pytest.approx(f - 0.5 * logdet_vv, abs=1e-8)
    assert abs((f - 0.5 * logdet_all) - mode["loglik"]) > 1e-3
    inverse = np.linalg.inv(mode["random_cholesky"])
    np.testing.assert_allclose(np.sum(inverse ** 2, axis=0), np.diag(np.linalg.inv(h_vv))[:k], rtol=1e-8)


# --- [K] crowd ------------------------------------------------------------------------------------------------------

def test_crowd_model_centres_attendance_and_has_no_empty_arena_term():
    rng = np.random.default_rng(14)
    frame = _context_frame(n_games=300, per_game=50, seed=15)
    gids = sorted(frame["game_id"].unique())
    attendance = rng.uniform(8_000, 20_000, len(gids))
    attendance[-20:] = np.nan
    attendance[0] = 0.0                          # a recorded 0 is missing, never imputed
    crowd = pd.DataFrame({"game_id": gids, "attendance": attendance, "season": DEV, "l2m_subset": 1})
    att = frame["game_id"].map(dict(zip(gids, attendance))).to_numpy()
    defense_home = 1 - frame["offense_home"].to_numpy()
    log_att = np.log1p(np.nan_to_num(att, nan=15_000.0))
    eta = -1.5 - 0.2 * defense_home + 0.8 * defense_home * (log_att - np.log1p(15_000.0))
    y = (rng.random(len(frame)) < special.expit(eta)).astype(float)
    result = fa.crowd_l2m_model(DEV, frame, y, crowd)
    terms = {r["term"]: r for r in result["table"]}
    assert {"defense_home", "attendance", "defense_home:attendance"} <= set(terms)
    assert "none" in result["empty_arena_term"] and result["available"] and result["games"] == len(gids) - 21
    kept = (frame["game_id"].isin([g for g, a in zip(gids, attendance) if a > 0])).to_numpy()
    assert result["attendance_centre_log1p"] == pytest.approx(np.log1p(att[kept]).mean())
    assert terms["defense_home:attendance"]["lower_95"] > 0
    missing = fa.crowd_l2m_model(DEV, frame, y, crowd.assign(attendance=np.nan))
    assert missing["available"] is False and "missing" in missing["reason"]


def test_rare_binary_terms_are_dropped_with_their_interactions():
    games = np.repeat([f"g{i}" for i in range(100)], 5)
    exog = pd.DataFrame({"const": 1.0, "rare": np.isin(games, [f"g{i}" for i in range(29)]).astype(float),
                         "common": (np.arange(500) % 2) * 1.0, "constant": 2.0, "x": np.linspace(0, 1, 500)})
    exog["rare:x"] = exog["rare"] * exog["x"]
    kept, dropped = fa.drop_rare_terms(exog, games, parents={"rare:x": ("rare", "x")})
    assert list(kept.columns) == ["const", "common", "x"]
    assert {d["term"] for d in dropped} == {"rare", "constant", "rare:x"}
    assert next(d for d in dropped if d["term"] == "rare")["games_with_1"] == 29  # fewer than 30 games
    exog["rare"] = np.isin(games, [f"g{i}" for i in range(30)]).astype(float)
    assert "rare" in fa.drop_rare_terms(exog, games)[0].columns


def test_home_effect_by_season_and_pooled_empty_season_contrast():
    rng = np.random.default_rng(13)
    frames = [_context_frame(n_games=250, per_game=40, seed=s, season=season) for s, season in
              ((1, "2020-21"), (2, "2021-22"))]
    frame = pd.concat(frames, ignore_index=True)
    frame["game_id"] = frame["season"].str[:4] + frame["game_id"]
    defense_home = 1 - frame["offense_home"].to_numpy()
    home_effect = np.where(frame["season"] == "2020-21", 0.0, -0.3)
    y = (rng.random(len(frame)) < special.expit(-1.5 + home_effect * defense_home)).astype(float)
    result = fa.home_effect_by_season(("2020-21", "2021-22"), frame, y, pooled_seasons=("2020-21", "2021-22"))
    per = {r["season"]: r["defense_home"] for r in result["per_season"]}
    assert per["2021-22"]["upper_95"] < 0 and per["2020-21"]["lower_95"] < 0 < per["2020-21"]["upper_95"]
    pooled = {r["term"]: r for r in result["pooled"]["terms"]}
    assert pooled["defense_home_x_season_2020_21"]["coef"] > 0.1
    only = fa.home_effect_by_season(("2020-21", "2021-22"), frame, y, pooled_seasons=("2021-22",))
    assert only["pooled"] is None


# --- [L] history ----------------------------------------------------------------------------------------------------

def test_two_history_models_share_rows_and_draws():
    rng = np.random.default_rng(21)
    frame = _games(300, 60)
    n = len(frame)
    p_offset = np.full(n, 0.18)
    y = np.zeros(n)
    for g in range(300):
        prev = []
        for j in range(60):
            i = g * 60 + j
            eta = np.log(0.18 / 0.82) + (0.5 if prev and prev[-1] == 1 else 0.0)
            y[i] = float(rng.random() < special.expit(eta))
            prev.append(y[i])
    lags = fa.outcome_lags(DEV, frame, y)
    assert np.isnan(lags.loc[0, "lag_1"]) and lags.loc[1, "lag_1"] == y[0] and lags.loc[5, "lag_3"] == y[2]
    frame = frame.assign(**{c: lags[c] for c in lags.columns})
    frame["recent_foul"] = np.where(frame["lag_1"].isna(), np.nan,
                                    ((frame["lag_1"] == 1) | (frame["lag_2"] == 1)).astype(float))
    frame["foul_differential"] = rng.integers(-3, 4, n).astype(float)
    shuffled = frame.sample(frac=1.0, random_state=0)
    order = shuffled.index.to_numpy()
    result = fa.history_models(DEV, shuffled.reset_index(drop=True), y[order], p_offset[order], bootstrap=20)
    assert result["rows"] == 300 * 50 and result["rows_excluded_missing_lag_or_covariate"] == 300 * 10
    assert result["recent_foul_equals_lag1_or_lag2"] is True
    assert "[20261211, 0, 5000]" in result["bootstrap_rng"]  # stream('history_bootstrap', 0)
    lagged = {r["term"]: r for r in result["models"]["lags"]["table"]}
    stage5 = {r["term"]: r for r in result["models"]["stage5_comparable"]["table"]}
    assert "recent_foul" not in lagged and "lag_1" not in stage5  # two models, never in one
    assert lagged["lag_1"]["bootstrap_lower_95"] > 0.15 and abs(lagged["lag_7"]["coef"]) < 0.2
    assert stage5["recent_foul"]["coef"] > 0
    assert result["models"]["lags"]["rows"] == result["models"]["stage5_comparable"]["rows"]
    broken = frame.copy()
    broken.loc[7, "lag_4"] = 1 - y[3]
    with pytest.raises(fa.AnalysisError, match="lag_4"):
        fa.history_models(DEV, broken, y, p_offset, bootstrap=0)


def test_newton_logistic_matches_statsmodels_with_weights_and_offset():
    import statsmodels.api as sm

    rng = np.random.default_rng(2)
    x = np.column_stack([np.ones(3000), rng.normal(size=3000), (rng.random(3000) < 0.3) * 1.0])
    offset = rng.normal(-1.5, 0.3, 3000)
    y = (rng.random(3000) < special.expit(offset + x @ [0.1, 0.4, -0.3])).astype(float)
    w = rng.integers(0, 3, 3000).astype(float)
    ours = fa._newton_logistic(x, y, offset, weights=w)
    glm = sm.GLM(y, x, family=sm.families.Binomial(), offset=offset, freq_weights=w).fit()
    assert ours["converged"] and np.allclose(ours["beta"], glm.params, atol=1e-8)


# --- [M] learning curve ---------------------------------------------------------------------------------------------

def test_learning_curve_fits_fraction_means_with_scaled_n():
    rng = np.random.default_rng(31)
    a, b, c = 0.06, 2.0, 0.45
    fractions = (0.1, 0.2, 0.35, 0.5, 0.75, 1.0)
    rows = [{"n": 160_000 * f + 500 * s * (f < 1), "seed": s, "fraction": f, "season": DEV,
             "skill": a - b * (160_000 * f) ** (-c) + rng.normal(0, 2e-5)} for f in fractions for s in range(3)]
    result = fa.learning_curve(DEV, pd.DataFrame(rows), bootstrap=60)
    fit = result["fit"]
    assert len(result["points"]) == 18 and len(result["fraction_means"]) == 6
    assert fit["n_scale"] == pytest.approx(160_000) and fit["a"] == pytest.approx(a, abs=2e-3)
    assert fit["extrapolation"]["2x"] == pytest.approx(a - b * (2 * 160_000.0) ** (-c), abs=1e-3)
    lo, hi = result["bootstrap"]["intervals_95"]["extrapolation_5x"]
    assert lo <= fit["extrapolation"]["5x"] <= hi and "evaluation rows fixed" in result["bootstrap"]["interval_label"]
    assert "[20261211, 0, 6200]" in result["bootstrap"]["rng"]
    sizes = np.array(fractions)
    exact = fa._fit_power_law(sizes, a - 0.01 * sizes ** (-0.45))  # n scaled by max(n)
    assert exact["b"] == pytest.approx(0.01, rel=1e-3) and exact["c"] == pytest.approx(0.45, rel=1e-3)
    assert 1e-6 <= exact["c"] <= 5.0


# --- serialization and CLI ------------------------------------------------------------------------------------------

def test_results_are_json_serializable(officials_data, players_data):
    d = officials_data
    result = fa.official_effects(DEV, d["frame"], d["y"], d["p_offset"], d["crews"], cross_check=False)
    json.dumps(fa.jsonable(result), allow_nan=False)
    players = fa.player_effects(DEV, players_data["lineups"], players_data["y"], players_data["p_offset"],
                                minimum=500, bootstrap=1)
    json.dumps(fa.jsonable(players), allow_nan=False)
    assert fa.jsonable({"a": (np.float64("nan"), np.int64(2), np.array([1.5, np.inf]))}) == {"a": [None, 2, [1.5, None]]}


def test_cli_bench_writes_new_directory_only(tmp_path, capsys):
    out = tmp_path / "bench"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert fa.main(["bench", "--output", str(out), "--games", "60", "--possessions", "30"]) == 0
    report = json.loads((out / "bench.json").read_text())
    assert report["synthetic"] and report["official_effects_planted_sd_0.05"]["rows"] == 1800
    assert report["official_effects_planted_sd_0.15"]["share"] is not None
    with pytest.raises(FileExistsError):
        fa.main(["bench", "--output", str(out), "--games", "60", "--possessions", "30"])
    assert fa.main(["constants"]) == 0


def test_lightgbm_interactions_pass_additivity_with_nan_in_a_column_unseen_missing_in_training():
    """A NaN at prediction in a column with no missing value in training (LightGBM missing_type None reads it as
    0.0): the interaction values are computed on that reading and stay additive; predictions are unchanged."""
    _need_lightgbm()
    pytest.importorskip("shap")
    import lightgbm as lgb

    rng = np.random.default_rng(12)
    n = 3000
    x = np.column_stack([rng.normal(size=n), rng.normal(size=n), rng.normal(size=n)])
    y = (rng.random(n) < special.expit(-1 + x[:, 0] * x[:, 1] + 0.5 * x[:, 2])).astype(int)
    booster = lgb.train({"objective": "binary", "verbosity": -1, "num_threads": 2, "seed": 3, "num_leaves": 15},
                        lgb.Dataset(x, label=y), num_boost_round=30)
    test = x[:300].copy()
    test[:40, 2] = np.nan  # never missing in training
    mapped, columns = fa.lightgbm_missing_as_zero(booster, test)
    assert columns == [2] and np.array_equal(booster.predict(mapped, raw_score=True),
                                             booster.predict(test, raw_score=True))
    inter = fa.tree_shap_interaction_values(booster, test, workers=1)
    assert inter["row_sum_error"] <= fa.SHAP_ADDITIVITY_TOL and inter["lightgbm_nan_as_zero_columns"] == [2]


def test_nan_as_zero_report_states_the_substitution_without_changing_anything():
    """STAT-3: a LightGBM model trained without missing crew values reads a NaN there as 0.0; the report lists the
    columns, rows and games affected (HGB: NaN counts and scikit-learn's rule), and never raises."""
    _need_lightgbm()
    import lightgbm as lgb
    from sklearn.ensemble import HistGradientBoostingClassifier

    rng = np.random.default_rng(31)
    n = 2000
    x = pd.DataFrame({"crew_rate_mean": rng.uniform(0.16, 0.19, n), "clock": rng.uniform(0, 720, n),
                      "lineup": rng.normal(size=n)})
    x.loc[rng.random(n) < 0.1, "lineup"] = np.nan  # missing in training: LightGBM learns a missing path
    y = (rng.random(n) < special.expit(-1.5 + 20 * (x["crew_rate_mean"] - 0.175))).astype(int)
    booster = lgb.train({"objective": "binary", "verbosity": -1, "num_threads": 2, "seed": 3, "num_leaves": 7},
                        lgb.Dataset(x.to_numpy(), label=y), num_boost_round=20)
    scored = x.iloc[:200].copy()
    scored.iloc[:15, 0] = np.nan  # unknown crew at scoring
    games = np.repeat(np.arange(20), 10)
    report = fa.nan_as_zero_report(booster, scored, games=games)
    assert report["family"] == "lightgbm" and report["nan_as_zero_columns"] == ["crew_rate_mean"]
    assert report["nan_as_zero_rows_by_column"] == {"crew_rate_mean": 15}
    assert report["nan_as_zero_rows"] == 15 and report["nan_as_zero_games"] == 2
    filled = scored.copy()
    filled.iloc[:15, 0] = 0.0
    assert np.array_equal(booster.predict(scored.to_numpy(), raw_score=True),
                          booster.predict(filled.to_numpy(), raw_score=True))
    assert fa.nan_as_zero_report(booster, x.iloc[:200])["nan_as_zero_rows"] == 0
    hgb = HistGradientBoostingClassifier(max_iter=5).fit(x.to_numpy(), y)
    report = fa.nan_as_zero_report(hgb, scored)
    assert report["family"] == "hgb" and report["missing_by_column"]["crew_rate_mean"] == 15
