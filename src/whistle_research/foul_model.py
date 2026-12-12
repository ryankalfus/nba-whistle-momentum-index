"""Tabular models and the frozen variant registry of the foul-predictor study (`foul-model-v1`).

Stage 4 of ``docs/FOUL_PREDICTOR_PLAN.html``; the rules are the pre-registration ``docs/FOUL_PREDICTOR_SPEC.md``
(``foul-predictor-v1``) sections 5-10, and every constant is imported from ``foul_spec`` (never copied). This
module owns:

* data access: ``load_frame`` (feature rows of declared seasons and game types from the bound Stage 2 feature
  directory ``features_v5``, sorted by (game_id, possession_number); the table is locked per season and read only
  through ``foul_lock.load_locked_frame``) and ``load_data`` (targets only through ``foul_lock.load_targets``,
  aligned 1:1 on the keys). ``verify_features_dir`` refuses a directory whose receipt or locked feature manifest
  differs from the committed Stage 2 alignment report (``stage2_binding``, spec section 3);
* the frozen reference: ``plan_stage5``'s context logistic through its own ``_design`` / ``_fit_one`` /
  ``_pipeline`` (C = 0.1, lbfgs, ``max_iter`` 2000) on ``foul_features.STAGE5_CONTEXT``;
* the two tree families on ``MAIN_TREE_FEATURES`` with ``prev_end`` as one 0/1 indicator column per
  ``foul_state.PREV_END`` category at its position (``design_features``; no native categorical splits),
  ``foul_spec.HGB_FIXED`` / ``foul_spec.LIGHTGBM_FIXED``, ``threadpool_limits(8)`` around every HGB fit and
  predict and LightGBM ``num_threads`` 8. Early stopping on the game holdout ``holdout_mask`` (``holdout_size``
  games of ``default_rng(stream("early_stopping_holdout"))``), losses from ``-validation_score_[1:]`` (HGB) and
  ``record_evaluation`` (LightGBM), n* = 1 + the first minimum;
* ``tune``: the 36 + 72 configurations on the tuning fold. Tuning score = 2023-24 log loss of a refit on ALL
  tuning-fold training rows for exactly n* iterations (the recipe of the final model); selection = the lowest
  score (exact ties -> HGB, then grid order); each family's best kept for analysis F; the all-feature logistic for
  each C (max_iter 5000, nonconvergence withheld); the calibration decision ``foul_spec.calibration_fit`` on
  2023-24 of the chosen tuning refit (Platt iff ``needs_platt(b)``, map ``platt_map(p, a, b)``, c never applied),
  with ``plan_stage5``'s slope and intercept reported next to it;
* ``VARIANTS``: the declarative registry of every frozen model analyses A-O use. Only the final main model carries
  the Platt map; every variant, family and network is compared on raw probabilities. Refit variants re-select
  their iteration count with the tuning-fold early-stopping rule on their own columns and are refit on all
  training seasons;
* out-of-fold predictions on the training seasons (5 folds: rank mod 5 of ``default_rng(stream("oof_folds"))``
  over the sorted game ids; fixed n*; the reference on the same folds) for the classification threshold (max F1 of
  the Platt-mapped main out-of-fold predictions) and the offsets of analyses I, J and L;
* the learning-curve subsets (``learning_curve_rows``: nested subsets of ``stream("learning_curve_subsets", s)``;
  n* re-selected inside each subset; refit on the whole subset): frozen subsets of all training games for the
  test seasons, and the tuning-fold subsets scored on 2023-24 in Stage 4;
* the Stage 4 tuning-fold previews (``stage4_previews``; labelled tuning-fold results, not held-out evidence).

Byte reproducibility (Stage 4 review P1): every fitted model and every fit-all prediction frame is written with
``canonical_pickle`` (a memo keyed by the value of each str and bytes object, so the bytes do not depend on which
equal strings happen to share an object in this process), and no wall-clock value enters a model, its sidecar,
``iterations.json``, ``tuning_curve.json`` or a prediction frame's attrs (``SAVED_FRAME_ATTRS``). Run timings and
lock-access times stay in the run receipt and logs.

Splits are objects (``SPLITS['dev']``, ``SPLITS['real']``); no function hard-codes a season. Outcome lock: targets
are read only through ``foul_lock.load_targets`` and every outcome summary is preceded by
``foul_lock.summarize_guard``; this module never opens a target file. Process pools are created with
``initializer=foul_guard.install`` and every task runs through ``foul_guard.call_guarded``. ``predict`` refuses
to score a part whose seasons a model was trained on.

CLI::

    python -m whistle_research.foul_model tune     --split dev --features DIR --output NEW_DIR
    python -m whistle_research.foul_model fit-all  --split dev --features DIR --tuning DIR --output NEW_DIR
    python -m whistle_research.foul_model previews --split dev --features DIR --tuning DIR --fit-all DIR \\
        [--sequence-tuning DIR ...] --output NEW_DIR
    python -m whistle_research.foul_model predict  --split dev --features DIR --models DIR --output NEW_DIR

LightGBM on macOS needs an OpenMP runtime; see ``ensure_lightgbm_runtime``.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import importlib
import io
import itertools
import json
import math
import os
import pickle
import platform
import shutil
import sys
import time
import warnings
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.exceptions import ConvergenceWarning
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from threadpoolctl import threadpool_info, threadpool_limits

from whistle_research import foul_eval, foul_features, foul_guard, foul_lock, foul_spec, foul_state, plan_stage5

MODEL_VERSION = "foul-model-v1"
KEY = tuple(foul_spec.KEY)
ROW_KEYS = ("game_id", "possession_number", "season", "game_type", "date")
PRIMARY_TARGET = foul_spec.PRIMARY_TARGET
TARGETS = (PRIMARY_TARGET, *foul_spec.SECONDARY_TARGETS)
GAME_TYPES = tuple(foul_spec.GAME_TYPES)
CLIP = foul_spec.CLIP

# --- declared constants: imported from foul_spec (the hash-bound pre-registration), never copied -------------
SEED = foul_spec.SEED
REFERENCE_C = foul_spec.REFERENCE_C
REFERENCE_FEATURES = tuple(foul_features.STAGE5_CONTEXT)
EARLY_STOP_FRACTION = foul_spec.EARLY_STOP_FRACTION
EARLY_STOP_PATIENCE = foul_spec.EARLY_STOP_PATIENCE
MAX_ITER_TREES = foul_spec.MAX_ITER_TREES
THREADS = foul_spec.THREADS
TREE_FAMILIES = ("hgb", "lightgbm")            # foul_spec.grid_configurations order; exact ties -> HGB
HGB_GRID = foul_spec.HGB_GRID
LIGHTGBM_GRID = foul_spec.LIGHTGBM_GRID
DECLARED_GRIDS = OrderedDict([("hgb", HGB_GRID), ("lightgbm", LIGHTGBM_GRID)])
HGB_FIXED = dict(foul_spec.HGB_FIXED)
LIGHTGBM_FIXED = dict(foul_spec.LIGHTGBM_FIXED)
LIGHTGBM_EARLY_STOPPING = dict(foul_spec.LIGHTGBM_EARLY_STOPPING)
LOGISTIC_C_GRID = tuple(foul_spec.LOGISTIC_C_GRID)
LOGISTIC_MAX_ITER = foul_spec.LOGISTIC_MAX_ITER
CALIBRATION_BAND = tuple(foul_spec.CALIBRATION_BAND)
OOF_FOLDS = foul_spec.OOF_FOLDS
LC_FRACTIONS = tuple(foul_spec.LC_FRACTIONS)
LC_SEEDS = tuple(range(foul_spec.LC_SEEDS))
FAMILIES = (*TREE_FAMILIES, "logistic")
# Development-only smoke grids (refused for the real split): one fast point per family.
SMOKE_GRIDS = OrderedDict([
    ("hgb", {"learning_rate": [0.1], "max_leaf_nodes": [15], "min_samples_leaf": [20], "l2_regularization": [0.0]}),
    ("lightgbm", {"num_leaves": [15], "learning_rate": [0.1], "min_child_samples": [20], "lambda_l2": [0.0],
                  "feature_fraction": [1.0]}),
])
SMOKE_LOGISTIC_C = (0.1,)

TUNING_PROTOCOL = ("foul_spec.main_learner(): holdout = holdout_size(n) tuning-fold training games of "
                   "default_rng(stream('early_stopping_holdout')).permutation over the games sorted by game_id (the "
                   "same holdout for every configuration and both families); each configuration is fitted on the "
                   "other games with early stopping on the holdout (patience 50, max 3000); n* = 1 + the first "
                   "minimum of the holdout losses; tuning score = 2023-24 log loss of a refit on ALL tuning-fold "
                   "training rows (holdout included) for exactly n* iterations. Selection: lowest tuning score over "
                   "all 108 configurations; exact ties -> HGB, then grid order. Logistic (analysis F): lowest score "
                   "over the C grid (first value on ties); nonconvergence withholds that fit. Final models: refit on "
                   "all training seasons with the tuning-fold n*, no early stopping.")
THRESHOLD_RULE = ("classification threshold t maximizing F1 of the main model's out-of-fold predictions on the "
                  "training seasons with the Platt map applied if recalibration was chosen (5 folds: rank mod 5 of "
                  "default_rng(stream('oof_folds')).permutation of the sorted game ids; final configuration, fixed "
                  "n*); predict 1 iff p >= t; candidates = the distinct out-of-fold probabilities (the thresholds of "
                  "precision_recall_curve); ties -> smallest t")
OOF_SELECTION_NOTE = ("out-of-fold predictions reuse the configuration and n* chosen on the tuning fold; in the real "
                      "split the 2023-24 rows that chose them lie inside the folds, so training-season out-of-fold "
                      "results (threshold, analyses G, I, J, L on training rows) are labelled out-of-fold with the "
                      "selection reused")
LEARNING_CURVE_RULE = ("foul_spec.secondary_analyses()['M']: for seed s, default_rng(stream('learning_curve_subsets', "
                       "s)).permutation over the fold's training games sorted by game_id; the subset of fraction f is "
                       "the first max(2, floor(f * n + 0.5)) games (nested in f); n* by the early-stopping rule inside "
                       "the subset (holdout_size of its games, stream early_stopping_holdout over its sorted games); "
                       "the subset model is refit on the whole subset for n* iterations, raw probabilities. Tuning-fold "
                       "subsets are scored on 2023-24 in Stage 4; subsets of all training games are frozen and scored "
                       "on the test seasons")
PR_CURVE_POINTS = 101                          # Stage 4 preview: PR curve summarized at 101 quantile thresholds

# --- feature sets ------------------------------------------------------------------------------
MAIN_GROUPS = tuple(foul_spec.MAIN_GROUPS)
MAIN_FEATURES = tuple(foul_features.MAIN_TREE_FEATURES)
CONTEXT_GROUPS = tuple(foul_spec.CONTEXT_GROUPS)
LINEUP_GROUPS = tuple(foul_spec.LINEUP_GROUPS)
TEAM_IDENTITY = tuple(foul_features.FEATURE_GROUPS[foul_spec.TEAM_IDENTITY_GROUP])
HISTORY = tuple(foul_features.FEATURE_GROUPS[foul_spec.HISTORY_GROUP])
CREW = tuple(foul_features.FEATURE_GROUPS[foul_spec.CREW_GROUP])
CREW_PBP = tuple(foul_features.FEATURE_GROUPS[foul_spec.CREW_PBP_GROUP])
INDICATOR_FEATURE = foul_spec.ONE_HOT_IN_TREES[0]
PREV_END_CATEGORIES = tuple(foul_state.PREV_END)
PREV_END_INDICATORS = tuple(f"{INDICATOR_FEATURE}={c}" for c in PREV_END_CATEGORIES)
LOGISTIC_FEATURES = (*MAIN_FEATURES, *TEAM_IDENTITY)
LOGISTIC_CATEGORICAL = tuple(foul_features.CATEGORICAL_FEATURES)
POOL_COLUMNS = (*foul_features.FEATURE_COLUMNS, *PREV_END_INDICATORS)
_POOL_INDEX = {c: j for j, c in enumerate(POOL_COLUMNS)}
SEQUENCE_NETWORKS = tuple(foul_spec.FINAL_NETWORKS)
MODULES = ("foul_model", "foul_eval", "foul_spec", "foul_features", "foul_state", "foul_lock", "foul_guard",
           "foul_archives", "plan_stage5")
DYLD_VARIABLE = "DYLD_FALLBACK_LIBRARY_PATH"
STAGE2_ALIGNMENT = f"{foul_spec.STAGE2_DIR}/alignment.json"


class ModelError(ValueError):
    """Fail-closed refusal: inputs are inconsistent, unverified or would leak."""


# --- splits --------------------------------------------------------------------------------------

PARTS = ("tune_train", "tune_eval", "train", "tests")


@dataclass(frozen=True)
class Part:
    """Rows of ``seasons`` x ``game_types`` (a test season is its regular season plus playoffs)."""
    name: str
    seasons: tuple
    game_types: tuple = GAME_TYPES


@dataclass(frozen=True)
class Split:
    """Whole-season split. ``train`` feeds the final models; ``tune_train`` -> ``tune_eval`` is the tuning fold."""
    name: str
    tune_train: tuple
    tune_eval: tuple
    train: tuple
    tests: tuple
    game_types: tuple = GAME_TYPES

    def __post_init__(self):
        for part in PARTS:
            seasons = getattr(self, part)
            if not seasons or len(set(seasons)) != len(seasons) or list(seasons) != sorted(seasons):
                raise ModelError(f"split {self.name}: {part} must be sorted distinct seasons")
            unknown = sorted(set(seasons) - set(foul_lock.study_seasons()))
            if unknown:
                raise ModelError(f"split {self.name}: unknown seasons {unknown}")
        if max(self.tune_train) >= min(self.tune_eval):
            raise ModelError(f"split {self.name}: tuning evaluation must follow its training seasons")
        if not set(self.tune_train) <= set(self.train):
            raise ModelError(f"split {self.name}: tuning-fold training seasons must be training seasons")
        if set(self.train) & set(self.tests) or max(self.train) >= min(self.tests):
            raise ModelError(f"split {self.name}: test seasons must follow and exclude the training seasons")
        if set(self.game_types) - set(GAME_TYPES):
            raise ModelError(f"split {self.name}: unknown game types")

    def part(self, which: str) -> Part:
        if which not in PARTS:
            raise ModelError(f"unknown split part {which!r}; expected one of {PARTS}")
        return Part(which, tuple(getattr(self, which)), tuple(self.game_types))

    def as_dict(self) -> dict:
        return {"name": self.name, **{p: list(getattr(self, p)) for p in PARTS}, "game_types": list(self.game_types)}


SPLITS = {
    # Development (2020-21 and 2021-22 are always readable): fit on 2020-21, tune and evaluate on 2021-22. The dev
    # "tests" part is 2021-22 again, so downstream code can be exercised; it is not a test season.
    "dev": Split("dev", tune_train=tuple(foul_spec.DEVELOPMENT_SEASONS[:1]),
                 tune_eval=tuple(foul_spec.DEVELOPMENT_SEASONS[1:]), train=tuple(foul_spec.DEVELOPMENT_SEASONS[:1]),
                 tests=tuple(foul_spec.DEVELOPMENT_SEASONS[1:])),
    # Spec section 5.
    "real": Split("real", tune_train=tuple(foul_spec.TUNING_TRAIN_SEASONS), tune_eval=(foul_spec.TUNING_EVAL_SEASON,),
                  train=tuple(foul_spec.TRAINING_SEASONS), tests=tuple(foul_spec.TEST_SEASONS)),
}


# --- variant registry ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Variant:
    """One frozen model the analyses need (spec section 10).

    kind: reference | tree | logistic | sequence. family (trees): ``main`` = the selected family and configuration,
    ``hgb`` / ``lightgbm`` = that family's tuning-fold best. iterations: ``tuning`` (n* of the tuning selection),
    ``reselect`` (the tuning-fold early-stopping rule on the variant's own columns and target), ``within_subset``
    (learning curve: the same rule inside the subset), ``none`` or ``external`` (owned by ``foul_seqmodel``).
    ``preview``: the tuning-fold refit is also scored on the tuning evaluation season (Stage 4 preview of A).
    Only ``main`` carries the Platt map (``calibrated``).
    """
    name: str
    kind: str
    features: tuple
    family: str = "main"
    target: str = PRIMARY_TARGET
    iterations: str = "reselect"
    subset: tuple | None = None
    calibrated: bool = False
    oof: bool = False
    preview: bool = False
    analyses: tuple = ()
    owner: str = "foul_model"
    description: str = ""

    def as_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "features": list(self.features), "family": self.family,
                "target": self.target, "iterations": self.iterations,
                "subset": None if self.subset is None else {"fraction": self.subset[0], "seed": self.subset[1]},
                "calibrated": self.calibrated, "oof": self.oof, "preview": self.preview,
                "analyses": list(self.analyses), "owner": self.owner, "description": self.description}


def group_columns(groups) -> tuple:
    """Columns of ``groups`` in ``foul_features.FEATURE_GROUPS`` order."""
    wanted = set(groups)
    unknown = wanted - set(foul_features.FEATURE_GROUPS)
    if unknown:
        raise ModelError(f"unknown feature groups {sorted(unknown)}")
    return tuple(c for g, cols in foul_features.FEATURE_GROUPS.items() if g in wanted for c in cols)


def _without(*groups) -> tuple:
    drop = set(group_columns(groups))
    return tuple(c for c in MAIN_FEATURES if c not in drop)


def _build_registry() -> OrderedDict:
    out = [Variant("reference", "reference", REFERENCE_FEATURES, family="reference", iterations="none", oof=True,
                   analyses=("primary", "F", "G", "O"),
                   description="plan_stage5 context logistic (C = 0.1) on STAGE5_CONTEXT; frozen reference"),
           Variant("main", "tree", MAIN_FEATURES, iterations="tuning", calibrated=True, oof=True,
                   analyses=("primary", "C", "D", "E", "G", "I", "N", "O", "threshold"),
                   description="selected family and configuration on MAIN_TREE_FEATURES; the tuning-fold Platt "
                               "decision applies to it only")]
    for g in MAIN_GROUPS:
        out.append(Variant(f"drop:{g}", "tree", _without(g), oof=g == foul_spec.CREW_GROUP, preview=True,
                           analyses=("A", "J") if g == foul_spec.CREW_GROUP else ("A",),
                           description=f"main without group {g} (refit ablation; raw)"))
    out.append(Variant("addone:context", "tree", group_columns(CONTEXT_GROUPS), analyses=("B",),
                       description="context only: game_clock_score + team_fouls_bonus (raw)"))
    for g in MAIN_GROUPS:
        if g not in CONTEXT_GROUPS:
            out.append(Variant(f"addone:{g}", "tree", group_columns((*CONTEXT_GROUPS, g)),
                               analyses=("B", "J") if g == foul_spec.CREW_GROUP else ("B",),
                               description=f"context + group {g} (raw)"))
    pbp = dict(zip(CREW, CREW_PBP))
    out += [
        Variant("logistic_all", "logistic", LOGISTIC_FEATURES, family="logistic", iterations="none", analyses=("F",),
                description="L2 logistic on MAIN_TREE_FEATURES + team identity, one-hot prev_end and teams, C chosen "
                            "on the tuning fold"),
        Variant("hgb_best", "tree", MAIN_FEATURES, family="hgb", iterations="tuning", analyses=("F",),
                description="best HGB configuration with its tuning-fold n* (raw)"),
        Variant("lightgbm_best", "tree", MAIN_FEATURES, family="lightgbm", iterations="tuning", analyses=("F",),
                description="best LightGBM configuration with its tuning-fold n* (raw)"),
        Variant("y_shooting", "tree", MAIN_FEATURES, target="y_shooting", analyses=("H",),
                description="main family and hyperparameters, shooting-foul target, n* re-selected (raw)"),
        Variant("y_nonshooting", "tree", MAIN_FEATURES, target="y_nonshooting", analyses=("H",),
                description="main family and hyperparameters, non-shooting-foul target, n* re-selected (raw)"),
        Variant("crew_pbp", "tree", tuple(pbp.get(c, c) for c in MAIN_FEATURES), analyses=("J",),
                description="main with the referee_crew columns replaced by the crew_pbp_sensitivity columns (raw)"),
        Variant("history_added", "tree", (*MAIN_FEATURES, *HISTORY), analyses=("L",),
                description="main + the history_lags group (recent_foul, lag_1..lag_10) (raw)"),
        Variant("main_no_lineup", "tree", _without(*LINEUP_GROUPS), oof=True, analyses=("I",),
                description="main without lineup_player_rates and lineup_profiles (player-analysis offset; raw)"),
        Variant("main_no_gameflow", "tree", _without("game_flow"), oof=True, analyses=("L",),
                description="main without game_flow (history-analysis offset; raw)"),
    ]
    for fraction in LC_FRACTIONS:
        for seed in LC_SEEDS:
            out.append(Variant(f"lc:{fraction}:{seed}", "tree", MAIN_FEATURES, iterations="within_subset",
                               subset=(fraction, seed), analyses=("M",),
                               description=f"main configuration on {fraction:.0%} of training games (seed {seed})"))
    texts = {"seq_only_gru": "sequence-only GRU", "seq_only_transformer": "sequence-only Transformer",
             "nn_features": "MAIN_TREE_FEATURES network (no sequence)", "nn_fused_gru": "GRU sequence + features",
             "nn_fused_transformer": "Transformer sequence + features"}
    for name in SEQUENCE_NETWORKS:
        out.append(Variant(name, "sequence", () if name.startswith("seq_only") else MAIN_FEATURES, family="sequence",
                           iterations="external", owner="foul_seqmodel", analyses=("F",),
                           description=f"{texts[name]} (foul_seqmodel; raw)"))
    return OrderedDict((v.name, v) for v in out)


VARIANTS = _build_registry()
OOF_VARIANTS = tuple(v.name for v in VARIANTS.values() if v.oof)
SEQUENCE_VARIANTS = tuple(v.name for v in VARIANTS.values() if v.kind == "sequence")


def _check_declarations() -> None:
    if REFERENCE_FEATURES != (*plan_stage5.NUMERIC, *plan_stage5.CATEGORICAL):
        raise ModelError("STAGE5_CONTEXT no longer equals plan_stage5 NUMERIC + CATEGORICAL")
    if REFERENCE_C not in plan_stage5.C_GRID or plan_stage5.MAX_ITER != foul_spec.REFERENCE_MAX_ITER:
        raise ModelError("the reference constants differ from plan_stage5")
    if tuple(foul_features.MAIN_GROUPS) != MAIN_GROUPS:
        raise ModelError("foul_features.MAIN_GROUPS differs from foul_spec.MAIN_GROUPS")
    if any(p != f"{c}_pbp" for c, p in zip(CREW, CREW_PBP, strict=True)):
        raise ModelError("crew_pbp_sensitivity columns no longer parallel referee_crew")
    if INDICATOR_FEATURE not in LOGISTIC_CATEGORICAL or INDICATOR_FEATURE not in MAIN_FEATURES:
        raise ModelError("prev_end must be a declared categorical main feature")
    if set(PREV_END_INDICATORS) & set(foul_features.FEATURE_COLUMNS):
        raise ModelError("prev_end indicator names collide with declared feature columns")
    if set(MAIN_FEATURES) & (set(TEAM_IDENTITY) | set(HISTORY) | set(CREW_PBP)):
        raise ModelError("main features carry team identity, history or pbp-crew columns")
    if [f for f in foul_spec.grid_configurations("hgb")[0]] != list(HGB_GRID):
        raise ModelError("HGB grid keys differ from foul_spec.grid_configurations")
    for v in VARIANTS.values():
        foul_guard.assert_no_forbidden_predictors(v.features, allow_pbp_sensitivity=v.name == "crew_pbp")
        if set(v.features) - set(POOL_COLUMNS):
            raise ModelError(f"{v.name}: undeclared feature columns")
        if foul_features.TARGET_LIKE & set(v.features) or v.target not in TARGETS:
            raise ModelError(f"{v.name}: target-like feature or unknown target")
        if set(v.features) & set(TEAM_IDENTITY) and v.name not in ("reference", "logistic_all"):
            raise ModelError(f"{v.name}: team identity outside the logistic models")
        if set(v.features) & set(HISTORY) and v.name != "history_added":
            raise ModelError(f"{v.name}: history lags outside history_added")
        if set(v.features) & set(CREW_PBP) and v.name != "crew_pbp":
            raise ModelError(f"{v.name}: pbp-crew columns outside crew_pbp")
        if v.calibrated and v.name != "main":
            raise ModelError(f"{v.name}: only the final main model carries the Platt map")


_check_declarations()


def specification() -> dict:
    """Every model constant this module applies and the variant registry (for receipts)."""
    return {
        "model_version": MODEL_VERSION, "spec_id": foul_spec.SPEC_ID, "targets": list(TARGETS),
        "primary_target": PRIMARY_TARGET, "splits": {name: s.as_dict() for name, s in SPLITS.items()},
        "row_order": "rows sorted by (game_id, possession_number) before every fit and score",
        "probability_clip": [CLIP, 1 - CLIP],
        "reference": {"source": "plan_stage5._design/_fit_one/_pipeline", "C": REFERENCE_C,
                      "features": list(REFERENCE_FEATURES), "solver": "lbfgs", "max_iter": plan_stage5.MAX_ITER},
        "grids": {f: {k: list(v) for k, v in g.items()} for f, g in DECLARED_GRIDS.items()},
        "smoke_grids_dev_only": {f: {k: list(v) for k, v in g.items()} for f, g in SMOKE_GRIDS.items()},
        "hgb_fixed": {**HGB_FIXED, "max_iter": MAX_ITER_TREES, "early_stopping": "True with X_val/y_val = holdout"},
        "lightgbm_fixed": {**LIGHTGBM_FIXED, "num_boost_round": MAX_ITER_TREES,
                           "early_stopping": LIGHTGBM_EARLY_STOPPING},
        "threads": THREADS, "logistic": {"C_grid": list(LOGISTIC_C_GRID), "max_iter": LOGISTIC_MAX_ITER,
                                         "categorical": list(LOGISTIC_CATEGORICAL),
                                         "features": list(LOGISTIC_FEATURES), "solver": "lbfgs", "penalty": "l2"},
        "early_stopping": {"holdout_size": "foul_spec.holdout_size(n) = max(1, floor(0.1 n + 0.5)), at most n - 1",
                           "stream": foul_spec.stream("early_stopping_holdout"), "patience": EARLY_STOP_PATIENCE,
                           "max_iter": MAX_ITER_TREES, "best_iteration": "1 + first argmin of the holdout losses"},
        "seed": SEED, "tie_break_family_order": list(TREE_FAMILIES), "tuning_protocol": TUNING_PROTOCOL,
        "calibration": {"fit": "foul_spec.calibration_fit(y, p, era_2024b) on 2023-24 of the chosen tuning refit",
                        "band": list(CALIBRATION_BAND), "rule": "Platt iff foul_spec.needs_platt(b); map "
                        "foul_spec.platt_map(p, a, b); c never applied", "applies_to": "the final main model only "
                        "(and its out-of-fold predictions for the threshold)"},
        "oof": {"folds": OOF_FOLDS, "stream": foul_spec.stream("oof_folds"), "variants": list(OOF_VARIANTS),
                "assignment": "fold = rank mod 5 in default_rng(stream('oof_folds')).permutation of the sorted game "
                              "ids", "note": OOF_SELECTION_NOTE},
        "threshold": THRESHOLD_RULE,
        "learning_curve": {"fractions": list(LC_FRACTIONS), "seeds": list(LC_SEEDS), "rule": LEARNING_CURVE_RULE},
        "pr_curve_points": PR_CURVE_POINTS,
        "categorical": {"feature": INDICATOR_FEATURE, "trees": list(PREV_END_INDICATORS),
                        "logistic": "one-hot of the category code", "native_categorical": False},
        "feature_list_sha256": foul_features.feature_list_sha256(),
        "variants": [v.as_dict() for v in VARIANTS.values()],
    }


def specification_sha256() -> str:
    return hashlib.sha256(json.dumps(_jsonable(specification()), sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


# --- small utilities ------------------------------------------------------------------------------

def _jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [_jsonable(v) for v in obj.tolist()]
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        obj = float(obj)
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    if isinstance(obj, Path):
        return str(obj)
    return obj


def _write_json(path: Path, payload) -> None:
    with open(path, "x", encoding="utf-8") as stream:
        json.dump(_jsonable(payload), stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


PICKLE_PROTOCOL = 5


class _CanonicalPickler(pickle._Pickler):
    """The standard library's pure-Python pickler (``pickle._Pickler``; same format as the C pickler) with a memo
    for str and bytes keyed by (type, value) instead of object identity.

    The C pickler memoizes by ``id``: whether two equal strings are written once (then referenced with a GET) or
    twice depends on whether they happen to be the same object, which depends on process history (interning,
    earlier imports and fits). HistGradientBoosting pickles therefore differed between a full fit-all run and a
    fresh-process refit with identical content (Stage 4 review P1). Here every repeated str or bytes value is a GET
    of its first occurrence, so the bytes depend only on content and on the (deterministic) sharing of mutable
    objects. Only exact ``str`` and ``bytes`` are keyed by value: their equality is exact, unlike tuples or numbers
    (``(1,) == (1.0,)``)."""

    def __init__(self, stream):
        super().__init__(stream, protocol=PICKLE_PROTOCOL)
        self._by_value = {}

    def save(self, obj, save_persistent_id=True):
        kind = type(obj)
        if kind is str or kind is bytes:
            key = (kind, obj)
            index = self._by_value.get(key)
            if index is not None:
                self.framer.commit_frame()
                self.write(self.get(index))
                return
            super().save(obj, save_persistent_id)
            entry = self.memo.get(id(obj))
            if entry is not None:
                self._by_value[key] = entry[0]
            return
        super().save(obj, save_persistent_id)


def canonical_pickle(obj) -> bytes:
    """Pickle bytes (protocol 5) independent of object identity of equal str/bytes values (``_CanonicalPickler``);
    ``pickle.loads`` and ``pd.read_pickle`` read them as usual."""
    stream = io.BytesIO()
    _CanonicalPickler(stream).dump(obj)
    return stream.getvalue()


def _write_pickle(path: Path, obj) -> str:
    """Write ``canonical_pickle(obj)`` to a new file (never overwrites); returns its sha256."""
    data = canonical_pickle(obj)
    with open(path, "xb") as stream:
        stream.write(data)
    return hashlib.sha256(data).hexdigest()


# Frame attributes kept when a fit-all prediction frame is written. Frames cut from a loaded feature part inherit its
# ``foul_lock`` access record (load time, HEAD commit), which would make the file differ between identical runs; that
# record is in the run receipt's ``lock_access`` instead (Stage 4 audit P1).
SAVED_FRAME_ATTRS = ("note", "foul_model_source")


def _write_frame(path: Path, frame: pd.DataFrame) -> str:
    """``_write_pickle`` of ``frame`` with only ``SAVED_FRAME_ATTRS`` in its attrs (the frame itself is unchanged)."""
    kept = frame.attrs
    frame.attrs = {k: v for k, v in kept.items() if k in SAVED_FRAME_ATTRS}
    try:
        return _write_pickle(path, frame)
    finally:
        frame.attrs = kept


def _sha_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def module_hashes() -> dict:
    here = Path(__file__).resolve().parent
    return {n: _sha_file(here / f"{n}.py") for n in MODULES if (here / f"{n}.py").is_file()}


def library_versions() -> dict:
    """Versions of the libraries the models use. LightGBM's comes from its installed distribution metadata (never
    imported here), so the record does not depend on whether this process happened to import it before (Stage 4
    audit P1: a model sidecar written before the first LightGBM fit lacked it)."""
    import importlib.metadata

    import sklearn
    import threadpoolctl
    out = {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
           "scikit-learn": sklearn.__version__, "threadpoolctl": threadpoolctl.__version__}
    try:
        out["lightgbm"] = importlib.metadata.version("lightgbm")
    except importlib.metadata.PackageNotFoundError:
        pass
    return out


def model_thread_record() -> dict:
    """The thread settings every fit runs under (``threadpool_limits(THREADS)``; LightGBM ``num_threads``), for model
    sidecars. ``threadpoolctl.threadpool_info()`` reports the process's current runtime state (loaded libraries and
    their thread counts at the moment of the call), so it goes to run receipts (``thread_record``), not into a
    sidecar that must be byte-reproducible (Stage 4 audit P1)."""
    return {"threadpool_limits": THREADS, "lightgbm_num_threads": LIGHTGBM_FIXED["num_threads"],
            "threadpool_info": "recorded in the run receipt (threads.threadpool_info)"}


def thread_record() -> dict:
    """The thread settings and ``threadpoolctl.threadpool_info()`` (spec section 3: recorded in every receipt)."""
    return {"threadpool_limits": THREADS, "lightgbm_num_threads": LIGHTGBM_FIXED["num_threads"],
            "threadpool_info": [{k: v for k, v in entry.items() if k != "filepath"} for entry in threadpool_info()]}


def clip(p) -> np.ndarray:
    return np.clip(np.asarray(p, dtype=float), CLIP, 1 - CLIP)


def mean_log_loss(y, p) -> float:
    return foul_eval.mean_log_loss(np.asarray(y, dtype=float), clip(p))


def rows_digest(frame: pd.DataFrame) -> str:
    """sha256 over the sorted ``game_id<TAB>possession_number`` lines of ``frame``."""
    keys = frame[list(KEY)].sort_values(list(KEY), kind="mergesort")
    text = (keys["game_id"].astype(str) + "\t" + keys["possession_number"].astype("int64").astype(str)).str.cat(sep="\n")
    return hashlib.sha256(text.encode()).hexdigest()


def _two_classes(y) -> None:
    if len(np.unique(y)) != 2:
        raise ModelError("training or holdout rows hold a single class; fit withheld")


# --- LightGBM runtime ---------------------------------------------------------------------------

def _import_lightgbm():
    import lightgbm
    return lightgbm


def ensure_lightgbm_runtime(argv=None, module: str = "whistle_research.foul_model") -> bool:
    """Make LightGBM loadable on macOS without a Homebrew libomp; True if ``lightgbm`` imports.

    ``module`` is the CLI to re-execute (``python -m <module> <argv>``); other study CLIs pass their own
    module name so the re-exec restarts the right program (``foul_spec.LIGHTGBM_OPENMP``).

    LightGBM's macOS wheel links ``@rpath/libomp.dylib`` and searches only Homebrew/MacPorts locations.
    scikit-learn's wheel bundles the same LLVM OpenMP runtime in ``sklearn/.dylibs``. dyld reads
    ``DYLD_FALLBACK_LIBRARY_PATH`` only when a process starts, so when the import fails for lack of libomp on
    macOS and the variable is unset, this sets it to sklearn's ``.dylibs`` directory and re-executes the current
    CLI once (``os.execve``: same interpreter, same arguments, otherwise the same environment). Spawned pool
    workers inherit the variable. Nothing is downloaded or installed. Returns False when lightgbm is not
    installed (core-only install); any other failure is raised.
    """
    try:
        _import_lightgbm()
        return True
    except ModuleNotFoundError:
        return False
    except OSError as exc:
        if sys.platform != "darwin" or "libomp" not in str(exc) or os.environ.get(DYLD_VARIABLE):
            raise
    import sklearn
    dylibs = Path(sklearn.__file__).resolve().parent / ".dylibs"
    if not (dylibs / "libomp.dylib").is_file():
        raise ModelError("LightGBM needs libomp and scikit-learn bundles none; install an OpenMP runtime")
    env = {**os.environ, DYLD_VARIABLE: str(dylibs)}
    args = list(sys.argv[1:] if argv is None else argv)
    os.execve(sys.executable, [sys.executable, "-m", module, *args], env)
    return False  # pragma: no cover  (execve does not return)


def _lightgbm():
    try:
        return _import_lightgbm()
    except Exception as exc:  # missing package or runtime: LightGBM fits fail closed (tuning withheld)
        raise ModelError(f"LightGBM is unavailable ({exc!r}); the tuning is withheld (see "
                         "ensure_lightgbm_runtime)") from exc


# --- data ---------------------------------------------------------------------------------------

_SOURCE_CACHE: dict = {}
_FRAME_CACHE: dict = {}


def stage2_binding() -> dict:
    """``alignment_inputs`` of the committed Stage 2 report (``research/.../stage2/alignment.json``, a bound file):
    the sha256 of the authoritative ``features_v5`` receipt, its locked feature manifest, the sequence receipt and
    the crowd report (spec section 3)."""
    path = foul_spec.ROOT / STAGE2_ALIGNMENT
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModelError(f"the committed Stage 2 alignment report is unreadable: {exc}") from None
    inputs = report.get("inputs") or {}
    if report.get("ok") is not True or not all(isinstance(inputs.get(k), str) and len(inputs[k]) == 64 for k in
                                               ("features_receipt_sha256", "features_manifest_sha256")):
        raise ModelError("the committed Stage 2 alignment report is not ok or lacks the feature hashes")
    return dict(inputs)


def check_stage2_binding(features_dir) -> dict:
    """Spec section 3: before every fit, ``sha256(receipt.json)`` and the locked feature manifest sha256 must equal
    the committed alignment report's; a mismatch refuses (fail closed)."""
    directory = Path(features_dir)
    binding = stage2_binding()
    try:
        receipt_sha = _sha_file(directory / "receipt.json")
    except OSError as exc:
        raise ModelError(f"{directory} holds no readable Stage 2 receipt: {exc}") from None
    try:
        manifest_sha = foul_lock.locked_manifest_sha256(directory, foul_features.FEATURE_TABLE)
    except OSError as exc:
        raise ModelError(f"{directory} holds no locked feature table: {exc}") from None
    if receipt_sha != binding["features_receipt_sha256"]:
        raise ModelError(f"{directory}/receipt.json is not the bound Stage 2 feature receipt")
    if manifest_sha != binding["features_manifest_sha256"]:
        raise ModelError(f"{directory}: the locked feature manifest is not the bound Stage 2 manifest")
    return {"features_receipt_sha256": receipt_sha, "features_manifest_sha256": manifest_sha}


def verify_features_dir(features_dir) -> dict:
    """Fail closed unless ``features_dir`` is the bound, ok Stage 2 feature directory of this schema.

    The feature table is outcome-bearing (its history columns reproduce the targets), so Stage 2 stores it per
    season as ``locked/features/<season>.pkl`` through ``foul_lock``. This binds the receipt and the locked
    manifest to the committed Stage 2 alignment report (``check_stage2_binding``) and checks the receipt (ok,
    schema, feature-list sha256); ``foul_lock.load_locked_frame`` re-checks each season file against the manifest
    when it is read. The receipt's ``features_content_sha256`` (``foul_features.content_digest`` of the whole table)
    is recorded; it cannot be recomputed here without reading locked seasons.
    """
    directory = Path(features_dir)
    receipt_path = directory / "receipt.json"
    if not receipt_path.is_file():
        raise ModelError(f"{directory} lacks receipt.json; refusing unverified features")
    binding = check_stage2_binding(directory)
    token = (str(directory.resolve()), binding["features_receipt_sha256"], binding["features_manifest_sha256"])
    if token in _SOURCE_CACHE:
        return dict(_SOURCE_CACHE[token])
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if receipt.get("ok") is not True or receipt.get("schema") != foul_features.SCHEMA:
        raise ModelError(f"feature receipt is not an ok {foul_features.SCHEMA} receipt")
    if receipt.get("features_manifest_sha256") != binding["features_manifest_sha256"]:
        raise ModelError("the locked feature manifest does not match its receipt sha256")
    if receipt.get("feature_list_sha256") != foul_features.feature_list_sha256():
        raise ModelError("feature declarations changed since the feature table was built")
    info = {"features_dir": str(directory), "features_manifest_sha256": binding["features_manifest_sha256"],
            "receipt_sha256": binding["features_receipt_sha256"],
            "features_content_sha256": receipt.get("features_content_sha256"),
            "feature_list_sha256": receipt.get("feature_list_sha256"),
            "targets_manifest_sha256": receipt.get("targets_manifest_sha256")}
    _SOURCE_CACHE[token] = info
    return dict(info)


def _season_frame(features_dir, season: str, info: dict) -> pd.DataFrame:
    """One season of the locked feature table (cached per manifest), read only through ``foul_lock``."""
    key = (info["features_manifest_sha256"], season)
    if key not in _FRAME_CACHE:
        frame = foul_lock.load_locked_frame(features_dir, foul_features.FEATURE_TABLE, [season],
                                            purpose=f"{MODEL_VERSION}: feature rows of {season}")
        foul_features.assert_feature_table(frame)
        frame = frame.copy()
        frame["game_id"] = frame["game_id"].astype(str)
        for k in [k for k in _FRAME_CACHE if k[0] != key[0]]:
            del _FRAME_CACHE[k]
        _FRAME_CACHE[key] = frame
    return _FRAME_CACHE[key]


def _as_part(part, game_types=None) -> Part:
    if isinstance(part, Part):
        return part
    seasons = (part,) if isinstance(part, str) else tuple(part)
    return Part("custom", tuple(sorted(set(seasons))), tuple(game_types or GAME_TYPES))


def load_frame(features_dir, seasons, game_types=None) -> pd.DataFrame:
    """Feature rows (keys + every declared feature) of ``seasons`` x ``game_types``, no targets.

    Sorted by (game_id, possession_number). Fails closed on an unverified table, unknown seasons or game types,
    a requested season without rows, or duplicate keys.
    """
    part = _as_part(seasons, game_types)
    # Known seasons are foul_lock.study_seasons() (2026-27 only with a verified prospective registry), never
    # foul_lock.SEASONS, which never lists 2026-27 (amendment foul-predictor-v1.1); the lock still decides the read.
    unknown = (sorted(set(part.seasons) - set(foul_lock.study_seasons()))
               + sorted(set(part.game_types) - set(GAME_TYPES)))
    if unknown or not part.seasons or not part.game_types:
        raise ModelError(f"unknown or empty seasons/game types: {unknown}")
    info = verify_features_dir(features_dir)
    full = pd.concat([_season_frame(features_dir, s, info) for s in part.seasons], ignore_index=True)
    mask = full["season"].isin(part.seasons) & full["game_type"].isin(part.game_types)
    frame = full.loc[mask].sort_values(list(KEY), kind="mergesort").reset_index(drop=True)
    empty = sorted(set(part.seasons) - set(frame["season"]))
    if empty:
        raise ModelError(f"no feature rows for seasons {empty}")
    if frame.duplicated(list(KEY)).any():
        raise ModelError("duplicate (game_id, possession_number) feature rows")
    frame.attrs["foul_model_source"] = info
    return frame


@dataclass
class Data:
    """Feature rows of one split part, with targets aligned row by row (or None)."""
    part: Part
    frame: pd.DataFrame
    targets: pd.DataFrame | None = None
    _matrix: np.ndarray | None = field(default=None, repr=False)

    def y(self, target: str = PRIMARY_TARGET) -> np.ndarray:
        if self.targets is None or target not in self.targets.columns:
            raise ModelError(f"no {target} targets loaded for {self.part.name}")
        return self.targets[target].to_numpy(dtype=np.int8)

    @property
    def games(self) -> np.ndarray:
        return self.frame["game_id"].astype(str).to_numpy(dtype=str)

    def matrix(self) -> np.ndarray:
        if self._matrix is None:
            self._matrix = pool_matrix(self.frame)
        return self._matrix

    def take(self, rows, name: str) -> Data:
        rows = np.asarray(rows)
        return Data(Part(name, self.part.seasons, self.part.game_types), self.frame.iloc[rows].reset_index(drop=True),
                    None if self.targets is None else self.targets.iloc[rows].reset_index(drop=True),
                    None if self._matrix is None else self._matrix[rows])

    def info(self) -> dict:
        return {"part": self.part.name, "seasons": list(self.part.seasons), "game_types": list(self.part.game_types),
                "rows": int(len(self.frame)), "games": int(self.frame["game_id"].nunique()),
                "rows_digest": rows_digest(self.frame)}


def check_target_store(features_dir, target_dir=None) -> Path:
    """The target store to read: ``target_dir`` (default ``features_dir``) only if its ``targets/manifest.json``
    hashes to the bound feature receipt's ``targets_manifest_sha256`` (fail closed; no target file is opened)."""
    expected = verify_features_dir(features_dir).get("targets_manifest_sha256")
    if not (isinstance(expected, str) and len(expected) == 64):
        raise ModelError("the feature receipt records no targets_manifest_sha256; refusing an unbound target store")
    store = Path(target_dir if target_dir is not None else features_dir)
    manifest = store / foul_lock.MANIFEST
    if not manifest.is_file():
        manifest = store / foul_lock.TARGET_SUBDIR / foul_lock.MANIFEST
    if not manifest.is_file() or _sha_file(manifest) != expected:
        raise ModelError(f"{store} is not the target store bound by the feature receipt (targets_manifest_sha256)")
    return store


def load_data(features_dir, target_dir, part, targets=TARGETS) -> Data:
    """Features of ``part`` plus targets via ``foul_lock.load_targets``, asserted 1:1 on the keys."""
    part = _as_part(part)
    targets = tuple(targets)
    if not targets or set(targets) - set(TARGETS):
        raise ModelError(f"unknown targets {targets}")
    store = check_target_store(features_dir, target_dir)
    # The outcome lock is checked first: a locked season is refused before any file is read.
    raw = foul_lock.load_targets(store, list(part.seasons),
                                 purpose=f"{MODEL_VERSION} {part.name}: {', '.join(targets)}")
    frame = load_frame(features_dir, part.seasons, part.game_types)
    missing = [c for c in (*KEY, "season", "game_type", *targets) if c not in raw.columns]
    if missing:
        raise ModelError(f"target store lacks columns {missing}")
    raw = raw.loc[raw["game_type"].isin(part.game_types), [*KEY, "season", *targets]].copy()
    raw["game_id"] = raw["game_id"].astype(str)
    raw["possession_number"] = raw["possession_number"].astype("int64")
    if raw.duplicated(list(KEY)).any():
        raise ModelError("duplicate target keys")
    keys = frame[[*KEY, "season"]].copy()
    keys["_row"] = np.arange(len(keys))
    merged = keys.merge(raw, on=list(KEY), how="outer", suffixes=("", "_target"), indicator=True,
                        validate="one_to_one")
    if (merged["_merge"] != "both").any():
        counts = merged["_merge"].value_counts()
        raise ModelError(f"features and targets are not 1:1: {int(counts.get('left_only', 0))} feature rows "
                         f"without targets, {int(counts.get('right_only', 0))} target rows without features")
    if (merged["season"].astype(str) != merged["season_target"].astype(str)).any():
        raise ModelError("feature and target seasons disagree")
    merged = merged.sort_values("_row", kind="mergesort").reset_index(drop=True)
    if not (np.array_equal(merged["_row"].to_numpy(), np.arange(len(frame)))
            and np.array_equal(merged["game_id"].to_numpy(), frame["game_id"].to_numpy())
            and np.array_equal(merged["possession_number"].to_numpy(), frame["possession_number"].to_numpy())):
        raise ModelError("target alignment failed")
    out = merged[list(targets)]
    for target in targets:
        values = pd.to_numeric(out[target], errors="coerce")
        if values.isna().any() or not values.isin([0, 1]).all():
            raise ModelError(f"{target} has missing or non-binary values; never imputed")
    out = out.astype("int8")
    out.attrs["foul_lock"] = raw.attrs.get("foul_lock")
    return Data(part, frame, out)


def load_xy(features_dir, target_dir, split_part, target: str = PRIMARY_TARGET) -> tuple[pd.DataFrame, np.ndarray]:
    """(features frame, target vector) for ``split_part`` (a ``Part`` or seasons), aligned 1:1."""
    data = load_data(features_dir, target_dir, split_part, targets=(target,))
    return data.frame, data.y(target)


# --- design matrices ------------------------------------------------------------------------------

def encode_prev_end(series: pd.Series) -> np.ndarray:
    """Fixed integer codes of ``foul_state.PREV_END``. prev_end is never missing (``period_start`` when no
    decisive event): a missing or undeclared value fails closed (spec section 4)."""
    values = series.astype(object)
    if values.isna().any():
        raise ModelError("prev_end is missing on some rows; it is never missing by declaration")
    mapped = values.map({c: float(i) for i, c in enumerate(PREV_END_CATEGORIES)})
    if mapped.isna().any():
        raise ModelError(f"prev_end outside its declared categories: {sorted(set(values[mapped.isna()]))}")
    return mapped.to_numpy(dtype=float)


def pool_matrix(frame: pd.DataFrame) -> np.ndarray:
    """float64 matrix of every declared feature column plus the prev_end indicators (``POOL_COLUMNS``).

    ``prev_end`` itself holds its fixed category code (the logistic model one-hot encodes it); the trees see only
    the indicator columns ``prev_end=<category>`` (``design_features``).
    """
    missing = [c for c in foul_features.FEATURE_COLUMNS if c not in frame.columns]
    if missing:
        raise ModelError(f"frame lacks feature columns {missing}")
    out = np.empty((len(frame), len(POOL_COLUMNS)), dtype=float)
    for j, column in enumerate(foul_features.FEATURE_COLUMNS):
        if column == INDICATOR_FEATURE:
            out[:, j] = encode_prev_end(frame[column])
        else:
            out[:, j] = pd.to_numeric(frame[column], errors="raise").to_numpy(dtype=float, na_value=np.nan)
    codes = out[:, _POOL_INDEX[INDICATOR_FEATURE]]
    for i, name in enumerate(PREV_END_INDICATORS):
        out[:, _POOL_INDEX[name]] = (codes == i).astype(float)
    return out


def design_features(kind: str, features) -> tuple:
    """The columns an estimator of ``kind`` is fitted on: trees replace ``prev_end`` by its indicator columns (at
    its position, in declared category order); every other kind uses ``features`` as declared."""
    features = tuple(str(c) for c in features)
    if kind != "tree":
        return features
    out = []
    for column in features:
        out.extend(PREV_END_INDICATORS if column == INDICATOR_FEATURE else (column,))
    return tuple(out)


def source_feature(column: str) -> str:
    """The declared feature a design column belongs to (``prev_end=<c>`` -> ``prev_end``)."""
    return INDICATOR_FEATURE if column in PREV_END_INDICATORS else column


def column_indices(features) -> list[int]:
    """Pool-matrix columns of ``features``; pbp-crew columns pass only as the declared ``crew_pbp`` set."""
    features = [str(c) for c in features]
    declared = [source_feature(c) for c in features]
    crew_pbp = VARIANTS["crew_pbp"].features
    allow = tuple(dict.fromkeys(declared)) == tuple(crew_pbp)  # the pbp-crew sensitivity analysis only
    foul_guard.assert_no_forbidden_predictors(list(dict.fromkeys(declared)), allow_pbp_sensitivity=allow)
    unknown = [c for c in features if c not in _POOL_INDEX]
    if unknown:
        raise ModelError(f"undeclared feature columns {unknown}")
    return [_POOL_INDEX[c] for c in features]


def _reference_design(x: np.ndarray) -> np.ndarray:
    """plan_stage5._design([NUMERIC], fixed missing indicators, teams) from STAGE5_CONTEXT columns."""
    k = len(plan_stage5.NUMERIC)
    teams = x[:, k:].copy()
    teams[np.isnan(teams)] = -1.0                      # plan_stage5._columns: missing team -> -1.0
    return plan_stage5._design(x[:, :k], teams, None, np.arange(len(x)), with_history=False)


def _logistic_design(x: np.ndarray, features) -> tuple[np.ndarray, int, int]:
    cat = [j for j, c in enumerate(features) if c in LOGISTIC_CATEGORICAL]
    num = [j for j, c in enumerate(features) if c not in LOGISTIC_CATEGORICAL]
    numeric = x[:, num]
    codes = x[:, cat].copy()
    codes[np.isnan(codes)] = -1.0                      # a missing category is its own level
    return np.hstack([numeric, np.isnan(numeric).astype(float), codes]), 2 * len(num), len(cat)


def _logistic_pipeline(numeric_count: int, categorical_count: int, c: float) -> Pipeline:
    """Analysis F logistic: training-only median imputation with missing indicators, standardization, one-hot
    prev_end and team ids (unseen categories all zeros), L2 logistic (lbfgs, ``LOGISTIC_MAX_ITER``)."""
    numeric = Pipeline([("impute", SimpleImputer(strategy="median", keep_empty_features=True)),
                        ("scale", StandardScaler())])
    transform = ColumnTransformer([
        ("numeric", numeric, list(range(numeric_count))),
        ("categorical", OneHotEncoder(handle_unknown="ignore", sparse_output=False),
         list(range(numeric_count, numeric_count + categorical_count)))])
    return Pipeline([("transform", transform),
                     ("model", LogisticRegression(C=c, solver="lbfgs", max_iter=LOGISTIC_MAX_ITER, random_state=0))])


# --- learners -------------------------------------------------------------------------------------

def best_iteration(losses) -> int:
    """n* = 1 + the index of the first minimum of the holdout losses (``losses[i]`` = after i + 1 trees)."""
    losses = np.asarray(losses, dtype=float)
    if not len(losses) or not np.isfinite(losses).all():
        raise ModelError("early stopping produced no finite holdout losses")
    return int(np.argmin(losses)) + 1


def hgb_holdout_losses(validation_score) -> np.ndarray:
    """HGB holdout log losses after 1, 2, ... trees: ``-validation_score_[1:]`` (index 0 is before any tree)."""
    scores = np.asarray(validation_score, dtype=float)
    if len(scores) < 2:
        raise ModelError("early stopping produced no holdout score after a tree")
    return -scores[1:]


def _sorted_games(games) -> tuple[np.ndarray, np.ndarray]:
    return np.unique(np.asarray(games).astype(str), return_inverse=True)


def holdout_mask(games) -> np.ndarray:
    """Rows of the early-stopping holdout of a fit's training ``games``: the first ``foul_spec.holdout_size(n)``
    games of ``default_rng(stream("early_stopping_holdout")).permutation(n)`` over the n distinct games sorted by
    game_id (spec section 7)."""
    unique, inverse = _sorted_games(games)
    try:
        size = foul_spec.holdout_size(len(unique))
    except foul_spec.SpecError as exc:
        raise ModelError(str(exc)) from None
    held = np.zeros(len(unique), dtype=bool)
    held[np.random.default_rng(foul_spec.stream("early_stopping_holdout")).permutation(len(unique))[:size]] = True
    return held[inverse.reshape(-1)]


def game_folds(games, folds: int = OOF_FOLDS) -> np.ndarray:
    """Out-of-fold fold (0..folds-1) of every row: the game at rank r of
    ``default_rng(stream("oof_folds")).permutation`` over the sorted game ids gets fold r mod ``folds``."""
    unique, inverse = _sorted_games(games)
    if len(unique) < folds:
        raise ModelError("fewer games than folds")
    perm = np.random.default_rng(foul_spec.stream("oof_folds")).permutation(len(unique))
    fold_of_game = np.empty(len(unique), dtype=np.int64)
    fold_of_game[perm] = np.arange(len(unique)) % folds
    return fold_of_game[inverse.reshape(-1)]


def learning_curve_rows(games, fraction: float, seed: int) -> np.ndarray:
    """Row indices of a learning-curve subset: the first max(2, floor(f * n + 0.5)) games of
    ``default_rng(stream("learning_curve_subsets", seed)).permutation(n)`` over the n distinct games sorted by
    game_id (nested in f for one seed)."""
    if float(fraction) not in LC_FRACTIONS or int(seed) not in LC_SEEDS:
        raise ModelError(f"undeclared learning-curve point ({fraction}, {seed})")
    unique, inverse = _sorted_games(games)
    size = min(len(unique), max(2, math.floor(float(fraction) * len(unique) + 0.5)))
    chosen = np.zeros(len(unique), dtype=bool)
    rng = np.random.default_rng(foul_spec.stream("learning_curve_subsets", int(seed)))
    chosen[rng.permutation(len(unique))[:size]] = True
    return np.flatnonzero(chosen[inverse.reshape(-1)])


def _hgb_proba(estimator, x, n_iter: int | None) -> np.ndarray:
    """Probabilities of the first ``n_iter`` trees (all trees if None or equal to the fitted count)."""
    if n_iter is None or int(n_iter) == int(estimator.n_iter_):
        return estimator.predict_proba(x)[:, 1]
    if int(n_iter) > int(estimator.n_iter_) or int(n_iter) < 1:
        raise ModelError(f"cannot truncate an HGB model of {estimator.n_iter_} trees at {n_iter}")
    for i, proba in enumerate(estimator.staged_predict_proba(x), start=1):
        if i == int(n_iter):
            return proba[:, 1]
    raise ModelError("staged prediction ended early")  # pragma: no cover


def _tree_fit(family, params, features, x, y, *, n_iter=None, x_val=None, y_val=None):
    """(estimator, n*, holdout losses): early stopping iff a holdout is given, else a fixed-count fit."""
    stop = x_val is not None
    if not stop and (n_iter is None or int(n_iter) < 1):
        raise ModelError("a refit needs a positive fixed iteration count")
    if family == "hgb":
        est = HistGradientBoostingClassifier(**HGB_FIXED, **params, max_iter=MAX_ITER_TREES if stop else int(n_iter),
                                             early_stopping=stop)
        with threadpool_limits(limits=THREADS):
            if stop:
                est.fit(x, y, X_val=x_val, y_val=y_val)
            else:
                est.fit(x, y)
        if not stop:
            return est, int(n_iter), None
        losses = hgb_holdout_losses(est.validation_score_)
        return est, best_iteration(losses), losses
    if family == "lightgbm":
        lgb = _lightgbm()
        full = {**LIGHTGBM_FIXED, **params}
        train = lgb.Dataset(x, label=y, feature_name=list(features), free_raw_data=True)
        if not stop:
            return lgb.train(full, train, num_boost_round=int(n_iter)), int(n_iter), None
        valid = lgb.Dataset(x_val, label=y_val, reference=train)
        record: dict = {}
        booster = lgb.train(full, train, num_boost_round=MAX_ITER_TREES, valid_sets=[valid], valid_names=["holdout"],
                            callbacks=[lgb.early_stopping(**LIGHTGBM_EARLY_STOPPING, verbose=False),
                                       lgb.record_evaluation(record)])
        losses = np.asarray(record["holdout"][LIGHTGBM_FIXED["metric"]], dtype=float)
        return booster, best_iteration(losses), losses
    raise ModelError(f"unknown tree family {family!r}")


def early_stop(family, params, features, x, y, games) -> dict:
    """Fit on the non-holdout games with early stopping on the holdout (``holdout_mask(games)``).

    Returns the early-stopped estimator (which may hold trees past n*), n* and the selection record (holdout log
    loss at n*, the stopping point). The record holds no wall-clock value: it is stored in the fitted model, its
    sidecar and ``iterations.json``, which must be byte-reproducible (Stage 4 review P1); ``_run_fit`` reports the
    fit time beside the record (``fit_seconds``) for receipts and logs."""
    hold = holdout_mask(games)
    _two_classes(y[~hold])
    _two_classes(y[hold])
    estimator, best, losses = _tree_fit(family, params, features, x[~hold], y[~hold], x_val=x[hold], y_val=y[hold])
    return {"estimator": estimator, "best_iter": best, "holdout_logloss": float(losses[best - 1]),
            "stopped_at": int(len(losses)), "reached_max_iter": bool(len(losses) >= MAX_ITER_TREES),
            "holdout_games": int(len(np.unique(np.asarray(games)[hold]))), "holdout_rows": int(hold.sum()),
            "fit_rows": int((~hold).sum()), "fit_games": int(len(np.unique(np.asarray(games)[~hold]))),
            "stream": foul_spec.stream("early_stopping_holdout")}


def _fit_logistic(x, y, features, c):
    design, numeric_count, categorical_count = _logistic_design(x, features)
    pipe = _logistic_pipeline(numeric_count, categorical_count, c)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ConvergenceWarning)
        pipe.fit(design, y)
    if any(issubclass(w.category, ConvergenceWarning) for w in caught):
        raise ModelError(f"logistic C={c} did not converge in {LOGISTIC_MAX_ITER} iterations; fit withheld "
                         "(max_iter is never changed)")
    return pipe


def _fit_reference(x, y, c=REFERENCE_C):
    """plan_stage5's own fit path (``_fit_one`` -> ``_pipeline``) on its own design; nonconvergence withholds."""
    try:
        return plan_stage5._fit_one("foul_model reference", _reference_design(x), np.asarray(y), c)
    except ValueError as exc:
        raise ModelError(f"reference fit withheld: {exc}") from None


def _context_matrix(frame: pd.DataFrame) -> np.ndarray:
    missing = [c for c in REFERENCE_FEATURES if c not in frame.columns]
    if missing:
        raise ModelError(f"frame lacks Stage 5 context columns {missing}")
    return np.column_stack([pd.to_numeric(frame[c], errors="raise").to_numpy(dtype=float, na_value=np.nan)
                            for c in REFERENCE_FEATURES])


def fit_reference(frame: pd.DataFrame, y, c: float = REFERENCE_C):
    """The frozen reference (plan_stage5 pipeline) fitted on ``frame``'s STAGE5_CONTEXT columns."""
    with threadpool_limits(limits=THREADS):
        return _fit_reference(_context_matrix(frame), y, c)


def predict_reference(pipe, frame: pd.DataFrame) -> np.ndarray:
    """Clipped reference probabilities for ``frame``."""
    return _predict("reference", "reference", pipe, None, REFERENCE_FEATURES, _context_matrix(frame))


def _predict(kind, family, estimator, n_iter, features, x) -> np.ndarray:
    """Clipped raw probabilities; trees are truncated at ``n_iter`` (their selected iteration count)."""
    if kind == "tree" and family == "hgb":
        with threadpool_limits(limits=THREADS):
            p = _hgb_proba(estimator, x, n_iter)
    elif kind == "tree" and family == "lightgbm":
        p = estimator.predict(x, num_iteration=n_iter, num_threads=LIGHTGBM_FIXED["num_threads"])
    else:
        with threadpool_limits(limits=THREADS):
            if kind == "reference":
                p = estimator.predict_proba(_reference_design(x))[:, 1]
            elif kind == "logistic":
                p = estimator.predict_proba(_logistic_design(x, features)[0])[:, 1]
            else:
                raise ModelError(f"cannot predict kind={kind} family={family}")
    return clip(p)


def _run_fit(spec: dict, x, y, games, *, mode: str, n_iter=None, evals=None) -> dict:
    """One fit on design columns ``spec['design']``.

    mode ``select``: early stopping on the game holdout of these rows; only n* and the selection record are kept.
    ``select_refit``: select n* the same way, then refit on every row for exactly n* iterations (the tuning score,
    learning-curve subsets, the Stage 4 preview refits). ``fit``: a fixed ``n_iter`` (trees) or the
    logistic/reference fit.
    """
    kind, family, params = spec["kind"], spec["family"], spec["params"]
    design = tuple(spec.get("design") or design_features(kind, spec["features"]))
    y = np.asarray(y)
    _two_classes(y)
    out = {"mode": mode, "rows": int(len(y)), "games": int(len(np.unique(games)))}
    start = time.perf_counter()
    estimator = None
    if kind == "tree" and mode in ("select", "select_refit"):
        selected = early_stop(family, params, design, x, y, games)
        estimator, n_iter = selected.pop("estimator"), selected["best_iter"]
        out["early_stop"] = selected
        if mode == "select":
            estimator = None
        else:
            estimator, _, _ = _tree_fit(family, params, design, x, y, n_iter=n_iter)
    elif mode != "fit":
        raise ModelError(f"mode {mode} needs a tree")
    elif kind == "tree":
        estimator, _, _ = _tree_fit(family, params, design, x, y, n_iter=n_iter)
    else:
        with threadpool_limits(limits=THREADS):
            if kind == "logistic":
                estimator = _fit_logistic(x, y, design, params["C"])
            elif kind == "reference":
                estimator = _fit_reference(x, y, params["C"])
            else:
                raise ModelError(f"kind {kind} is not fitted here")
    out.update(estimator=estimator, n_iter=int(n_iter) if kind == "tree" else None,
               fit_seconds=round(time.perf_counter() - start, 3))
    out["predictions"] = ({} if estimator is None else
                          {label: _predict(kind, family, estimator, out["n_iter"], design, xe)
                           for label, xe in (evals or {}).items()})
    return out


# --- calibration and thresholds ---------------------------------------------------------------------

def calibration_decision(y, p, era, *, development: bool = False) -> dict:
    """The declared calibration decision (spec section 7) on 2023-24 of the chosen tuning refit.

    (a, c, b) = ``foul_spec.calibration_fit(y, p, era_2024b)``; Platt iff ``foul_spec.needs_platt(b)``, with map
    (a, b) (c is never applied). ``plan_stage5.calibration_slope`` and ``calibration_intercept`` of the same rows are
    reported next to it and decide nothing. ``development``: on the development split the evaluation season has a
    constant ``era_2024b`` (c is not identified), so the dev code path fits a + b logit(p) instead, labelled.
    """
    y, q, era = np.asarray(y, dtype=float), clip(p), np.asarray(era, dtype=float)
    note = None
    try:
        a, c, b = foul_spec.calibration_fit(y, q, era)
    except foul_spec.SpecError as exc:
        if not (development and "constant" in str(exc)):
            raise ModelError(f"calibration decision withheld: {exc}") from None
        a, b = plan_stage5.calibration_slope(y, q)
        c = None
        note = ("development split only: era_2024b is constant on the evaluation season, so the era term is "
                "omitted (a, b from y ~ a + b logit(p)); the declared rule needs both era values")
    slope_fit_intercept, slope = plan_stage5.calibration_slope(y, q)
    platt = foul_spec.needs_platt(float(b))
    return {"a": float(a), "c": None if c is None else float(c), "b": float(b), "band": list(CALIBRATION_BAND),
            "platt": bool(platt), "map": {"a": float(a), "b": float(b)} if platt else None,
            "method": "platt" if platt else "none",
            "plan_stage5": {"slope": float(slope), "slope_fit_intercept": float(slope_fit_intercept),
                            "intercept": float(plan_stage5.calibration_intercept(y, q))},
            "rule": "foul_spec.calibration_fit(y, p, era_2024b) -> (a, c, b); Platt iff needs_platt(b); map "
                    "platt_map(p, a, b); c never applied", "note": note}


def apply_calibration(p, platt_map) -> np.ndarray:
    """``foul_spec.platt_map(p, a, b)`` when ``platt_map`` is {'a', 'b'}; clipped identity for None."""
    if not platt_map:
        return clip(p)
    return foul_spec.platt_map(p, float(platt_map["a"]), float(platt_map["b"]))


def max_f1_threshold(y, p) -> dict:
    """Threshold maximizing F1 (predict 1 when p >= threshold); ties -> smallest threshold (``foul_eval``)."""
    y = np.asarray(y)
    _two_classes(y)
    return {**foul_eval.threshold_max_f1(y, clip(p)), "rule": THRESHOLD_RULE}


def oof_threshold(y, p_raw, platt_map) -> dict:
    """The classification threshold (``THRESHOLD_RULE``): max F1 of the main model's out-of-fold predictions with
    the frozen Platt map applied when recalibration was chosen."""
    mapped = apply_calibration(p_raw, platt_map)
    return {**max_f1_threshold(y, mapped), "platt_map": platt_map, "note": OOF_SELECTION_NOTE}


# --- fitted models and persistence ----------------------------------------------------------------

@dataclass
class FittedModel:
    """A frozen model: estimator plus everything needed to reproduce and audit it."""
    name: str
    kind: str
    family: str
    params: dict
    features: tuple
    target: str
    n_iter: int | None
    estimator: object
    calibration: dict | None
    train: dict
    iterations: dict
    model_version: str = MODEL_VERSION

    @property
    def design(self) -> tuple:
        """Columns the estimator was fitted on (trees: prev_end as its indicator columns)."""
        return design_features(self.kind, self.features)

    def sidecar(self) -> dict:
        """Model metadata; deterministic for the same model, code and installed libraries (no wall-clock value and no
        process runtime state: Stage 4 audit P1)."""
        versions = library_versions()
        if self.family == "lightgbm" and "lightgbm" not in versions:
            versions["lightgbm"] = _lightgbm().__version__
        return {"model_version": self.model_version, "name": self.name, "kind": self.kind, "family": self.family,
                "params": self.params, "features": list(self.features), "design": list(self.design),
                "features_sha256": hashlib.sha256("\n".join(self.features).encode()).hexdigest(),
                "target": self.target, "n_iter": self.n_iter, "iterations": self.iterations,
                "calibration": self.calibration, "train": self.train,
                "seeds": {"SEED": SEED, "early_stopping_holdout": foul_spec.stream("early_stopping_holdout")},
                "threads": model_thread_record(), "library_versions": versions,
                "module_sha256": module_hashes(), "specification_sha256": specification_sha256()}


def model_stem(name: str) -> str:
    return name.replace(":", "__")


def save_model(model: FittedModel, directory) -> dict:
    """Write ``<stem>.pkl`` (``canonical_pickle``: byte-reproducible for the same content) and its ``<stem>.json``
    sidecar (sha256 of the exact pickle bytes); never overwrites."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    stem = model_stem(model.name)
    data = canonical_pickle(model)
    digest = hashlib.sha256(data).hexdigest()
    with open(directory / f"{stem}.pkl", "xb") as stream:
        stream.write(data)
    sidecar = {**model.sidecar(), "pickle_file": f"{stem}.pkl", "pickle_sha256": digest, "pickle_bytes": len(data)}
    sidecar_name = stem + ".json"
    _write_json(directory / sidecar_name, sidecar)
    return {"name": model.name, "file": f"{stem}.pkl", "sha256": digest, "bytes": len(data),
            "sidecar": sidecar_name, "sidecar_sha256": _sha_file(directory / sidecar_name)}


def load_model(path) -> FittedModel:
    """Load a model after checking its bytes against the sidecar sha256 (fails closed otherwise)."""
    path = Path(path)
    sidecar_path = path.with_suffix(".json")
    meta = json.loads(sidecar_path.read_text(encoding="utf-8"))
    data = (sidecar_path.parent / meta["pickle_file"]).read_bytes()
    if len(data) != meta["pickle_bytes"] or hashlib.sha256(data).hexdigest() != meta["pickle_sha256"]:
        raise ModelError(f"{meta['pickle_file']} does not match its sidecar sha256")
    if meta.get("family") == "lightgbm":
        _lightgbm()
    model = pickle.loads(data)  # trusted: bytes verified against the sidecar written by save_model
    if (not isinstance(model, FittedModel) or model.name != meta["name"] or list(model.features) != meta["features"]
            or model.n_iter != meta["n_iter"] or model.calibration != meta["calibration"]):
        raise ModelError(f"{meta['pickle_file']} disagrees with its sidecar")
    return model


# --- parallel execution -----------------------------------------------------------------------------

_STORE_CACHE: dict = {}


def _stored(store: str, name: str) -> np.ndarray:
    key = (store, name)
    if key not in _STORE_CACHE:
        _STORE_CACHE[key] = np.load(Path(store) / f"{name}.npy", mmap_mode="r", allow_pickle=False)
    return _STORE_CACHE[key]


def _take(x, rows, cols) -> np.ndarray:
    x = np.asarray(x)
    return np.ascontiguousarray(x[:, cols] if rows is None else x[np.ix_(np.asarray(rows), cols)])


def _execute(job: dict, get) -> dict:
    """Run one job against arrays from ``get(name)``: part arrays ``<part>.X`` / ``<part>.games``."""
    spec = job["spec"]
    design = design_features(spec["kind"], spec["features"])
    cols = column_indices(design)
    rows = get(job["rows"]) if job.get("rows") else None
    x = _take(get(f"{job['part']}.X"), rows, cols)
    games = np.asarray(get(f"{job['part']}.games"))
    games = games if rows is None else games[np.asarray(rows)]
    evals = {label: _take(get(f"{part}.X"), get(r) if r else None, cols) for label, part, r in job.get("evals", ())}
    try:
        result = _run_fit({**spec, "design": design}, x, job["y"], games, mode=job["mode"], n_iter=job.get("n_iter"),
                          evals=evals)
    except ModelError as exc:
        if not job.get("withhold_on_error"):
            raise
        return {"withheld": f"{exc}"}  # a fit that cannot be completed is recorded as withheld, never imputed
    if not job.get("keep_model", True):
        result.pop("estimator", None)
    return result


def _pool_execute(store: str, job: dict) -> dict:
    return _execute(job, functools.partial(_stored, store))


class _Executor:
    """Runs fit jobs in-process (workers == 1) or in a guarded process pool over memory-mapped arrays.

    Only feature matrices, game ids and row indices are written to the work directory; targets travel inside each
    job (in memory) and are never written to disk here. Results never depend on the pool size.
    """

    def __init__(self, workers: int, work_dir=None):
        if type(workers) is not int or workers < 1:
            raise ModelError("workers must be a positive integer")
        self.workers, self.local, self.store = workers, {}, None
        if workers > 1:
            if work_dir is None:
                raise ModelError("parallel fits need a work directory")
            self.store = Path(work_dir)
            self.store.mkdir(parents=True, exist_ok=False)

    def put(self, name: str, array) -> None:
        array = np.asarray(array)
        if self.store is None:
            self.local[name] = array
        else:
            np.save(self.store / f"{name}.npy", array, allow_pickle=False)

    def run(self, jobs, followup=None) -> dict:
        """Run ``jobs``; ``followup(job, result)`` may mutate the result and return further jobs."""
        results = {}

        def finish(job, result):
            results[job["id"]] = result
            return list(followup(job, result) or ()) if followup else []

        if self.store is None:
            queue = list(jobs)
            while queue:
                job = queue.pop(0)
                queue.extend(finish(job, _execute(job, self.local.__getitem__)))
            return results
        pool = ProcessPoolExecutor(max_workers=self.workers, initializer=foul_guard.install)
        try:
            store = str(self.store)
            pending = {pool.submit(foul_guard.call_guarded, _pool_execute, store, job): job for job in jobs}
            while pending:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    job = pending.pop(future)
                    for nxt in finish(job, future.result()):
                        pending[pool.submit(foul_guard.call_guarded, _pool_execute, store, nxt)] = nxt
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        pool.shutdown(wait=True)
        return results

    def close(self) -> None:
        if self.store is not None and self.store.exists():
            shutil.rmtree(self.store)
        for key in [k for k in _STORE_CACHE if self.store is not None and k[0] == str(self.store)]:
            del _STORE_CACHE[key]


def default_workers() -> int:
    """Process-pool size: as many 8-thread fits as the machine has cores for (at least 1)."""
    return max(1, (os.cpu_count() or 1) // THREADS)


# --- configuration grids and tuning --------------------------------------------------------------

def grid_configs(grids) -> list[dict]:
    """[{config_id, family, grid_index, params}] in declared family order and ``foul_spec.grid_configurations``
    order (itertools.product over each grid's keys as listed)."""
    out = []
    for family, grid in grids.items():
        if family not in TREE_FAMILIES:
            raise ModelError(f"unknown tree family {family!r}")
        for i, values in enumerate(itertools.product(*grid.values())):
            out.append({"config_id": f"{family}-{i:03d}", "family": family, "grid_index": i,
                        "params": dict(zip(grid, values))})
    return out


def logistic_configs(c_grid=LOGISTIC_C_GRID) -> list[dict]:
    return [{"config_id": f"logistic-{i:03d}", "family": "logistic", "grid_index": i, "params": {"C": float(c)}}
            for i, c in enumerate(c_grid)]


def _config_spec(config: dict, features=None) -> dict:
    if config["family"] == "logistic":
        return {"kind": "logistic", "family": "logistic", "params": dict(config["params"]),
                "features": tuple(features or LOGISTIC_FEATURES)}
    return {"kind": "tree", "family": config["family"], "params": dict(config["params"]),
            "features": tuple(features or MAIN_FEATURES)}


REFERENCE_SPEC = {"kind": "reference", "family": "reference", "params": {"C": REFERENCE_C},
                  "features": REFERENCE_FEATURES}


def select_configs(log) -> dict:
    """Spec section 7 selection: the lowest tuning score over every tree configuration (exact ties -> HGB, then
    grid order); each family's best (lowest score, first in grid order on ties); the logistic C with the lowest
    score (first value on ties; withheld fits never chosen)."""
    best = {}
    for entry in log:
        family = entry["family"]
        if family not in FAMILIES or entry.get("withheld"):
            continue
        key = (entry["tune_logloss"], entry["grid_index"])
        if family not in best or key < (best[family]["tune_logloss"], best[family]["grid_index"]):
            best[family] = entry
    trees = [best[f] for f in TREE_FAMILIES if f in best]
    if not trees:
        raise ModelError("no tree configuration was tuned")
    main = min(trees, key=lambda e: (e["tune_logloss"], TREE_FAMILIES.index(e["family"]), e["grid_index"]))
    return {"main": main, **{f"{f}_best": best.get(f) for f in TREE_FAMILIES}, "logistic_best": best.get("logistic")}


def _summary_entry(entry: dict) -> dict | None:
    if entry is None:
        return None
    keys = ("config_id", "family", "grid_index", "params", "best_iter", "holdout_logloss", "tune_logloss", "mcfadden",
            "auc", "pr_auc")
    return {k: entry.get(k) for k in keys}


def grid_edges(config: dict, grids) -> dict:
    """Parameters of ``config`` at the lowest or highest value of a declared grid axis with more than one value."""
    grid = grids.get(config["family"]) or {}
    out = {}
    for key, values in grid.items():
        values = list(values)
        if len(values) > 1 and config["params"].get(key) in (min(values), max(values)):
            out[key] = "lowest" if config["params"][key] == min(values) else "highest"
    return out


def pr_curve_summary(y, p) -> dict:
    """Average precision and the precision-recall curve at ``PR_CURVE_POINTS`` quantile thresholds of p."""
    y, p = np.asarray(y), clip(p)
    cuts = np.unique(np.quantile(p, np.linspace(0, 1, PR_CURVE_POINTS), method="lower"))
    rows = []
    for t in cuts:
        predicted = p >= t
        tp = int(np.sum(predicted & (y == 1)))
        rows.append({"threshold": float(t), "precision": tp / int(predicted.sum()) if predicted.any() else None,
                     "recall": tp / int((y == 1).sum())})
    return {"average_precision": foul_eval.pr_auc(y, p), "prevalence": float(np.mean(y)), "points": rows,
            "undeclared_descriptive": {"keys": ["points"], "note": f"precision-recall curve at {PR_CURVE_POINTS} "
                                       "quantile thresholds; fixed in code, not declared by the specification "
                                       "(Stage 4 tuning-fold preview, descriptive only)"}}


def _era(data: Data) -> np.ndarray:
    return pd.to_numeric(data.frame["era_2024b"], errors="raise").to_numpy(dtype=float)


def tune(train: Data, tune_eval: Data, family_grids=None, *, target: str = PRIMARY_TARGET, workers: int = 1,
         work_dir=None, c_grid=LOGISTIC_C_GRID, development: bool = False) -> dict:
    """Every configuration on the tuning fold; the log, the selection, the calibration decision and the tuning
    refits of the chosen configuration and each family's best.

    ``train`` = tuning-fold training rows, ``tune_eval`` = the tuning evaluation rows (both with targets). Trees:
    n* by early stopping on the declared game holdout of ``train``; tuning score = ``tune_eval`` log loss of a refit
    on all ``train`` rows for exactly n* iterations (``TUNING_PROTOCOL``). Logistic: one fit per C on all ``train``
    rows; a nonconverged C is recorded as withheld.
    """
    grids = DECLARED_GRIDS if family_grids is None else family_grids
    configs = grid_configs(grids)
    logistic = logistic_configs(c_grid)
    if any(c["family"] == "lightgbm" for c in configs):
        _lightgbm()  # LightGBM missing: the tuning is withheld, never reduced to one family
    y_train, y_eval = train.y(target), tune_eval.y(target)
    guard = foul_lock.summarize_guard(sorted({*train.part.seasons, *tune_eval.part.seasons}))
    base = float(y_train.mean())
    base_loss = mean_log_loss(y_eval, np.full(len(y_eval), base))
    executor = _Executor(workers, work_dir)
    kept, log, logistic_p = {}, {}, {}
    try:
        executor.put("tune_train.X", train.matrix())
        executor.put("tune_train.games", train.games)
        executor.put("tune_eval.X", tune_eval.matrix())
        executor.put("tune_eval.games", tune_eval.games)
        jobs = []
        for config in [{"config_id": "reference", "family": "reference", "grid_index": 0,
                        "params": dict(REFERENCE_SPEC["params"])}, *configs, *logistic]:
            spec = REFERENCE_SPEC if config["family"] == "reference" else _config_spec(config)
            jobs.append({"id": config["config_id"], "config": config, "spec": spec, "part": "tune_train",
                         "rows": None, "y": y_train, "mode": "select_refit" if spec["kind"] == "tree" else "fit",
                         "evals": [("tune_eval", "tune_eval", None)], "withhold_on_error": spec["kind"] == "logistic"})
        # Scheduling order only (results do not depend on it): slow learning rates first.
        jobs.sort(key=lambda j: (j["spec"]["kind"] != "tree", j["config"]["params"].get("learning_rate", 0.0)))

        def followup(job, result):
            config = job["config"]
            if "withheld" in result:
                log[config["config_id"]] = {**config, "withheld": result["withheld"]}
                return ()
            p = result.pop("predictions")["tune_eval"]
            es = result.get("early_stop") or {}
            loss = mean_log_loss(y_eval, p)
            entry = {**config, "best_iter": result.get("n_iter"), "holdout_logloss": es.get("holdout_logloss"),
                     "early_stop": es or None, "tune_logloss": loss, "mcfadden": 1.0 - loss / base_loss,
                     "auc": foul_eval.roc_auc(y_eval, p), "pr_auc": foul_eval.pr_auc(y_eval, p),
                     "fit_seconds": result["fit_seconds"],
                     "rows": {"train": result["rows"], "train_games": result["games"], "evaluate": int(len(y_eval))}}
            log[config["config_id"]] = entry
            family = config["family"]
            if family == "logistic":
                logistic_p[config["config_id"]] = p
            key = (loss, config["grid_index"])
            if family not in kept or key < kept[family][0]:
                kept[family] = (key, result.pop("estimator"), p, job["spec"], result["rows"], result["games"])
            else:
                result.pop("estimator", None)
            return ()

        executor.run(jobs, followup)
    finally:
        executor.close()
    if log["reference"].get("withheld"):
        raise ModelError(f"the reference tuning fit was withheld: {log['reference']['withheld']}")
    ordered = [log["reference"], *(log[c["config_id"]] for c in configs), *(log[c["config_id"]] for c in logistic)]
    chosen = select_configs(ordered)
    main_family = chosen["main"]["family"]
    if kept[main_family][0][1] != chosen["main"]["grid_index"]:
        raise ModelError("the kept tuning refit is not the selected configuration")  # pragma: no cover
    calibration = calibration_decision(y_eval, kept[main_family][2], _era(tune_eval), development=development)
    logistic_best = _summary_entry(chosen["logistic_best"])
    if logistic_best is not None:
        logistic_best["grid_edges"] = grid_edges(chosen["logistic_best"], {"logistic": {"C": list(c_grid)}})
    main_summary = {**_summary_entry(chosen["main"]), "grid_edges": grid_edges(chosen["main"], grids)}
    selection = {
        "model_version": MODEL_VERSION, "target": target, "train_seasons": list(train.part.seasons),
        "evaluate_seasons": list(tune_eval.part.seasons), "game_types": list(train.part.game_types),
        "main": main_summary, **{f"{f}_best": _summary_entry(chosen[f"{f}_best"]) for f in TREE_FAMILIES},
        "logistic_best": logistic_best, "logistic_grid": [_summary_entry(log[c["config_id"]]) if not
                                                          log[c["config_id"]].get("withheld") else
                                                          {**c, "withheld": log[c["config_id"]]["withheld"]}
                                                          for c in logistic],
        "reference": _summary_entry(log["reference"]),
        "calibration": {**calibration, "fitted_on": "the chosen configuration's tuning refit (all tuning-fold "
                                                     "training rows, n* iterations) on the tuning evaluation season"},
        "base_rate": base, "base_rate_source": "pooled tuning-fold training rows",
        "grids": {f: {k: list(v) for k, v in g.items()} for f, g in grids.items()},
        "logistic_c_grid": list(c_grid), "protocol": TUNING_PROTOCOL,
    }
    predictions = tune_eval.frame[list(ROW_KEYS)].copy()
    models = {}
    for label, family in (("reference", "reference"), *((f"{f}_best", f) for f in FAMILIES)):
        if family not in kept:
            continue
        _, estimator, p, spec, rows, games = kept[family]
        entry = chosen[label] if label != "reference" else log["reference"]
        info = {**train.info(), "fit_rows": rows, "fit_games": games,
                "note": "tuning refit on all tuning-fold training rows"}
        name = label if label != "logistic_best" else "logistic_all"
        models[label] = FittedModel(name, spec["kind"], spec["family"], dict(spec["params"]), tuple(spec["features"]),
                                    target, entry.get("best_iter"), estimator, None, info,
                                    {"protocol": "tuning_fold", "source": "tune", "early_stop": entry.get("early_stop")})
        predictions[label] = p
    for config in logistic:
        if config["config_id"] in logistic_p:
            predictions[f"logistic:C={config['params']['C']:g}"] = logistic_p[config["config_id"]]
    main_model = models[f"{main_family}_best"]
    models["main"] = FittedModel("main", main_model.kind, main_model.family, main_model.params, main_model.features,
                                 target, main_model.n_iter, main_model.estimator, calibration["map"], main_model.train,
                                 main_model.iterations)
    predictions["main@raw"] = predictions[f"{main_family}_best"]
    predictions["main"] = apply_calibration(predictions["main@raw"], calibration["map"])
    previews = {"pr_curves": {"main_tuning_refit_raw": pr_curve_summary(y_eval, predictions["main@raw"]),
                              "reference": pr_curve_summary(y_eval, predictions["reference"])},
                "label": "Stage 4 tuning-fold preview (descriptive): the tuning evaluation season; not held-out "
                         "evidence"}
    return {"log": ordered, "selection": selection, "predictions": predictions, "models": models,
            "previews": previews, "lock": guard.state}


# --- variants: resolution, fitting, prediction ------------------------------------------------------

def variant(name: str) -> Variant:
    if name not in VARIANTS:
        raise ModelError(f"unknown variant {name!r}")
    return VARIANTS[name]


def resolve(name: str, config: dict) -> dict:
    """Fit spec of a variant under a tuning ``config`` (the ``selection`` written by ``tune``)."""
    v = variant(name)
    if v.kind == "reference":
        return {**REFERENCE_SPEC, "target": v.target, "n_iter": None}
    if v.kind == "logistic":
        chosen = config.get("logistic_best")
        if not chosen:
            raise ModelError("the tuning selection has no logistic configuration (every C withheld?)")
        return {"kind": "logistic", "family": "logistic", "params": dict(chosen["params"]), "features": v.features,
                "target": v.target, "n_iter": None}
    if v.kind != "tree":
        raise ModelError(f"{name} is owned by {v.owner}")
    source = {"main": "main", "hgb": "hgb_best", "lightgbm": "lightgbm_best"}[v.family]
    chosen = config.get(source)
    if not chosen:
        raise ModelError(f"the tuning selection has no {source} configuration")
    n_iter = (config.get("iterations") or {}).get(name)
    if n_iter is None and v.iterations == "tuning":
        n_iter = chosen["best_iter"]
    calibration = None
    if v.calibrated:
        calibration = (config.get("calibration") or {}).get("map")
    return {"kind": "tree", "family": chosen["family"], "params": dict(chosen["params"]), "features": v.features,
            "target": v.target, "n_iter": n_iter, "config_id": chosen["config_id"], "calibration": calibration}


def _seqmodel():
    try:
        return importlib.import_module("whistle_research.foul_seqmodel")
    except ImportError as exc:
        raise ModelError("sequence variants are fitted by whistle_research.foul_seqmodel, which is not "
                         "available") from exc


def _subset_rows(v: Variant, games) -> np.ndarray:
    fraction, seed = v.subset
    return learning_curve_rows(games, fraction, seed)


def fit_variant(name: str, train: Data, config: dict, *, tune_train: Data | None = None,
                n_iter: int | None = None, **sequence_kwargs) -> FittedModel:
    """Fit one registered variant on ``train`` (rows with targets) in this process.

    ``tuning`` variants take n* from the selection; ``reselect`` variants take ``n_iter`` or
    ``config['iterations'][name]``, else select it by early stopping on ``tune_train`` (own columns and target).
    Learning-curve variants select it within their subset of ``train``. Sequence variants are delegated to
    ``foul_seqmodel.fit(name, train.frame, y, **sequence_kwargs)``.
    """
    v = variant(name)
    if v.kind == "sequence":
        return _seqmodel().fit(name, train.frame, train.y(v.target), **sequence_kwargs)
    if sequence_kwargs:
        raise ModelError(f"unexpected arguments for {name}: {sorted(sequence_kwargs)}")
    spec = resolve(name, config)
    design = design_features(spec["kind"], spec["features"])
    y, games, x_pool = train.y(v.target), train.games, train.matrix()
    cols = column_indices(design)
    iterations = {"protocol": v.iterations}
    mode, info = "fit", train.info()
    if v.iterations == "within_subset":
        rows = _subset_rows(v, games)
        y, games, x = y[rows], games[rows], _take(x_pool, rows, cols)
        info = train.take(rows, f"{train.part.name}[lc {v.subset[0]} seed {v.subset[1]}]").info()
        mode, iterations["source"] = "select_refit", "early stop within subset"
    else:
        x = _take(x_pool, None, cols)
        if v.kind == "tree":
            n_iter = n_iter if n_iter is not None else spec["n_iter"]
            iterations["source"] = "given" if n_iter is not None else "early stop on tune_train"
            if n_iter is None:
                if tune_train is None:
                    raise ModelError(f"{name} needs tune_train to re-select its iteration count")
                selected = _run_fit({**spec, "design": design}, _take(tune_train.matrix(), None, cols),
                                    tune_train.y(v.target), tune_train.games, mode="select")
                iterations.update(early_stop=selected["early_stop"], data=tune_train.info())
                n_iter = selected["early_stop"]["best_iter"]
    result = _run_fit({**spec, "design": design}, x, y, games, mode=mode, n_iter=n_iter)
    if "early_stop" in result:
        iterations["early_stop"] = result["early_stop"]
    return _fitted(name, spec, result, info, iterations)


def _fitted(name, spec, result, train_info, iterations) -> FittedModel:
    v = variant(name)
    calibration = spec.get("calibration") if v.calibrated else None
    return FittedModel(name, spec["kind"], spec["family"], dict(spec["params"]), tuple(spec["features"]), v.target,
                       result.get("n_iter"), result["estimator"], calibration, train_info, iterations)


def predict_variant(name: str, model, frame: pd.DataFrame, *, raw: bool = False, matrix=None,
                    store=None) -> np.ndarray:
    """Clipped probabilities of ``model`` on ``frame``: raw for every variant; the final main model's Platt map
    (if chosen) unless ``raw``. Sequence variants are delegated to ``foul_seqmodel.predict(model, frame, store)``."""
    v = variant(name)
    if v.kind == "sequence":
        return _seqmodel().predict(model, frame, store)
    if not isinstance(model, FittedModel) or model.name != name:
        raise ModelError(f"model is not the fitted {name}")
    x = pool_matrix(frame) if matrix is None else matrix
    if x.shape != (len(frame), len(POOL_COLUMNS)):
        raise ModelError("matrix does not match the frame")
    design = design_features(model.kind, model.features)
    p = _predict(model.kind, model.family, model.estimator, model.n_iter, design, _take(x, None, column_indices(design)))
    return p if raw or not model.calibration else apply_calibration(p, model.calibration)


# --- fit-all ---------------------------------------------------------------------------------------

WITHHOLDABLE_KINDS = ("logistic", "reference")  # spec 6 and 10F: nonconvergence withholds these fits


def default_variant_names() -> list[str]:
    return [v.name for v in VARIANTS.values() if v.kind != "sequence"]


def fit_all(selection: dict, train: Data, tune_train: Data | None, tune_eval: Data | None = None, *, names=None,
            workers: int = 1, work_dir=None, oof: bool = True, on_model=None, tuning_curve: bool = True) -> dict:
    """Fit every requested variant (default: all but the sequence networks), the out-of-fold predictions, the
    threshold and the tuning-fold learning curve.

    ``reselect`` variants select n* on ``tune_train`` (declared holdout, own columns and target); ``preview``
    variants (A's drop-group refits) are also refit on all ``tune_train`` rows for that n* and scored on
    ``tune_eval`` (``tuning_predictions``, raw; Stage 4 preview). ``tuning_curve``: subsets of ``tune_train``
    (``LEARNING_CURVE_RULE``) scored on ``tune_eval``. ``on_model(model)`` receives each fitted model as it completes
    (e.g. ``save_model``); models are then not kept in memory. Returns {models, iterations, oof (frame), threshold,
    tuning_predictions, tuning_curve, skipped}.
    """
    names = list(names) if names is not None else default_variant_names()
    skipped = {n: f"owned by {variant(n).owner}" for n in names if variant(n).kind == "sequence"}
    names = [n for n in names if n not in skipped]
    # Spec 6 and 10F: a logistic or reference fit that does not converge is withheld (recorded, never imputed); every
    # other failure stops the fit.
    withheld, oof_withheld, specs = {}, {}, {}
    for n in names:
        try:
            specs[n] = resolve(n, selection)
        except ModelError as exc:
            if variant(n).kind not in WITHHOLDABLE_KINDS:
                raise
            withheld[n] = f"{exc}"
    names = [n for n in names if n not in withheld]
    select = [n for n in names if specs[n]["kind"] == "tree" and variant(n).iterations == "reselect"
              and specs[n]["n_iter"] is None]
    if (select or tuning_curve) and (tune_train is None or tune_eval is None):
        raise ModelError(f"{select or 'the tuning-fold learning curve'} need the tuning-fold training and "
                         "evaluation rows")
    oof_names = [n for n in names if variant(n).oof] if oof else []
    folds = game_folds(train.games) if oof_names else None
    executor = _Executor(workers, work_dir)
    models, iterations = {}, {}
    oof_raw = {n: np.full(len(train.frame), np.nan) for n in oof_names}
    tuning_predictions = None if tune_eval is None else tune_eval.frame[list(ROW_KEYS)].copy()
    curve_points = []
    train_info = train.info()
    try:
        executor.put("train.X", train.matrix())
        executor.put("train.games", train.games)
        if select or tuning_curve:
            executor.put("tune_train.X", tune_train.matrix())
            executor.put("tune_train.games", tune_train.games)
            executor.put("tune_eval.X", tune_eval.matrix())
        for k in range(OOF_FOLDS if oof_names else 0):
            executor.put(f"rows.oof{k}.fit", np.flatnonzero(folds != k))
            executor.put(f"rows.oof{k}.eval", np.flatnonzero(folds == k))
        subset_rows = {}
        for n in names:
            if variant(n).iterations == "within_subset":
                subset_rows[n] = _subset_rows(variant(n), train.games)
                executor.put(f"rows.{model_stem(n)}", subset_rows[n])
        curve_rows = {}
        if tuning_curve:
            for fraction in LC_FRACTIONS:
                for seed in LC_SEEDS:
                    curve_rows[(fraction, seed)] = learning_curve_rows(tune_train.games, fraction, seed)
                    executor.put(f"rows.tuning_lc.{fraction}.{seed}", curve_rows[(fraction, seed)])

        def final_jobs(n, n_iter):
            spec, v = specs[n], variant(n)
            withhold = v.kind in WITHHOLDABLE_KINDS
            jobs = [{"id": f"fit:{n}", "type": "fit", "name": n, "spec": spec, "part": "train", "rows": None,
                     "y": train.y(v.target), "mode": "fit", "n_iter": n_iter, "withhold_on_error": withhold}]
            for k in range(OOF_FOLDS if n in oof_names else 0):
                jobs.append({"id": f"oof:{n}:{k}", "type": "oof", "name": n, "fold": k, "spec": spec, "part": "train",
                             "rows": f"rows.oof{k}.fit", "y": train.y(v.target)[folds != k], "mode": "fit",
                             "n_iter": n_iter, "evals": [("oof", "train", f"rows.oof{k}.eval")],
                             "keep_model": False, "withhold_on_error": withhold})
            return jobs

        jobs = []
        for n in names:
            spec, v = specs[n], variant(n)
            if n in select:
                jobs.append({"id": f"select:{n}", "type": "select", "name": n, "spec": spec, "part": "tune_train",
                             "rows": None, "y": tune_train.y(v.target),
                             "mode": "select_refit" if v.preview else "select",
                             "evals": [("tune_eval", "tune_eval", None)] if v.preview else [], "keep_model": False})
            elif v.iterations == "within_subset":
                jobs.append({"id": f"fit:{n}", "type": "fit", "name": n, "spec": spec, "part": "train",
                             "rows": f"rows.{model_stem(n)}", "y": train.y(v.target)[subset_rows[n]],
                             "mode": "select_refit"})
            else:
                source = "tuning selection" if spec["kind"] == "tree" else "none"
                iterations[n] = {"protocol": v.iterations, "source": source, "best_iter": spec["n_iter"]}
                jobs.extend(final_jobs(n, spec["n_iter"]))
        if tuning_curve:
            main_spec = resolve("main", selection)
            for (fraction, seed), rows in curve_rows.items():
                jobs.append({"id": f"tuning_lc:{fraction}:{seed}", "type": "tuning_lc", "name": "main",
                             "fraction": fraction, "seed": seed, "spec": main_spec, "part": "tune_train",
                             "rows": f"rows.tuning_lc.{fraction}.{seed}", "y": tune_train.y(PRIMARY_TARGET)[rows],
                             "mode": "select_refit", "withhold_on_error": True,
                             "evals": [("tune_eval", "tune_eval", None)], "keep_model": False})

        def followup(job, result):
            n = job["name"]
            if job["type"] == "select":
                best = result["early_stop"]["best_iter"]
                iterations[n] = {"protocol": "reselect", "source": "early stop on tune_train", "best_iter": best,
                                 "early_stop": result["early_stop"],
                                 "data": {"part": tune_train.part.name, "seasons": list(tune_train.part.seasons)}}
                if variant(n).preview:
                    tuning_predictions[n] = result.pop("predictions")["tune_eval"]
                return final_jobs(n, best)
            if job["type"] == "tuning_lc":
                rows = curve_rows[(job["fraction"], job["seed"])]
                point = {"fraction": job["fraction"], "seed": job["seed"], "n": int(len(rows)),
                         "games": int(len(np.unique(tune_train.games[rows])))}
                if "withheld" in result:
                    point["withheld"] = result["withheld"]
                else:
                    p = result.pop("predictions")["tune_eval"]
                    point.update(best_iter=result["early_stop"]["best_iter"],
                                 log_loss=mean_log_loss(tune_eval.y(PRIMARY_TARGET), p))
                curve_points.append(point)
                return ()
            if job["type"] == "oof":
                if "withheld" in result:
                    oof_withheld.setdefault(n, f"fold {job['fold']}: {result['withheld']}")
                    return ()
                oof_raw[n][np.flatnonzero(folds == job["fold"])] = result.pop("predictions")["oof"]
                return ()
            if "withheld" in result:  # final logistic or reference fit did not converge
                withheld[n] = result["withheld"]
                return ()
            info = train_info
            record = iterations.get(n, {"protocol": variant(n).iterations})
            if "early_stop" in result:
                record = {"protocol": "within_subset", "source": "early stop within subset",
                          "best_iter": result["early_stop"]["best_iter"], "early_stop": result["early_stop"]}
                iterations[n] = record
                v = variant(n)
                info = train.take(subset_rows[n], f"{train.part.name}[lc {v.subset[0]} seed {v.subset[1]}]").info()
            model = _fitted(n, specs[n], result, info, record)
            result.pop("estimator", None)
            if on_model is not None:
                on_model(model)
            else:
                models[n] = model
            return ()

        executor.run(jobs, followup)
    finally:
        executor.close()
    out = {"models": models, "iterations": {n: iterations[n] for n in names if n in iterations}, "skipped": skipped,
           "oof": None, "threshold": None, "tuning_predictions": tuning_predictions, "tuning_curve": None,
           "withheld": withheld, "oof_withheld": oof_withheld}
    if tuning_curve:
        foul_lock.summarize_guard(list(tune_eval.part.seasons))
        y_eval = tune_eval.y(PRIMARY_TARGET)
        base = float(tune_train.y(PRIMARY_TARGET).mean())
        base_loss = mean_log_loss(y_eval, np.full(len(y_eval), base))
        points = sorted(curve_points, key=lambda r: (r["fraction"], r["seed"]))
        for point in points:
            if "log_loss" in point:
                point["skill"] = 1.0 - point["log_loss"] / base_loss
        out["tuning_curve"] = {"label": "tuning fold (Stage 4 preview): subsets of the tuning-fold training games "
                                        "scored on the tuning evaluation season; not held-out evidence",
                               "rule": LEARNING_CURVE_RULE, "train_seasons": list(tune_train.part.seasons),
                               "evaluate_seasons": list(tune_eval.part.seasons), "base_rate": base,
                               "base_rate_source": "pooled y_any rate of all tuning-fold training rows",
                               "note": "at fraction 1.0 every seed draws the same games, so the three models "
                                       "coincide", "points": points}
    if oof_names:
        complete = [n for n in oof_names if n not in oof_withheld]
        if any(np.isnan(oof_raw[n]).any() for n in complete):
            raise ModelError("out-of-fold predictions are incomplete")
        frame = train.frame[list(ROW_KEYS)].copy()
        frame["oof_fold"] = folds
        for n in complete:
            frame[n] = clip(oof_raw[n])
        if "main" in oof_names:
            platt_map = (selection.get("calibration") or {}).get("map")
            frame["main@calibrated"] = apply_calibration(oof_raw["main"], platt_map)
            foul_lock.summarize_guard(list(train.part.seasons))
            out["threshold"] = {**oof_threshold(train.y(PRIMARY_TARGET), oof_raw["main"], platt_map),
                                "seasons": list(train.part.seasons), "folds": OOF_FOLDS,
                                "fold_stream": foul_spec.stream("oof_folds")}
        frame.attrs["note"] = OOF_SELECTION_NOTE
        out["oof"] = frame
    return out


# --- Stage 4 tuning-fold previews -------------------------------------------------------------------

PREVIEW_LABEL = ("Stage 4 tuning-fold preview (foul_spec.stage4_previews): results on the tuning evaluation season; "
                 "they select the configuration under the declared rules and preview rankings; they are not "
                 "held-out evidence (it is a training season of the final model) and cannot change the A-P list, the "
                 "selection rules, the calibration rule or any constant")


def _family_row(y, p, base_loss, plan, p_ref) -> dict:
    loss = mean_log_loss(y, p)
    delta = foul_eval.paired_log_loss(y, clip(p), clip(p_ref), None, plan.season_index, plan=plan,
                                      levels=(foul_spec.CONFIDENCE,))
    return {"log_loss": loss, "mcfadden": 1.0 - loss / base_loss, "roc_auc": foul_eval.roc_auc(y, clip(p)),
            "pr_auc": foul_eval.pr_auc(y, clip(p)), "delta_vs_reference": delta["estimate"],
            "delta_vs_reference_interval_95": delta["interval_95"], "delta_vs_reference_p_value": delta["p_value"]}


def stage4_previews(selection: dict, tune_log: list, tuning_dir: Path, tuning_receipt: dict, tune_train: Data,
                    tune_eval: Data, fit_tuning_predictions: pd.DataFrame | None, tuning_curve: dict | None,
                    sequence_tuning: list | None = None) -> dict:
    """The Stage 4 tuning-fold previews (spec section 10, ``foul_spec.stage4_previews``): the selection table, the
    calibration decision, the family comparison on the tuning evaluation season (reference, main raw and
    calibrated, best HGB, best LightGBM, the logistic for each C and the networks with their search tables; paired
    delta log loss vs the reference with 95% intervals from ``stream("tuning_bootstrap")``), A's drop-group refits
    (same stream), C's permutation importance (``stream("permutation_importance", 0)``), M's tuning-fold points and
    the PR curves of the chosen tuning refit and the reference. Descriptive; they cannot change any selection."""
    from whistle_research import foul_analysis

    seasons = list(tune_eval.part.seasons)
    foul_lock.summarize_guard(sorted({*seasons, *tune_train.part.seasons}))
    y, games = tune_eval.y(PRIMARY_TARGET).astype(float), tune_eval.games
    base = float(tune_train.y(PRIMARY_TARGET).mean())
    base_loss = mean_log_loss(y, np.full(len(y), base))
    tuned = pd.read_pickle(tuning_dir / "tune_predictions.pkl")
    keys = tune_eval.frame[list(KEY)].reset_index(drop=True)
    if not keys.equals(tuned[list(KEY)].reset_index(drop=True)):
        raise ModelError("tuning predictions are not aligned with the tuning evaluation rows")
    plan = foul_eval.GameBootstrap(games, foul_eval.tuning_stream())
    p_ref = tuned["reference"].to_numpy()
    out = {"label": PREVIEW_LABEL, "train_seasons": list(tune_train.part.seasons), "evaluate_seasons": seasons,
           "base_rate": base, "bootstrap": plan.describe()}
    out["selection_table"] = {"configurations": [
        {k: e.get(k) for k in ("config_id", "family", "grid_index", "params", "best_iter", "holdout_logloss",
                               "tune_logloss", "withheld")} for e in tune_log if e["family"] in TREE_FAMILIES],
        "winner": selection["main"], "hgb_best": selection.get("hgb_best"),
        "lightgbm_best": selection.get("lightgbm_best")}
    out["calibration_decision"] = selection["calibration"]
    families = {"reference": p_ref, "main@raw": tuned["main@raw"].to_numpy(),
                "main@calibrated": tuned["main"].to_numpy()}
    for label in ("hgb_best", "lightgbm_best"):
        if label in tuned.columns:
            families[label] = tuned[label].to_numpy()
    for column in tuned.columns:
        if str(column).startswith("logistic:C="):
            families[str(column)] = tuned[column].to_numpy()
    rows = {name: _family_row(y, p, base_loss, plan, p_ref) for name, p in families.items()}
    for name, row in rows.items():
        if name.startswith("logistic:C="):
            row["note"] = "the all-feature logistic at this C (tuning-fold fit)"
    networks = {}
    for directory in sequence_tuning or ():
        receipt = json.loads((Path(directory) / "receipt.json").read_text(encoding="utf-8"))
        seq = pd.read_pickle(Path(directory) / "tuning_predictions.pkl")
        aligned = keys.merge(seq.assign(game_id=seq["game_id"].astype(str)), on=list(KEY), how="left",
                             validate="1:1")
        for network, result in receipt.get("results", {}).items():
            if network not in aligned.columns or aligned[network].isna().any():
                raise ModelError(f"sequence tuning predictions for {network} do not cover the evaluation rows")
            rows[network] = _family_row(y, aligned[network].to_numpy(), base_loss, plan, p_ref)
            networks[network] = {k: result.get(k) for k in ("chosen_key", "epochs", "chosen_tuning_log_loss",
                                                            "step_b_candidates", "runs", "smoke_limit_games")}
            if receipt.get("smoke_limit_games"):
                rows[network]["note"] = "smoke run on a game subsample; not a study result"
    out["family_comparison"] = {"rows": rows, "network_search": networks,
                                "probabilities": "raw for every family and network; main shown raw and calibrated "
                                                 "(the calibrated row is in-sample for the Platt fit)"}
    if fit_tuning_predictions is not None:
        dropped = {g: fit_tuning_predictions[f"drop:{g}"].to_numpy() for g in MAIN_GROUPS
                   if f"drop:{g}" in fit_tuning_predictions.columns}
        if len(dropped) == len(MAIN_GROUPS):
            out["A_drop_group"] = foul_analysis.drop_group_table(seasons, y, games, families["main@raw"], dropped,
                                                                 plan=plan)
    model = _tuning_model(tuning_dir, tuning_receipt, f"{selection['main']['family']}_best")
    design = list(model.design)
    pool = tune_eval.matrix()
    cols = column_indices(design)

    def predict(X):
        matrix = pool.copy()
        matrix[:, cols] = X.to_numpy(dtype=float)
        return predict_variant(model.name, model, tune_eval.frame, matrix=matrix, raw=True)

    frame = pd.concat([tune_eval.frame[[*KEY, "season"]].reset_index(drop=True),
                       pd.DataFrame(pool[:, cols], columns=design)], axis=1)
    out["C_permutation"] = foul_analysis.grouped_permutation_importance(
        seasons, predict, frame, design, y, k=0, expected_p=families["main@raw"])
    if tuning_curve is not None:
        fitted = [p for p in tuning_curve["points"] if "skill" in p]
        try:
            fit = foul_analysis.learning_curve(seasons, pd.DataFrame(fitted), k=0, label="tuning fold (Stage 4)")
        except (foul_analysis.AnalysisError, RuntimeError, ValueError, KeyError) as exc:
            fit = {"withheld": f"{type(exc).__name__}: {exc}"}
        out["M_learning_curve"] = {**tuning_curve, "fit": fit,
                                   "withheld_points": len(tuning_curve["points"]) - len(fitted)}
    out["pr_curves"] = json.loads((tuning_dir / "previews.json").read_text(encoding="utf-8"))["pr_curves"]
    return out


# --- CLI ---------------------------------------------------------------------------------------------

def _grids(name: str, families, split: Split) -> OrderedDict:
    base = DECLARED_GRIDS if name == "declared" else SMOKE_GRIDS
    if name != "declared" and split.name != "dev":
        raise ModelError("smoke grids are development-only")
    families = list(families or base)
    if split.name == "real" and (name != "declared" or set(families) != set(TREE_FAMILIES)):
        raise ModelError("the real split tunes exactly the declared grids of both families")
    return OrderedDict((f, base[f]) for f in base if f in families)


def _receipt(kind: str, split: Split, source: dict, started: float, modules_before: dict, extra: dict) -> dict:
    changed = sorted(n for n, h in module_hashes().items() if modules_before.get(n) != h)
    if changed:
        raise ModelError(f"modules changed during the run: {changed}")
    return {"schema": f"{MODEL_VERSION}/{kind}", "ok": True, "split": split.as_dict(), "source": source,
            "spec_id": foul_spec.SPEC_ID, "specification_sha256": specification_sha256(),
            "module_sha256": modules_before, "environment": library_versions(), "threads": thread_record(),
            "lock_access": foul_lock.access_log(), "seconds": round(time.perf_counter() - started, 1), **extra}


def _new_output(path) -> Path:
    output = Path(path)
    output.mkdir(parents=True, exist_ok=False)
    return output


def cmd_tune(args) -> dict:
    split, started, modules_before = SPLITS[args.split], time.perf_counter(), module_hashes()
    grids = _grids(args.grid, args.families, split)
    c_grid = LOGISTIC_C_GRID if args.grid == "declared" else SMOKE_LOGISTIC_C
    source = verify_features_dir(args.features)
    output = _new_output(args.output)
    train = load_data(args.features, args.targets, split.part("tune_train"), targets=(PRIMARY_TARGET,))
    evaluate = load_data(args.features, args.targets, split.part("tune_eval"), targets=(PRIMARY_TARGET,))
    result = tune(train, evaluate, grids, workers=args.workers, work_dir=output / "_work", c_grid=c_grid,
                  development=split.name == "dev")
    _write_json(output / "tuning_log.json", result["log"])
    selection = {**result["selection"], "split": split.name,
                 "features_manifest_sha256": source["features_manifest_sha256"]}
    _write_json(output / "selection.json", selection)
    _write_json(output / "previews.json", result["previews"])
    result["predictions"].to_pickle(output / "tune_predictions.pkl")
    saved = {label: save_model(model, output / "tuning_models") for label, model in result["models"].items()}
    files = ("tuning_log.json", "selection.json", "previews.json", "tune_predictions.pkl")
    receipt = _receipt("tune", split, source, started, modules_before, {
        "grid": args.grid, "families": list(grids), "logistic_c_grid": list(c_grid), "workers": args.workers,
        "counts": {"tune_train": train.info(), "tune_eval": evaluate.info()},
        "files_sha256": {n: _sha_file(output / n) for n in files},
        "tuning_models": saved, "selection_sha256": _sha_file(output / "selection.json")})
    _write_json(output / "receipt.json", receipt)
    main = selection["main"]
    return {"ok": True, "configs": len(result["log"]) - 1, "main": {k: main[k] for k in ("config_id", "best_iter")},
            "calibration": selection["calibration"]["method"], "seconds": receipt["seconds"]}


def _read_tuning(path, split: Split, source: dict) -> tuple[dict, dict]:
    directory = Path(path)
    receipt = json.loads((directory / "receipt.json").read_text(encoding="utf-8"))
    selection_bytes = (directory / "selection.json").read_bytes()
    if receipt.get("ok") is not True or hashlib.sha256(selection_bytes).hexdigest() != receipt.get("selection_sha256"):
        raise ModelError("tuning selection does not match its receipt")
    selection = json.loads(selection_bytes)
    if selection.get("split") != split.name or receipt["split"] != split.as_dict():
        raise ModelError("tuning output belongs to another split")
    if selection.get("features_manifest_sha256") != source["features_manifest_sha256"]:
        raise ModelError("tuning used another feature table")
    if receipt.get("specification_sha256") != specification_sha256():
        raise ModelError("model specification changed since tuning")
    for name in ("tune_predictions.pkl", "previews.json", "tuning_log.json"):
        if _sha_file(directory / name) != receipt["files_sha256"].get(name):
            raise ModelError(f"tuning {name} does not match its receipt")
    return selection, {"tuning_dir": str(directory), "selection_sha256": receipt["selection_sha256"],
                       "receipt_sha256": _sha_file(directory / "receipt.json"), "receipt": receipt}


def _tuning_model(tuning_dir: Path, receipt: dict, label: str) -> FittedModel:
    entry = (receipt.get("tuning_models") or {}).get(label)
    if not entry:
        raise ModelError(f"the tuning output holds no {label} model")
    path = tuning_dir / "tuning_models" / entry["file"]
    if _sha_file(path) != entry["sha256"]:
        raise ModelError(f"tuning model {label} does not match its receipt")
    return load_model(path)


def cmd_fit_all(args) -> dict:
    split, started, modules_before = SPLITS[args.split], time.perf_counter(), module_hashes()
    source = verify_features_dir(args.features)
    selection, tuning = _read_tuning(args.tuning, split, source)
    names = args.variants or default_variant_names()
    for n in names:
        variant(n)
    if split.name != "dev" and (args.no_tuning_curve or args.no_oof or args.variants):
        raise ModelError("the real split fits every variant, the out-of-fold predictions and the tuning-fold curve")
    output = _new_output(args.output)
    train = load_data(args.features, args.targets, split.part("train"))
    needs_tune = not args.no_tuning_curve or any(
        variant(n).kind == "tree" and variant(n).iterations == "reselect" and resolve(n, selection)["n_iter"] is None
        for n in names)
    tune_train = tune_eval = None
    if needs_tune:
        same = split.tune_train == split.train
        tune_train = train if same else load_data(args.features, args.targets, split.part("tune_train"))
        tune_eval = load_data(args.features, args.targets, split.part("tune_eval"))
    manifest = {}

    def on_model(model):
        manifest[model.name] = save_model(model, output / "models")

    result = fit_all(selection, train, tune_train, tune_eval, names=names, workers=args.workers,
                     work_dir=output / "_work", oof=not args.no_oof, on_model=on_model,
                     tuning_curve=not args.no_tuning_curve)
    ordered = {n: {**manifest[n], "kind": variant(n).kind, "analyses": list(variant(n).analyses)}
               for n in names if n in manifest}
    _write_json(output / "manifest.json", {"model_version": MODEL_VERSION, "split": split.name, "models": ordered,
                                           "external": result["skipped"],
                                           "withheld": result["withheld"], "oof_withheld": result["oof_withheld"],
                                           "calibration": selection["calibration"]})
    _write_json(output / "iterations.json", result["iterations"])
    files = ["manifest.json", "iterations.json"]
    if result["oof"] is not None:
        _write_frame(output / "oof_predictions.pkl", result["oof"])
        files.append("oof_predictions.pkl")
    if result["threshold"] is not None:
        _write_json(output / "threshold.json", result["threshold"])
        files.append("threshold.json")
    if result["tuning_predictions"] is not None:
        _write_frame(output / "tuning_predictions.pkl", result["tuning_predictions"])
        files.append("tuning_predictions.pkl")
    if result["tuning_curve"] is not None:
        _write_json(output / "tuning_curve.json", result["tuning_curve"])
        files.append("tuning_curve.json")
    receipt = _receipt("fit-all", split, source, started, modules_before, {
        "tuning": {k: v for k, v in tuning.items() if k != "receipt"}, "workers": args.workers, "variants": names,
        "oof": not args.no_oof, "tuning_curve": not args.no_tuning_curve,
        "counts": {"train": train.info(), "tune_train": None if tune_train is None else tune_train.info(),
                   "tune_eval": None if tune_eval is None else tune_eval.info()},
        "files_sha256": {n: _sha_file(output / n) for n in files}})
    _write_json(output / "receipt.json", receipt)
    return {"ok": True, "models": len(ordered), "external": sorted(result["skipped"]), "seconds": receipt["seconds"]}


def cmd_previews(args) -> dict:
    split, started, modules_before = SPLITS[args.split], time.perf_counter(), module_hashes()
    source = verify_features_dir(args.features)
    selection, tuning = _read_tuning(args.tuning, split, source)
    fit_dir = Path(args.fit_all)
    fit_receipt = json.loads((fit_dir / "receipt.json").read_text(encoding="utf-8"))
    if fit_receipt.get("ok") is not True or fit_receipt["tuning"]["selection_sha256"] != tuning["selection_sha256"]:
        raise ModelError("the fit-all output was not built from this tuning run")
    for name in ("tuning_predictions.pkl", "tuning_curve.json"):
        if name in fit_receipt["files_sha256"] and _sha_file(fit_dir / name) != fit_receipt["files_sha256"][name]:
            raise ModelError(f"fit-all {name} does not match its receipt")
    output = _new_output(args.output)
    tune_train = load_data(args.features, args.targets, split.part("tune_train"), targets=(PRIMARY_TARGET,))
    tune_eval = load_data(args.features, args.targets, split.part("tune_eval"), targets=(PRIMARY_TARGET,))
    tune_log = json.loads((Path(args.tuning) / "tuning_log.json").read_text(encoding="utf-8"))
    fit_predictions = pd.read_pickle(fit_dir / "tuning_predictions.pkl") if (
        fit_dir / "tuning_predictions.pkl").is_file() else None
    curve = json.loads((fit_dir / "tuning_curve.json").read_text(encoding="utf-8")) if (
        fit_dir / "tuning_curve.json").is_file() else None
    previews = stage4_previews(selection, tune_log, Path(args.tuning), tuning["receipt"], tune_train, tune_eval,
                               fit_predictions, curve, sequence_tuning=args.sequence_tuning)
    _write_json(output / "stage4_previews.json", previews)
    receipt = _receipt("previews", split, source, started, modules_before, {
        "tuning": {k: v for k, v in tuning.items() if k != "receipt"},
        "fit_all_receipt_sha256": _sha_file(fit_dir / "receipt.json"),
        "sequence_tuning_receipts_sha256": {str(Path(d).name): _sha_file(Path(d) / "receipt.json")
                                            for d in args.sequence_tuning or ()},
        "files_sha256": {"stage4_previews.json": _sha_file(output / "stage4_previews.json")}})
    _write_json(output / "receipt.json", receipt)
    return {"ok": True, "sections": sorted(previews), "seconds": receipt["seconds"]}


def cmd_predict(args) -> dict:
    split = SPLITS[args.split]
    part = split.part(args.part)
    scored_tests = sorted(set(part.seasons) & set(foul_spec.TEST_SEASONS))
    if scored_tests:  # before any manifest, feature or lock access: test seasons are scored by the runner alone
        raise ModelError(f"predict refuses part {part.name} ({scored_tests}): test seasons are scored only by "
                         "foul_runner under the scoring ledger")
    started, modules_before = time.perf_counter(), module_hashes()
    source = verify_features_dir(args.features)
    models_dir = Path(args.models)
    manifest_path = models_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("split") != split.name:
        raise ModelError("models belong to another split")
    names = args.variants or list(manifest["models"])
    loaded = {}
    for n in names:
        entry = manifest["models"].get(n)
        if entry is None:
            raise ModelError(f"{n} is not in the model manifest")
        path = models_dir / "models" / entry["file"]
        if entry["sha256"] != _sha_file(path):
            raise ModelError(f"{n} does not match the manifest")
        model = load_model(path)
        overlap = sorted(set(part.seasons) & set((model.train or {}).get("seasons") or ()))
        if overlap:  # never score rows a model was trained on
            raise ModelError(f"{n} was trained on {overlap}; predict refuses in-sample scoring of part {part.name}")
        loaded[n] = (model, entry["sha256"])
    output = _new_output(args.output)
    frame = load_frame(args.features, part.seasons, part.game_types)
    x = pool_matrix(frame)
    predictions = frame[list(ROW_KEYS)].copy()
    used = {}
    for n, (model, sha) in loaded.items():
        predictions[n] = predict_variant(n, model, frame, matrix=x)
        if model.calibration:
            predictions[f"{n}@raw"] = predict_variant(n, model, frame, raw=True, matrix=x)
        used[n] = sha
    predictions.to_pickle(output / "predictions.pkl")
    receipt = _receipt("predict", split, source, started, modules_before, {
        "part": part.name, "seasons": list(part.seasons), "models_manifest_sha256": _sha_file(manifest_path),
        "models_sha256": used, "rows": int(len(frame)),
        "files_sha256": {"predictions.pkl": _sha_file(output / "predictions.pkl")}})
    _write_json(output / "receipt.json", receipt)
    return {"ok": True, "rows": int(len(frame)), "variants": len(used), "seconds": receipt["seconds"]}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("tune", "fit-all", "previews", "predict"):
        p = sub.add_parser(name)
        p.add_argument("--split", choices=sorted(SPLITS), required=True)
        p.add_argument("--features", type=Path, required=True, help="Stage 2 feature directory (features_v5)")
        p.add_argument("--output", type=Path, required=True, help="new directory")
        if name != "predict":
            p.add_argument("--targets", type=Path, default=None, help="target store (default: --features)")
        if name in ("tune", "fit-all"):
            p.add_argument("--workers", type=int, default=default_workers())
    tune_parser, fit_parser, preview_parser, predict_parser = (sub.choices[n] for n in
                                                               ("tune", "fit-all", "previews", "predict"))
    tune_parser.add_argument("--grid", choices=("declared", "smoke"), default="declared")
    tune_parser.add_argument("--families", nargs="+", choices=TREE_FAMILIES, default=None)
    fit_parser.add_argument("--tuning", type=Path, required=True, help="output directory of `tune`")
    fit_parser.add_argument("--variants", nargs="+", default=None)
    fit_parser.add_argument("--no-oof", action="store_true")
    fit_parser.add_argument("--no-tuning-curve", action="store_true",
                            help="skip the tuning-fold learning curve (development only)")
    preview_parser.add_argument("--tuning", type=Path, required=True, help="output directory of `tune`")
    preview_parser.add_argument("--fit-all", type=Path, required=True, help="output directory of `fit-all`")
    preview_parser.add_argument("--sequence-tuning", type=Path, nargs="*", default=None,
                                help="foul_seqmodel tune output directories (the networks' rows)")
    predict_parser.add_argument("--models", type=Path, required=True, help="output directory of `fit-all`")
    predict_parser.add_argument("--part", choices=PARTS, default="tune_eval",
                                help="never a part holding a test season (scored only by foul_runner)")
    predict_parser.add_argument("--variants", nargs="+", default=None)
    return parser


def main(argv=None) -> int:
    foul_guard.install()
    args = _parser().parse_args(argv)
    ensure_lightgbm_runtime(argv)
    command = {"tune": cmd_tune, "fit-all": cmd_fit_all, "previews": cmd_previews, "predict": cmd_predict}[args.command]
    print(json.dumps(_jsonable(command(args)), sort_keys=True))
    return 0


if __name__ == "__main__":
    # Run the canonically imported module so pickled classes and pool tasks resolve as
    # whistle_research.foul_model, never __main__.
    from whistle_research import foul_model as _canonical
    sys.exit(_canonical.main())
