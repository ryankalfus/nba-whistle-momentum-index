"""foul-model-v1 contract tests on synthetic development-season data; software behavior, not scientific validity.

Only the always-readable development seasons (2020-21, 2021-22) carry targets here, written and read through
``foul_lock``. LightGBM tests skip when LightGBM cannot be imported for any reason (core-only installs, or macOS
without an OpenMP runtime on the loader path).
"""

import copy
import hashlib
import io
import json
import math
import os
import pickle
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from threadpoolctl import threadpool_limits

from foul_stage4_fixtures import accept_synthetic_stage2, binding_of, cli_prelude, synthetic_tables, write_tables
from plan_stage5_fixtures import SPLIT as STAGE5_SPLIT, synthetic as stage5_synthetic
from whistle_research import foul_features, foul_guard, foul_lock, foul_model as fm, foul_spec, foul_state, meeting_ab
from whistle_research import plan_stage5

try:  # any failure (missing package, missing libomp) skips the LightGBM tests
    import lightgbm  # noqa: F401
    HAVE_LGBM = True
except Exception:
    HAVE_LGBM = False
needs_lgbm = pytest.mark.skipif(not HAVE_LGBM, reason="lightgbm unavailable")

SRC = Path(__file__).resolve().parents[2] / "src"
REAL_CHECK_STAGE2_BINDING = fm.check_stage2_binding
SMOKE_HGB = {"family": "hgb", "config_id": "hgb-000", "grid_index": 0, "best_iter": 12,
             "params": {"learning_rate": 0.1, "max_leaf_nodes": 15, "min_samples_leaf": 20, "l2_regularization": 0.0}}
SMOKE_LGBM = {"family": "lightgbm", "config_id": "lightgbm-000", "grid_index": 0, "best_iter": 12,
              "params": {"num_leaves": 15, "learning_rate": 0.1, "min_child_samples": 20, "lambda_l2": 0.0,
                         "feature_fraction": 1.0}}


@pytest.fixture(scope="module", autouse=True)
def _synthetic_stage2():
    with accept_synthetic_stage2():
        yield


@pytest.fixture(scope="module")
def tables(tmp_path_factory, _synthetic_stage2):
    frame, targets = synthetic_tables()
    return write_tables(tmp_path_factory.mktemp("foul_model") / "features", frame, targets)


@pytest.fixture(scope="module")
def dev(tables):
    split = fm.SPLITS["dev"]
    return {part: fm.load_data(tables, None, split.part(part)) for part in ("tune_train", "tune_eval")}


def selection(main=SMOKE_HGB, platt=None, **extra):
    return {"main": main, "hgb_best": SMOKE_HGB, "lightgbm_best": SMOKE_LGBM if HAVE_LGBM else None,
            "logistic_best": {"family": "logistic", "config_id": "logistic-000", "grid_index": 0, "params": {"C": 0.1}},
            "calibration": {"method": "platt" if platt else "none", "map": platt}, "target": "y_any", **extra}


# --- constants come from foul_spec ------------------------------------------------------------------

def test_constants_are_foul_spec_declarations():
    assert fm.SEED == foul_spec.SEED and fm.CLIP == foul_spec.CLIP and fm.THREADS == foul_spec.THREADS == 8
    assert fm.HGB_GRID == foul_spec.HGB_GRID and fm.LIGHTGBM_GRID == foul_spec.LIGHTGBM_GRID
    assert fm.HGB_FIXED == foul_spec.HGB_FIXED and fm.HGB_FIXED["tol"] == 0.0
    assert fm.HGB_FIXED["categorical_features"] is None and fm.HGB_FIXED["random_state"] == foul_spec.SEED
    assert fm.LIGHTGBM_FIXED == foul_spec.LIGHTGBM_FIXED and fm.LIGHTGBM_FIXED["num_threads"] == 8
    assert fm.LOGISTIC_C_GRID == (0.01, 0.1, 1.0) and fm.LOGISTIC_MAX_ITER == 5000
    assert (fm.EARLY_STOP_FRACTION, fm.EARLY_STOP_PATIENCE, fm.MAX_ITER_TREES) == (0.1, 50, 3000)
    assert fm.CALIBRATION_BAND == (0.9, 1.1) and fm.REFERENCE_C == 0.1 and fm.OOF_FOLDS == 5
    assert fm.LC_FRACTIONS == (0.1, 0.2, 0.35, 0.5, 0.75, 1.0) and fm.LC_SEEDS == (0, 1, 2)
    assert len(fm.MAIN_FEATURES) == 65 and "recent_foul" not in fm.MAIN_FEATURES
    assert len(fm.grid_configs(fm.DECLARED_GRIDS)) == 36 + 72
    assert [c["params"] for c in fm.grid_configs({"hgb": fm.HGB_GRID})] == foul_spec.grid_configurations("hgb")
    assert [c["params"] for c in fm.grid_configs({"lightgbm": fm.LIGHTGBM_GRID})] == \
        foul_spec.grid_configurations("lightgbm")
    spec = fm.specification()
    assert spec["grids"]["hgb"]["max_leaf_nodes"] == [15, 31, 63] and len(fm.specification_sha256()) == 64


# --- reference ----------------------------------------------------------------------------------

def test_reference_reproduces_plan_stage5_fit_exactly():
    rows, supplement = stage5_synthetic()
    with threadpool_limits(limits=fm.THREADS):
        fitted = plan_stage5.fit(copy.deepcopy(rows), copy.deepcopy(supplement), STAGE5_SPLIT)
    rows, states = fitted["rows"], fitted["states"]
    state = pd.DataFrame([{**r, **s} for r, s in zip(rows, states)])
    state["offense_margin"] = -state["score_difference"]  # foul_state's columns (plan_stage5.context definitions)
    state["offense_home"] = 1 - state["home_defense"]
    frame = pd.concat([state[["game_id", "possession_number", "season"]], foul_features.stage5_context(state)], axis=1)
    complete = np.array([why is None for why in meeting_ab.check_lags(rows)])
    y = np.array([r["outcome"] for r in rows])
    shared_c = fitted["diagnostics"]["validation"]["shared_C"]
    expected = {tuple(i): p for i, p in zip(fitted["predictions"]["row_ids"],
                                            fitted["predictions"]["probabilities"]["context_a"]) if p is not None}
    for fold in plan_stage5.TEST_FOLDS:
        train = complete & frame["season"].isin(fold["train"]).to_numpy()
        test = complete & (frame["season"] == fold["evaluate"]).to_numpy()
        pipe = fm.fit_reference(frame[train], y[train], c=shared_c)
        theirs = fitted["pipelines"][f"{fold['evaluate']}/context_a"]
        assert np.array_equal(pipe.named_steps["model"].coef_, theirs.named_steps["model"].coef_)
        p = fm.predict_reference(pipe, frame[test])
        want = np.array([expected[(g, n)] for g, n in zip(frame["game_id"][test], frame["possession_number"][test])])
        assert np.array_equal(p, want)


def test_reference_is_plan_stage5_pipeline_with_c_01(dev):
    data = dev["tune_train"]
    pipe = fm.fit_reference(data.frame, data.y())
    model = pipe.named_steps["model"]
    assert (model.C, model.solver, model.max_iter) == (0.1, "lbfgs", plan_stage5.MAX_ITER)
    assert fm.REFERENCE_FEATURES == (*plan_stage5.NUMERIC, *plan_stage5.CATEGORICAL)
    reference = fm.fit_variant("reference", data, selection())
    assert np.array_equal(fm.predict_variant("reference", reference, dev["tune_eval"].frame),
                          fm.predict_reference(pipe, dev["tune_eval"].frame))
    unseen = dev["tune_eval"].frame.copy()
    unseen["offense_team_id"] = 1  # unseen team -> all-zero one-hot, still a valid probability
    assert np.isfinite(fm.predict_reference(pipe, unseen)).all()


# --- data ---------------------------------------------------------------------------------------

def test_load_xy_aligns_one_to_one(tables):
    frame, y = fm.load_xy(tables, None, fm.SPLITS["dev"].part("tune_eval"))
    assert set(frame["season"]) == {"2021-22"} and set(frame["game_type"]) == {"regular_season", "playoffs"}
    raw = foul_lock.load_targets(tables, ["2021-22"], purpose="test alignment")
    joined = frame[["game_id", "possession_number"]].merge(raw, on=["game_id", "possession_number"], how="left")
    assert np.array_equal(joined["y_any"].to_numpy(), y)
    assert list(frame.columns) == [*foul_features.KEYS, *foul_features.FEATURE_COLUMNS]
    keys = frame[["game_id", "possession_number"]]
    assert keys.equals(keys.sort_values(["game_id", "possession_number"], kind="mergesort"))
    regular, _ = fm.load_xy(tables, None, fm.Part("x", ("2021-22",), ("regular_season",)))
    assert set(regular["game_type"]) == {"regular_season"}


def test_load_xy_fails_closed_on_misaligned_targets(tmp_path):
    frame, targets = synthetic_tables(games=6, possessions=10, playoff_games=2)
    write_tables(tmp_path / "missing", frame, targets.iloc[1:])
    with pytest.raises(fm.ModelError, match="not 1:1"):
        fm.load_xy(tmp_path / "missing", None, ("2020-21",))
    bad = targets.copy()
    bad.loc[0, "y_any"] = np.nan
    write_tables(tmp_path / "nan", frame, bad)
    with pytest.raises(fm.ModelError, match="non-binary"):
        fm.load_xy(tmp_path / "nan", None, ("2020-21",))


def test_stage2_binding_is_checked_before_any_fit(tmp_path, monkeypatch):
    frame, targets = synthetic_tables(games=4, possessions=8, playoff_games=1)
    directory = write_tables(tmp_path / "f", frame, targets)
    monkeypatch.setattr(fm, "check_stage2_binding", REAL_CHECK_STAGE2_BINDING)
    monkeypatch.setattr(fm, "stage2_binding", lambda: binding_of(directory))
    assert fm.check_stage2_binding(directory) == binding_of(directory)
    fm._SOURCE_CACHE.clear()
    assert fm.verify_features_dir(directory)["receipt_sha256"] == binding_of(directory)["features_receipt_sha256"]
    other = write_tables(tmp_path / "g", *synthetic_tables(games=4, possessions=8, playoff_games=1, seed=1))
    with pytest.raises(fm.ModelError, match="bound Stage 2"):
        fm.verify_features_dir(other)
    monkeypatch.setattr(fm, "stage2_binding", lambda: {**binding_of(directory), "features_manifest_sha256": "0" * 64})
    with pytest.raises(fm.ModelError, match="bound Stage 2 manifest"):
        fm.check_stage2_binding(directory)


def test_committed_alignment_names_the_authoritative_feature_run():
    binding = fm.stage2_binding()
    directory = Path(foul_spec.ROOT) / foul_spec.STAGE2_RUN_DIR / "features_v5"
    if not (directory / "receipt.json").is_file():
        pytest.skip("the Stage 2 output directory is not present in this checkout")
    assert hashlib.sha256((directory / "receipt.json").read_bytes()).hexdigest() == binding["features_receipt_sha256"]
    assert REAL_CHECK_STAGE2_BINDING(directory)["features_manifest_sha256"] == binding["features_manifest_sha256"]
    with pytest.raises((fm.ModelError, foul_guard.TargetFileAccess)):
        REAL_CHECK_STAGE2_BINDING(directory.parent / "features_v4")


def test_stage2_binding_refuses_a_directory_without_a_receipt(tmp_path):
    """Freeze-prep dry run (2026-12-12): a missing or unreadable receipt is a ModelError refusal like any other
    unbound directory (a clean checkout holding features_v5 but not the superseded features_v4 raised OSError)."""
    with pytest.raises(fm.ModelError, match="no readable Stage 2 receipt"):
        REAL_CHECK_STAGE2_BINDING(tmp_path / "features_missing")


def test_unverified_feature_table_is_refused(tmp_path):
    frame, targets = synthetic_tables(games=4, possessions=6, playoff_games=1)
    directory = write_tables(tmp_path / "f", frame, targets)
    receipt = json.loads((directory / "receipt.json").read_text())
    (directory / "receipt.json").write_text(json.dumps({**receipt, "features_manifest_sha256": "0" * 64}))
    with pytest.raises(fm.ModelError, match="receipt sha256"):
        fm.load_frame(directory, ("2020-21",))
    other = write_tables(tmp_path / "g", frame, targets)
    manifest = other / "locked" / foul_features.FEATURE_TABLE / "manifest.json"
    data = json.loads(manifest.read_text())
    data["files"]["2020-21.pkl"]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(data))
    receipt = json.loads((other / "receipt.json").read_text())
    receipt["features_manifest_sha256"] = foul_lock.locked_manifest_sha256(other, foul_features.FEATURE_TABLE)
    (other / "receipt.json").write_text(json.dumps(receipt))
    with pytest.raises(foul_lock.TargetsError, match="does not match the manifest"):
        fm.load_frame(other, ("2020-21",))


def test_protected_seasons_are_refused_without_git(tables, monkeypatch):
    monkeypatch.setattr(foul_lock, "_git", lambda *a, **k: None)  # no network: the lock stays in force
    with pytest.raises(foul_lock.OutcomeLocked):
        fm.load_data(tables, None, fm.Part("x", ("2022-23",)))


def test_splits_are_objects_with_declared_seasons():
    real, dev = fm.SPLITS["real"], fm.SPLITS["dev"]
    assert real.part("tune_train").seasons == foul_spec.TUNING_TRAIN_SEASONS
    assert real.part("tune_eval").seasons == (foul_spec.TUNING_EVAL_SEASON,)
    assert real.part("train").seasons == foul_spec.TRAINING_SEASONS
    assert real.part("tests").seasons == foul_spec.TEST_SEASONS
    assert dev.part("tune_train").seasons == ("2020-21",) and dev.part("tune_eval").seasons == ("2021-22",)
    assert real.game_types == ("regular_season", "playoffs")
    with pytest.raises(fm.ModelError):
        fm.Split("bad", ("2021-22",), ("2020-21",), ("2021-22",), ("2022-23",))
    with pytest.raises(fm.ModelError):
        fm.Split("bad", ("2020-21",), ("2021-22",), ("2020-21", "2024-25"), ("2024-25",))


# --- early stopping, folds, subsets -------------------------------------------------------------

def test_early_stopping_holdout_is_holdout_size_games_of_stream_11():
    games = np.repeat([f"g{i:03d}" for i in range(54)], 7)
    mask = fm.holdout_mask(games)
    held = set(games[mask])
    assert held.isdisjoint(set(games[~mask]))
    assert len(held) == foul_spec.holdout_size(54) == 5 != math.ceil(0.1 * 54)  # floor(0.1 n + 0.5)
    order = np.random.default_rng(foul_spec.stream("early_stopping_holdout")).permutation(54)
    assert held == {f"g{i:03d}" for i in order[:5]}  # games sorted by id, default_rng([SEED, 11])
    assert np.array_equal(mask, fm.holdout_mask(games[::-1])[::-1])
    with pytest.raises(fm.ModelError):
        fm.holdout_mask(np.array(["g1", "g1"]))


def test_early_stop_uses_the_game_holdout(dev, monkeypatch):
    data = dev["tune_train"]
    calls = []
    original = fm.holdout_mask

    def spy(games):
        calls.append(np.asarray(games).copy())
        return original(games)

    monkeypatch.setattr(fm, "holdout_mask", spy)
    x = data.matrix()[:, fm.column_indices(fm.design_features("tree", fm.MAIN_FEATURES))]
    result = fm.early_stop("hgb", SMOKE_HGB["params"], fm.design_features("tree", fm.MAIN_FEATURES), x, data.y(),
                           data.games)
    assert len(calls) == 1 and np.array_equal(calls[0], data.games)
    assert 1 <= result["best_iter"] <= result["stopped_at"] <= fm.MAX_ITER_TREES
    assert result["stopped_at"] == min(result["best_iter"] + fm.EARLY_STOP_PATIENCE, fm.MAX_ITER_TREES)
    assert result["holdout_games"] == foul_spec.holdout_size(data.frame["game_id"].nunique())
    # Stage 4 review P1: the record is stored in models, sidecars and iterations.json, so it holds no wall time.
    assert not any("second" in key or "time" in key for key in result)


def test_best_iteration_is_first_minimum():
    assert fm.best_iteration([0.5, 0.4, 0.3, 0.3, 0.35]) == 3
    assert fm.hgb_holdout_losses([-0.6, -0.5, -0.4]).tolist() == [0.5, 0.4]
    with pytest.raises(fm.ModelError):
        fm.best_iteration([])


def test_oof_folds_are_rank_mod_5_of_stream_12_and_subsets_nest():
    games = np.repeat([f"g{i:03d}" for i in range(40)], 5)
    folds = fm.game_folds(games)
    assert all(len(set(folds[games == g])) == 1 for g in set(games))
    perm = np.random.default_rng(foul_spec.stream("oof_folds")).permutation(40)
    for rank, game in enumerate(perm):
        assert (folds[games == f"g{game:03d}"] == rank % 5).all()
    for seed in fm.LC_SEEDS:
        order = np.random.default_rng(foul_spec.stream("learning_curve_subsets", seed)).permutation(40)
        previous = set()
        for fraction in fm.LC_FRACTIONS:
            chosen = set(games[fm.learning_curve_rows(games, fraction, seed)])
            assert len(chosen) == max(2, math.floor(fraction * 40 + 0.5))
            assert chosen == {f"g{i:03d}" for i in order[:len(chosen)]}  # [SEED, 6000, s]
            assert previous <= chosen  # nested in f
            previous = chosen
    with pytest.raises(fm.ModelError):
        fm.learning_curve_rows(games, 0.3, 0)


# --- trees -----------------------------------------------------------------------------------------

def _refit_twice(family, data, evaluate):
    config = selection(main={**(SMOKE_HGB if family == "hgb" else SMOKE_LGBM)})
    first = fm.fit_variant("main", data, config)
    second = fm.fit_variant("main", data, config)
    return first, fm.predict_variant("main", first, evaluate.frame), fm.predict_variant("main", second, evaluate.frame)


def test_hgb_refit_is_deterministic_fixed_iterations_and_prev_end_indicators(dev):
    model, p1, p2 = _refit_twice("hgb", dev["tune_train"], dev["tune_eval"])
    assert np.array_equal(p1, p2)
    est = model.estimator
    assert est.n_iter_ == model.n_iter == SMOKE_HGB["best_iter"] and est.early_stopping is False
    assert est.is_categorical_ is None and est.tol == 0.0  # no native categorical splits (foul_spec)
    design = fm.design_features("tree", fm.MAIN_FEATURES)
    assert est.n_features_in_ == len(design) == len(fm.MAIN_FEATURES) - 1 + len(foul_state.PREV_END)
    i = design.index("prev_end=made_fg")
    assert design[i:i + len(foul_state.PREV_END)] == fm.PREV_END_INDICATORS
    assert design[:i] == tuple(fm.MAIN_FEATURES[:fm.MAIN_FEATURES.index("prev_end")])
    assert not {"offense_team_id", "defense_team_id"} & set(model.features)


@needs_lgbm
def test_lgbm_refit_is_deterministic_fixed_iterations_and_prev_end_indicators(dev):
    model, p1, p2 = _refit_twice("lightgbm", dev["tune_train"], dev["tune_eval"])
    assert np.array_equal(p1, p2)
    booster = model.estimator
    assert booster.current_iteration() == model.n_iter == SMOKE_LGBM["best_iter"]
    dump = booster.dump_model()
    assert dump["feature_names"] == list(fm.design_features("tree", fm.MAIN_FEATURES))
    assert not any(info.get("values") for info in dump["feature_infos"].values())  # no categorical feature
    assert booster.params["num_threads"] == 8 and booster.params["deterministic"] is True


@needs_lgbm
def test_lgbm_early_stopping_records_losses_and_takes_the_first_minimum(dev):
    data = dev["tune_train"]
    hold = fm.holdout_mask(data.games)
    design = fm.design_features("tree", fm.MAIN_FEATURES)
    x = data.matrix()[:, fm.column_indices(design)]
    booster, best, losses = fm._tree_fit("lightgbm", SMOKE_LGBM["params"], design, x[~hold], data.y()[~hold],
                                         x_val=x[hold], y_val=data.y()[hold])
    # lgb.train keeps the trees up to the best iteration; the recorded losses cover every round it trained
    replayed = [fm.mean_log_loss(data.y()[hold], booster.predict(x[hold], num_iteration=i))
                for i in range(1, booster.current_iteration() + 1)]
    assert np.allclose(losses[:len(replayed)], replayed, atol=1e-9)
    assert best == fm.best_iteration(losses) == booster.current_iteration()
    assert len(losses) == min(best + fm.EARLY_STOP_PATIENCE, fm.MAX_ITER_TREES)


def test_unknown_prev_end_category_fails_closed(dev):
    frame = dev["tune_eval"].frame.copy()
    frame.loc[0, "prev_end"] = "teleport"
    with pytest.raises(fm.ModelError, match="prev_end"):
        fm.pool_matrix(frame)


def test_lc_variant_reselects_iterations_within_its_subset(dev):
    data = dev["tune_train"]
    model = fm.fit_variant("lc:0.5:0", data, selection())
    rows = fm.learning_curve_rows(data.games, 0.5, 0)
    assert model.train["rows"] == len(rows) and model.iterations["protocol"] == "within_subset"
    assert model.n_iter == model.iterations["early_stop"]["best_iter"] and model.calibration is None
    sub = data.take(rows, "sub")
    design = fm.design_features("tree", fm.MAIN_FEATURES)
    x = sub.matrix()[:, fm.column_indices(design)]
    selected = fm.early_stop("hgb", SMOKE_HGB["params"], design, x, sub.y(), sub.games)  # [SEED, 11] over the subset
    assert selected["best_iter"] == model.n_iter
    assert model.iterations["early_stop"]["holdout_games"] == foul_spec.holdout_size(len(set(sub.games)))
    # the subset model is refit on the whole subset (holdout included) for n* iterations
    assert model.estimator.n_iter_ == model.n_iter and model.train["rows"] == len(sub.frame)


def test_variant_iteration_count_reselected_on_tuning_fold_and_raw(dev):
    data = dev["tune_train"]
    with pytest.raises(fm.ModelError, match="tune_train"):
        fm.fit_variant("drop:referee_crew", data, selection())
    model = fm.fit_variant("drop:referee_crew", data, selection(platt={"a": 0.1, "b": 1.3}), tune_train=data)
    assert model.iterations["source"] == "early stop on tune_train"
    assert model.n_iter == model.iterations["early_stop"]["best_iter"]
    assert model.calibration is None  # only the final main model carries the Platt map
    assert not set(fm.CREW) & set(model.features)
    assert fm.resolve("main", selection())["n_iter"] == SMOKE_HGB["best_iter"]
    assert fm.resolve("main", selection(platt={"a": 0.1, "b": 1.3}))["calibration"] == {"a": 0.1, "b": 1.3}
    assert fm.resolve("y_shooting", selection())["n_iter"] is None


# --- logistic, tuning, calibration, threshold -------------------------------------------------

def test_logistic_all_features_includes_team_identity_one_hot(dev):
    model = fm.fit_variant("logistic_all", dev["tune_train"], selection())
    encoder = model.estimator.named_steps["transform"].named_transformers_["categorical"]
    assert len(encoder.categories_) == 3 and len(encoder.categories_[0]) == len(foul_state.PREV_END)
    assert model.estimator.named_steps["model"].C == 0.1 and model.estimator.named_steps["model"].max_iter == 5000
    p = fm.predict_variant("logistic_all", model, dev["tune_eval"].frame)
    assert ((p > 0) & (p < 1)).all()


def test_select_configs_tie_goes_to_hgb_then_grid_order():
    log = [{"family": "lightgbm", "grid_index": 0, "tune_logloss": 0.40},
           {"family": "hgb", "grid_index": 3, "tune_logloss": 0.40},
           {"family": "hgb", "grid_index": 1, "tune_logloss": 0.40},
           {"family": "logistic", "grid_index": 2, "tune_logloss": 0.41},
           {"family": "logistic", "grid_index": 0, "tune_logloss": 0.41},
           {"family": "logistic", "grid_index": 1, "withheld": "nonconvergence"},
           {"family": "reference", "grid_index": 0, "tune_logloss": 0.30}]
    chosen = fm.select_configs(log)
    assert (chosen["main"]["family"], chosen["main"]["grid_index"]) == ("hgb", 1)
    assert chosen["lightgbm_best"]["grid_index"] == 0 and chosen["logistic_best"]["grid_index"] == 0
    log[0]["tune_logloss"] = 0.39
    assert fm.select_configs(log)["main"]["family"] == "lightgbm"


def test_tune_scores_the_refit_on_all_tuning_rows(dev):
    grids = {"hgb": {"learning_rate": [0.1], "max_leaf_nodes": [7, 15], "min_samples_leaf": [20],
                     "l2_regularization": [0.0]}}
    result = fm.tune(dev["tune_train"], dev["tune_eval"], grids, c_grid=(0.1, 1.0), development=True)
    log = result["log"]
    assert [e["config_id"] for e in log] == ["reference", "hgb-000", "hgb-001", "logistic-000", "logistic-001"]
    for entry in log[1:3]:
        assert {"params", "best_iter", "holdout_logloss", "tune_logloss", "mcfadden", "auc", "pr_auc"} <= set(entry)
    trees = [e for e in log if e["family"] == "hgb"]
    best = min(trees, key=lambda e: (e["tune_logloss"], e["grid_index"]))
    sel = result["selection"]
    assert sel["main"]["config_id"] == best["config_id"] and sel["lightgbm_best"] is None
    y = dev["tune_eval"].y()
    raw = result["predictions"]["main@raw"].to_numpy()
    assert np.isclose(fm.mean_log_loss(y, raw), best["tune_logloss"])
    # Tuning score: a refit on ALL tuning-fold training rows (holdout included) for exactly n* iterations.
    data = dev["tune_train"]
    design = fm.design_features("tree", fm.MAIN_FEATURES)
    x = data.matrix()[:, fm.column_indices(design)]
    refit, _, _ = fm._tree_fit("hgb", best["params"], design, x, data.y(), n_iter=best["best_iter"])
    x_eval = dev["tune_eval"].matrix()[:, fm.column_indices(design)]
    assert np.array_equal(fm._predict("tree", "hgb", refit, best["best_iter"], design, x_eval), raw)
    main = result["models"]["main"]
    assert main.n_iter == best["best_iter"] and main.train["fit_rows"] == len(data.frame)
    assert main.calibration == sel["calibration"]["map"]
    cal = sel["calibration"]
    assert {"a", "c", "b", "platt", "map", "plan_stage5"} <= set(cal) and cal["c"] is None and cal["note"]
    assert {"logistic:C=0.1", "logistic:C=1"} <= set(result["predictions"].columns)
    assert len(sel["logistic_grid"]) == 2 and result["previews"]["pr_curves"]["main_tuning_refit_raw"]["points"]


def test_calibration_decision_uses_calibration_fit_with_the_era_term():
    rng = np.random.default_rng(3)
    z = rng.normal(size=20000)
    era = (rng.random(20000) < 0.45).astype(float)
    y = (rng.random(20000) < 1 / (1 + np.exp(-(z + 0.3 * era)))).astype(int)
    good = fm.calibration_decision(y, 1 / (1 + np.exp(-z)), era)
    a, c, b = foul_spec.calibration_fit(y, 1 / (1 + np.exp(-z)), era)
    assert (good["a"], good["c"], good["b"]) == (a, c, b) and good["platt"] is False and good["map"] is None
    assert good["plan_stage5"]["slope"] == pytest.approx(plan_stage5.calibration_slope(y, fm.clip(1 / (1 + np.exp(-z))))[1])
    overconfident = 1 / (1 + np.exp(-2 * z))
    bad = fm.calibration_decision(y, overconfident, era)
    assert bad["platt"] is True and bad["b"] < 0.9 and bad["map"] == {"a": bad["a"], "b": bad["b"]}
    fixed = fm.apply_calibration(overconfident, bad["map"])
    assert np.array_equal(fixed, foul_spec.platt_map(overconfident, bad["a"], bad["b"]))
    assert 0.9 <= fm.calibration_decision(y, fixed, era)["b"] <= 1.1
    assert np.array_equal(fm.apply_calibration(overconfident, None), fm.clip(overconfident))
    with pytest.raises(fm.ModelError, match="constant"):  # the real split needs both era values
        fm.calibration_decision(y, overconfident, np.zeros(20000))


def test_max_f1_threshold_breaks_ties_to_smallest():
    y = np.array([0, 1, 1, 0, 1])
    p = np.array([0.1, 0.4, 0.4, 0.2, 0.9])
    out = fm.max_f1_threshold(y, p)
    assert out["threshold"] == 0.4 and out["f1"] == 1.0
    assert fm.max_f1_threshold([0, 1, 0, 1], [0.2, 0.2, 0.8, 0.8])["threshold"] == 0.2


def test_threshold_uses_the_platt_mapped_oof_predictions():
    rng = np.random.default_rng(5)
    p = rng.uniform(0.01, 0.6, 4000)
    y = (rng.random(4000) < p).astype(int)
    platt = {"a": -0.3, "b": 1.4}
    out = fm.oof_threshold(y, p, platt)
    mapped = foul_spec.platt_map(p, -0.3, 1.4)
    assert out["threshold"] == fm.max_f1_threshold(y, mapped)["threshold"]
    assert fm.oof_threshold(y, p, None)["threshold"] == fm.max_f1_threshold(y, p)["threshold"]


# --- registry -------------------------------------------------------------------------------------

def test_registry_is_complete_against_the_spec():
    assert fm.MAIN_GROUPS == foul_spec.MAIN_GROUPS
    expected = {"reference", "main", "logistic_all", "hgb_best", "lightgbm_best", "y_shooting", "y_nonshooting",
                "crew_pbp", "history_added", "main_no_lineup", "main_no_gameflow", "addone:context",
                *foul_spec.FINAL_NETWORKS}
    expected |= {f"drop:{g}" for g in foul_spec.MAIN_GROUPS}
    expected |= {f"addone:{g}" for g in foul_spec.MAIN_GROUPS if g not in foul_spec.CONTEXT_GROUPS}
    expected |= {f"lc:{f}:{s}" for f in foul_spec.LC_FRACTIONS for s in range(foul_spec.LC_SEEDS)}
    assert set(fm.VARIANTS) == expected and len(fm.VARIANTS) == 55
    assert set(fm.OOF_VARIANTS) == {"reference", "main", "main_no_lineup", "drop:referee_crew", "main_no_gameflow"}
    assert {n for n, v in fm.VARIANTS.items() if v.calibrated} == {"main"}  # every other model is compared raw
    assert {n for n, v in fm.VARIANTS.items() if v.preview} == {f"drop:{g}" for g in foul_spec.MAIN_GROUPS}
    assert {n for n, v in fm.VARIANTS.items() if v.owner == "foul_seqmodel"} == set(foul_spec.FINAL_NETWORKS)
    reselect = {n for n, v in fm.VARIANTS.items() if v.iterations == "reselect"}
    assert reselect == {n for n in expected if n.startswith(("drop:", "addone:"))} | {
        "y_shooting", "y_nonshooting", "crew_pbp", "history_added", "main_no_lineup", "main_no_gameflow"}
    covered = {a for v in fm.VARIANTS.values() for a in v.analyses}
    assert {"primary", "A", "B", "F", "H", "I", "J", "L", "M"} <= covered


def test_variant_feature_sets():
    main = set(fm.MAIN_FEATURES)
    groups = foul_features.FEATURE_GROUPS
    context = set(groups["game_clock_score"]) | set(groups["team_fouls_bonus"])
    for name, v in fm.VARIANTS.items():
        foul_guard.assert_no_forbidden_predictors(v.features, allow_pbp_sensitivity=name == "crew_pbp")
        assert len(set(v.features)) == len(v.features)
        identity = set(v.features) & set(groups["team_identity"])
        assert not identity or name in ("reference", "logistic_all")
        assert not set(v.features) & set(groups["history_lags"]) or name == "history_added"
        assert not set(v.features) & set(groups["crew_pbp_sensitivity"]) or name == "crew_pbp"
        if name.startswith("drop:"):
            assert set(v.features) == main - set(groups[name[5:]])
        if name.startswith("addone:"):
            extra = set() if name == "addone:context" else set(groups[name[7:]])
            assert set(v.features) == context | extra
    assert set(fm.VARIANTS["crew_pbp"].features) == (main - set(groups["referee_crew"])) | set(
        groups["crew_pbp_sensitivity"])
    assert set(fm.VARIANTS["history_added"].features) == main | set(groups["history_lags"])
    assert "recent_foul" in fm.VARIANTS["history_added"].features and "recent_foul" not in groups["game_flow"]
    assert set(fm.VARIANTS["main_no_lineup"].features) == main - set(groups["lineup_player_rates"]) - set(
        groups["lineup_profiles"])
    assert set(fm.VARIANTS["main_no_gameflow"].features) == main - set(groups["game_flow"])
    assert fm.VARIANTS["main"].features == foul_features.MAIN_TREE_FEATURES
    assert fm.VARIANTS["reference"].features == foul_features.STAGE5_CONTEXT
    assert set(fm.VARIANTS["logistic_all"].features) == main | set(groups["team_identity"])
    with pytest.raises(foul_guard.ForbiddenPredictor):
        fm.column_indices(["clock", "crew_pbp"])
    with pytest.raises(foul_guard.ForbiddenPredictor):  # pbp-crew columns only as the declared crew_pbp set
        fm.column_indices([*fm.MAIN_FEATURES, foul_features.FEATURE_GROUPS["crew_pbp_sensitivity"][0]])
    assert len(fm.column_indices(fm.VARIANTS["crew_pbp"].features)) == len(fm.VARIANTS["crew_pbp"].features)


def test_sequence_variants_are_delegated(dev, monkeypatch):
    with pytest.raises(fm.ModelError, match="foul_seqmodel"):
        fm.resolve("seq_only_gru", selection())
    calls = []

    class Fake:
        @staticmethod
        def fit(name, frame, y, **kwargs):
            calls.append(("fit", name, len(frame), int(y.sum()), sorted(kwargs)))
            return "model"

        @staticmethod
        def predict(model, frame, store):
            calls.append(("predict", model, store))
            return np.full(len(frame), 0.2)

    monkeypatch.setattr(fm, "_seqmodel", lambda: Fake)
    data = dev["tune_train"]
    assert fm.fit_variant("nn_fused_gru", data, selection(), store="S", device="cpu") == "model"
    assert np.all(fm.predict_variant("nn_fused_gru", "model", data.frame, store="S") == 0.2)
    assert calls == [("fit", "nn_fused_gru", len(data.frame), int(data.y().sum()), ["device", "store"]),
                     ("predict", "model", "S")]
    with pytest.raises(fm.ModelError, match="unexpected"):
        fm.fit_variant("main", data, selection(), store="S")


# --- persistence and OOF -----------------------------------------------------------------------------

def test_save_load_roundtrip_and_tamper(dev, tmp_path):
    model = fm.fit_variant("main", dev["tune_train"], selection(platt={"a": 0.05, "b": 1.2}))
    record = fm.save_model(model, tmp_path)
    sidecar = json.loads((tmp_path / record["sidecar"]).read_text())
    assert sidecar["pickle_sha256"] == hashlib.sha256((tmp_path / record["file"]).read_bytes()).hexdigest()
    assert sidecar["n_iter"] == model.n_iter and sidecar["features"] == list(model.features)
    assert sidecar["calibration"] == {"a": 0.05, "b": 1.2} and sidecar["threads"]["threadpool_limits"] == 8
    assert sidecar["train"]["seasons"] == ["2020-21"] and len(sidecar["train"]["rows_digest"]) == 64
    assert {"numpy", "scikit-learn", "python"} <= set(sidecar["library_versions"])
    loaded = fm.load_model(tmp_path / record["file"])
    frame = dev["tune_eval"].frame
    assert np.array_equal(fm.predict_variant("main", loaded, frame), fm.predict_variant("main", model, frame))
    raw = fm.predict_variant("main", model, frame, raw=True)
    assert np.array_equal(fm.predict_variant("main", model, frame), foul_spec.platt_map(raw, 0.05, 1.2))
    with pytest.raises(FileExistsError):
        fm.save_model(model, tmp_path)
    data = bytearray((tmp_path / record["file"]).read_bytes())
    data[-5] ^= 1
    (tmp_path / record["file"]).write_bytes(bytes(data))
    with pytest.raises(fm.ModelError, match="sha256"):
        fm.load_model(tmp_path / record["file"])


def test_canonical_pickle_ignores_string_identity():
    """Stage 4 review P1: equal strings give the same bytes whether or not they are the same object (the C pickler
    writes a shared object once and a non-shared equal one twice)."""
    key = "".join(["random_", "state"])            # a fresh, non-interned str equal to "random_state"
    shared = [{"random_state": 1}, {"random_state": 2}]
    split = [{"random_state": 1}, {key: 2}]
    assert pickle.dumps(shared, protocol=5) != pickle.dumps(split, protocol=5)
    assert fm.canonical_pickle(shared) == fm.canonical_pickle(split)
    assert pickle.loads(fm.canonical_pickle(split)) == split
    frame = pd.DataFrame({"game_id": ["0022300001", "0022300001", "0022300002"], "p": [0.1, 0.2, 0.3]})
    again = pickle.loads(pickle.dumps(frame, protocol=5))
    assert fm.canonical_pickle(frame) == fm.canonical_pickle(again)
    assert pd.read_pickle(io.BytesIO(fm.canonical_pickle(frame))).equals(frame)
    data = fm.canonical_pickle(frame)
    assert fm.canonical_pickle(pickle.loads(data)) == data       # a fixed point


def test_write_frame_drops_the_lock_record_but_keeps_the_frame(tmp_path):
    frame = pd.DataFrame({"game_id": ["0022300001"], "p": [0.2]})
    frame.attrs = {"foul_lock": {"loaded_at_utc": "2026-12-12T00:00:00Z", "repo_head": "abc"}, "note": "n",
                   "foul_model_source": {"features_dir": "f"}}
    digest = fm._write_frame(tmp_path / "f.pkl", frame)
    assert set(frame.attrs) == {"foul_lock", "note", "foul_model_source"}      # unchanged in memory
    back = pd.read_pickle(tmp_path / "f.pkl")
    assert back.attrs == {"note": "n", "foul_model_source": {"features_dir": "f"}} and back.equals(frame)
    other = frame.copy()
    other.attrs = {**frame.attrs, "foul_lock": {"loaded_at_utc": "2026-12-12T01:00:00Z", "repo_head": "def"}}
    assert fm._write_frame(tmp_path / "g.pkl", other) == digest


def test_saved_models_are_byte_identical_across_refits(dev, tmp_path):
    """Stage 4 review P1: a refit of the same variant gives the same pickle and sidecar bytes (no wall-clock value in
    the model, its iterations record or the sidecar), including a reselect variant whose n* comes from early
    stopping."""
    first = fm.fit_variant("drop:referee_crew", dev["tune_train"], selection(), tune_train=dev["tune_train"])
    second = fm.fit_variant("drop:referee_crew", dev["tune_train"], selection(), tune_train=dev["tune_train"])
    assert "early_stop" in first.iterations
    a, b = fm.save_model(first, tmp_path / "a"), fm.save_model(pickle.loads(pickle.dumps(second)), tmp_path / "b")
    assert a["sha256"] == b["sha256"] and a["sidecar_sha256"] == b["sidecar_sha256"]
    assert (tmp_path / "a" / a["file"]).read_bytes() == fm.canonical_pickle(fm.load_model(tmp_path / "b" / b["file"]))


def test_sidecar_does_not_depend_on_process_state(dev, monkeypatch):
    """Stage 4 audit P1: an HGB sidecar written before any LightGBM import, or under other runtime thread limits,
    equals one written after (library versions from distribution metadata; no threadpool_info runtime state)."""
    model = fm.fit_variant("hgb_best", dev["tune_train"], selection())
    before = json.dumps(model.sidecar(), sort_keys=True)
    with threadpool_limits(limits=1):
        assert json.dumps(model.sidecar(), sort_keys=True) == before
    monkeypatch.delitem(sys.modules, "lightgbm", raising=False)
    assert json.dumps(model.sidecar(), sort_keys=True) == before
    sidecar = model.sidecar()
    assert sidecar["threads"]["threadpool_limits"] == 8 and sidecar["threads"]["lightgbm_num_threads"] == 8
    if HAVE_LGBM:
        assert sidecar["library_versions"]["lightgbm"]


def test_fit_all_oof_threshold_previews_and_tuning_curve(dev):
    data = dev["tune_train"]
    names = ["main", "drop:referee_crew", "reference"]
    platt = {"a": 0.02, "b": 1.15}
    out = fm.fit_all(selection(platt=platt), data, data, dev["tune_eval"], names=names)
    oof = out["oof"]
    assert {"main", "main@calibrated", "drop:referee_crew", "reference"} <= set(oof.columns)
    assert oof[["main", "drop:referee_crew", "reference"]].notna().all().all()
    assert np.array_equal(oof["oof_fold"].to_numpy(), fm.game_folds(data.games))
    fold0 = oof["oof_fold"].to_numpy() == 0
    held = data.take(np.flatnonzero(fold0), "fold0")
    fitted = fm.fit_variant("main", data.take(np.flatnonzero(~fold0), "rest"), selection())
    assert np.array_equal(fm.predict_variant("main", fitted, held.frame, raw=True), oof["main"].to_numpy()[fold0])
    assert np.array_equal(oof["main@calibrated"].to_numpy(), foul_spec.platt_map(oof["main"].to_numpy(), 0.02, 1.15))
    want = fm.max_f1_threshold(data.y(), oof["main@calibrated"].to_numpy())
    assert out["threshold"]["threshold"] == want["threshold"] and "selection" in out["threshold"]["note"]
    assert out["iterations"]["drop:referee_crew"]["source"] == "early stop on tune_train"
    assert out["iterations"]["main"]["source"] == "tuning selection"
    assert out["models"]["drop:referee_crew"].calibration is None and out["models"]["main"].calibration == platt
    # A's Stage 4 preview: the drop-group variant refit on all tuning-fold rows for its own n*, scored raw
    assert "drop:referee_crew" in out["tuning_predictions"].columns
    curve = out["tuning_curve"]  # tuning-fold learning curve: 18 points scored on the tuning season
    assert len(curve["points"]) == len(fm.LC_FRACTIONS) * len(fm.LC_SEEDS)
    assert curve["evaluate_seasons"] == ["2021-22"] and curve["base_rate"] == pytest.approx(data.y().mean())
    point = next(p for p in curve["points"] if p["fraction"] == 0.5 and p["seed"] == 0)
    assert point["n"] == len(fm.learning_curve_rows(data.games, 0.5, 0))
    assert all("skill" in p or "withheld" in p for p in curve["points"])


# --- LightGBM runtime and CLI ----------------------------------------------------------------------

def test_ensure_lightgbm_runtime_reexecs_with_sklearn_openmp(monkeypatch):
    calls = []

    def missing():
        raise OSError("dlopen(lib_lightgbm.dylib): Library not loaded: @rpath/libomp.dylib")

    monkeypatch.setattr(fm, "_import_lightgbm", missing)
    monkeypatch.setattr(fm.sys, "platform", "darwin")
    monkeypatch.delenv(fm.DYLD_VARIABLE, raising=False)
    monkeypatch.setattr(fm.os, "execve", lambda exe, args, env: calls.append((exe, args, env)))
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    fm.ensure_lightgbm_runtime(["tune", "--split", "dev"])
    exe, args, env = calls[0]
    assert exe == sys.executable and args[1:] == ["-m", "whistle_research.foul_model", "tune", "--split", "dev"]
    assert env[fm.DYLD_VARIABLE].endswith(os.path.join("sklearn", ".dylibs"))
    monkeypatch.setenv(fm.DYLD_VARIABLE, "/already/set")
    with pytest.raises(OSError):
        fm.ensure_lightgbm_runtime([])

    def absent():
        raise ModuleNotFoundError("No module named 'lightgbm'", name="lightgbm")

    monkeypatch.setattr(fm, "_import_lightgbm", absent)
    assert fm.ensure_lightgbm_runtime([]) is False


def test_smoke_grid_refused_for_real_split():
    with pytest.raises(fm.ModelError):
        fm._grids("smoke", None, fm.SPLITS["real"])
    with pytest.raises(fm.ModelError):
        fm._grids("declared", ["hgb"], fm.SPLITS["real"])


def _cli(*args, ok=True):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(SRC), os.environ.get("PYTHONPATH", "")])}
    if sys.platform == "darwin" and not env.get(fm.DYLD_VARIABLE):
        import sklearn  # LightGBM's OpenMP runtime: set up front so main() never re-executes without the prelude
        env[fm.DYLD_VARIABLE] = str(Path(sklearn.__file__).parent / ".dylibs")
    code = cli_prelude() + f"import sys\nsys.exit(foul_model.main({[str(a) for a in args]!r}))\n"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=600)
    if not ok:
        return done
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_cli_tune_fit_all_previews_predict_on_dev_split(tables, tmp_path):
    families = ["hgb", *(["lightgbm"] if HAVE_LGBM else [])]
    out = _cli("tune", "--split", "dev", "--features", tables, "--output", tmp_path / "tune", "--grid", "smoke",
               "--families", *families, "--workers", "2")
    assert out["ok"] and out["configs"] == len(families) + 1  # + the smoke logistic C
    assert not (tmp_path / "tune" / "_work").exists()
    selection_doc = json.loads((tmp_path / "tune" / "selection.json").read_text())
    assert selection_doc["split"] == "dev" and selection_doc["main"]["family"] in families
    names = ["reference", "main", "drop:referee_crew", "logistic_all", "lc:0.5:0", "seq_only_gru"]
    out = _cli("fit-all", "--split", "dev", "--features", tables, "--tuning", tmp_path / "tune", "--output",
               tmp_path / "fit", "--workers", "2", "--variants", *names)
    assert out["models"] == 5 and out["external"] == ["seq_only_gru"]
    manifest = json.loads((tmp_path / "fit" / "manifest.json").read_text())
    for entry in manifest["models"].values():
        data = (tmp_path / "fit" / "models" / entry["file"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["sha256"]
    assert (tmp_path / "fit" / "threshold.json").is_file() and (tmp_path / "fit" / "oof_predictions.pkl").is_file()
    # Stage 4 audit P1: no load time or HEAD commit in the written frames (their access record is in the receipt).
    for name in ("oof_predictions.pkl", "tuning_predictions.pkl"):
        attrs = pd.read_pickle(tmp_path / "fit" / name).attrs
        assert set(attrs) <= set(fm.SAVED_FRAME_ATTRS) and "loaded_at_utc" not in json.dumps(attrs, default=str)
    iterations = (tmp_path / "fit" / "iterations.json").read_text()
    assert "seconds" not in iterations and "seconds" not in (tmp_path / "fit" / "tuning_curve.json").read_text()
    out = _cli("previews", "--split", "dev", "--features", tables, "--tuning", tmp_path / "tune", "--fit-all",
               tmp_path / "fit", "--output", tmp_path / "previews")
    previews = json.loads((tmp_path / "previews" / "stage4_previews.json").read_text())
    assert {"selection_table", "calibration_decision", "family_comparison", "C_permutation", "M_learning_curve",
            "pr_curves"} <= set(previews) and "not held-out evidence" in previews["label"]
    assert previews["bootstrap"]["season_index"] == [0, 9000]
    out = _cli("predict", "--split", "dev", "--features", tables, "--models", tmp_path / "fit", "--output",
               tmp_path / "pred")
    predictions = pd.read_pickle(tmp_path / "pred" / "predictions.pkl")
    assert set(predictions["season"]) == {"2021-22"} and out["variants"] == 5
    assert predictions[["reference", "main", "lc:0.5:0"]].apply(lambda s: s.between(0, 1).all()).all()
    model = fm.load_model(tmp_path / "fit" / "models" / "main.pkl")
    frame = fm.load_frame(tables, ("2021-22",))
    assert np.array_equal(fm.predict_variant("main", model, frame), predictions["main"].to_numpy())
    receipt = json.loads((tmp_path / "fit" / "receipt.json").read_text())
    assert receipt["ok"] and receipt["specification_sha256"] == fm.specification_sha256()
    assert receipt["threads"]["threadpool_limits"] == 8
    assert all(r["seasons"] in (["2020-21"], ["2021-22"]) for r in receipt["lock_access"])
    # models are never scored on seasons they were trained on
    done = _cli("predict", "--split", "dev", "--features", tables, "--models", tmp_path / "fit", "--output",
                tmp_path / "pred_in_sample", "--part", "train", ok=False)
    assert done.returncode != 0 and "in-sample" in done.stderr and not (tmp_path / "pred_in_sample").exists()


# --- Stage 4 review fixes (2026-12-12) --------------------------------------------------------------------------

@pytest.mark.parametrize("part", ["tests", None])
def test_predict_refuses_test_seasons_before_any_read(part, monkeypatch, tmp_path):
    """L-1: test seasons are scored only by foul_runner under the ledger; predict refuses before any manifest,
    feature or lock access (the default part is no longer the test seasons)."""
    import argparse

    args = fm._parser().parse_args(["predict", "--split", "real", "--features", str(tmp_path / "f"), "--models",
                                    str(tmp_path / "m"), "--output", str(tmp_path / "o"),
                                    *(["--part", part] if part else [])])
    if part is None:
        assert args.part == "tune_eval"  # 2023-24: a training season of the real split
        return
    for name in ("load_frame", "verify_features_dir"):
        monkeypatch.setattr(fm, name, lambda *a, **k: pytest.fail(f"{name} reached"))
    monkeypatch.setattr(foul_lock, "lock_state", lambda: pytest.fail("lock consulted"))
    with pytest.raises(fm.ModelError, match="scored only by foul_runner"):
        fm.cmd_predict(args)
    assert not (tmp_path / "o").exists() and isinstance(args, argparse.Namespace)


def test_load_data_refuses_an_unbound_target_store(tables, tmp_path):
    """L-7: the target store read for fitting must be the one the bound feature receipt names
    (targets_manifest_sha256)."""
    split = fm.SPLITS["dev"]
    assert fm.check_target_store(tables) == Path(tables)
    assert fm.check_target_store(tables, Path(tables) / foul_lock.TARGET_SUBDIR) == Path(tables) / "targets"
    other = tmp_path / "other"
    frame, targets = synthetic_tables(seed=9)
    write_tables(other, frame, targets)  # same keys and seasons, other outcomes
    with pytest.raises(fm.ModelError, match="not the target store bound"):
        fm.load_data(tables, other, split.part("tune_train"))
    receipt = json.loads((Path(tables) / "receipt.json").read_text())
    unbound = tmp_path / "unbound"
    import shutil
    shutil.copytree(tables, unbound)
    (unbound / "receipt.json").write_text(json.dumps({k: v for k, v in receipt.items()
                                                      if k != "targets_manifest_sha256"}))
    fm._SOURCE_CACHE.clear()
    with pytest.raises(fm.ModelError, match="no targets_manifest_sha256"):
        fm.load_data(unbound, None, split.part("tune_train"))


def test_fit_all_withholds_nonconverging_logistic_and_reference_fits(dev, monkeypatch):
    """R6 (spec 6, 10F): a logistic or reference fit that does not converge is recorded as withheld (final and
    out-of-fold), never aborting the fit-all; a tree failure still stops it."""
    data = dev["tune_train"]

    def nonconverging(*args, **kwargs):
        raise fm.ModelError("reference fit withheld: did not converge")
    monkeypatch.setattr(fm, "_fit_reference", nonconverging)
    out = fm.fit_all(selection(), data, data, dev["tune_eval"], names=["main", "reference"], tuning_curve=False)
    assert "reference" not in out["models"] and "did not converge" in out["withheld"]["reference"]
    assert "reference" in out["oof_withheld"] and "reference" not in out["oof"].columns
    assert "main" in out["models"] and out["oof"]["main"].notna().all()
    no_logistic = {k: v for k, v in selection().items() if k != "logistic_best"}
    out = fm.fit_all(no_logistic, data, data, dev["tune_eval"], names=["main", "logistic_all"], tuning_curve=False)
    assert "every C withheld" in out["withheld"]["logistic_all"] and "main" in out["models"]
    monkeypatch.setattr(fm, "_tree_fit", lambda *a, **k: (_ for _ in ()).throw(fm.ModelError("tree failed")))
    with pytest.raises(fm.ModelError, match="tree failed"):
        fm.fit_all(selection(), data, data, dev["tune_eval"], names=["main"], tuning_curve=False)
